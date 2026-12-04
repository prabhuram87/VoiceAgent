"""Glossary resolver with exact, normalized, and fuzzy matching + learning."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from rapidfuzz import fuzz

from backend.app.config import ROOT_DIR

logger = logging.getLogger("shiftvoice.glossary")

DEFAULT_GLOSSARY_PATH = ROOT_DIR / "data" / "glossary.json"
DEFAULT_EQUIPMENT_PATH = ROOT_DIR / "data" / "equipment.json"

NEGATION_TOKENS: frozenset[str] = frozenset(
    {"not", "no", "nahi", "nahin", "mat", "illa", "illai", "venda"}
)
_EQUIPMENT_ID_RE = re.compile(r"\b([A-Z]{2,4}-L\d+-\d+|INVALID-[A-Z0-9-]+)\b")


def normalize_term(text: str) -> str:
    """Normalize Hinglish/Tanglish/English term for resilient matching while preserving negations."""
    t = text.lower().strip()
    t = re.sub(r"[^a-z0-9\s-]", " ", t)
    # Strip common postpositions/particles, but NEVER strip negation tokens
    t = re.sub(r"\b(ka|ki|ke|ko|me|mein|pe|par|se|la|le|lo|ah)\b", " ", t)
    # Normalize common negation & transliteration variants
    t = re.sub(r"\bnahin\b", "nahi", t)
    t = re.sub(r"\billai\b", "illa", t)
    t = re.sub(r"\bvala\b", "wala", t)
    t = t.replace("aa", "a").replace("ee", "i").replace("oo", "u")
    t = re.sub(r"\s+", " ", t).strip()
    return t


class GlossaryResolver:
    def __init__(
        self,
        glossary_path: Optional[Path] = None,
        equipment_path: Optional[Path] = None,
    ) -> None:
        self.glossary_path = glossary_path or DEFAULT_GLOSSARY_PATH
        self.equipment_path = equipment_path or DEFAULT_EQUIPMENT_PATH
        self._entries: list[dict[str, Any]] = []
        self._equipment_map: dict[str, dict[str, Any]] = {}
        self.reload()

    def reload(self) -> None:
        if self.glossary_path.exists():
            self._entries = json.loads(self.glossary_path.read_text(encoding="utf-8"))
        else:
            self._entries = []

        if self.equipment_path.exists():
            eq_list = json.loads(self.equipment_path.read_text(encoding="utf-8"))
            self._equipment_map = {e["id"]: e for e in eq_list}
        else:
            self._equipment_map = {}

    def _build_candidates(self, target_ids: list[str]) -> list[dict[str, Any]]:
        candidates = []
        for tid in target_ids:
            if tid in self._equipment_map:
                eq = self._equipment_map[tid]
                candidates.append({
                    "id": eq["id"],
                    "name": eq["name"],
                    "area": eq["area"],
                })
            else:
                candidates.append({"id": tid, "name": tid, "area": ""})
        return candidates

    def resolve(self, term: str, area: Optional[str] = None) -> dict[str, Any]:
        """Resolve a spoken equipment/part term to IDs with confidence."""
        raw = term.strip()
        lowered = raw.lower()
        norm = normalize_term(raw)

        # Direct ID match (e.g., MTR-L3-014) or embedded single known ID
        upper = raw.upper()
        if upper in self._equipment_map:
            eq = self._equipment_map[upper]
            return {
                "equipment_id": eq["id"],
                "confidence": 1.0,
                "candidates": [self._build_candidates([eq["id"]])[0]],
                "matched_term": upper,
                "needs_confirmation": False,
            }

        embedded_ids = list(dict.fromkeys(_EQUIPMENT_ID_RE.findall(upper)))
        if embedded_ids:
            known_ids = [eid for eid in embedded_ids if eid in self._equipment_map]
            unknown_ids = [eid for eid in embedded_ids if eid not in self._equipment_map]
            if len(known_ids) == 1 and not unknown_ids:
                eq = self._equipment_map[known_ids[0]]
                return {
                    "equipment_id": eq["id"],
                    "confidence": 1.0,
                    "candidates": [self._build_candidates([eq["id"]])[0]],
                    "matched_term": eq["id"],
                    "needs_confirmation": False,
                }
            if len(known_ids) > 1:
                return {
                    "equipment_id": None,
                    "confidence": 0.9,
                    "candidates": self._build_candidates(known_ids),
                    "matched_term": ", ".join(known_ids),
                    "needs_confirmation": True,
                }
            if unknown_ids and not known_ids:
                return {
                    "equipment_id": None,
                    "confidence": 0.0,
                    "candidates": [],
                    "matched_term": None,
                    "needs_confirmation": True,
                }

        # 1. Exact match
        for entry in self._entries:
            if entry["term"].lower() == lowered:
                return self._format_match(entry, 1.0, area)

        # 2. Normalized match
        for entry in self._entries:
            if normalize_term(entry["term"]) == norm and norm:
                return self._format_match(entry, 0.92, area)

        # 3. Substring / contained glossary term (prefer longest/most specific match)
        best_sub_entry = None
        best_sub_len = 0
        for entry in self._entries:
            e_norm = normalize_term(entry["term"])
            if not e_norm:
                continue
            if re.search(rf"(?<!\w){re.escape(e_norm)}(?!\w)", norm) and len(e_norm) > best_sub_len:
                best_sub_len = len(e_norm)
                best_sub_entry = entry
        if best_sub_entry is not None:
            return self._format_match(best_sub_entry, 0.88, area)

        # 4. Fuzzy match via rapidfuzz (cap partial WRatio at 0.75 unless token_sort_ratio agrees)
        best_entry = None
        best_score = 0.0
        for entry in self._entries:
            e_norm = normalize_term(entry["term"])
            if not e_norm:
                continue
            token_score = fuzz.token_sort_ratio(norm, e_norm) / 100.0
            w_score = fuzz.WRatio(norm, e_norm) / 100.0
            score = w_score if token_score >= 0.78 else min(w_score, 0.75)
            if score > best_score:
                best_score = score
                best_entry = entry

        # Also fuzzy-match against equipment names directly
        for eq in self._equipment_map.values():
            eq_norm = normalize_term(eq["name"])
            token_score = fuzz.token_sort_ratio(norm, eq_norm) / 100.0
            w_score = fuzz.WRatio(norm, eq_norm) / 100.0
            score = w_score if token_score >= 0.78 else min(w_score, 0.75)
            if score > best_score:
                best_score = score
                best_entry = {"term": eq["name"], "targets": [eq["id"]], "target_type": "equipment"}

        if best_entry and best_score >= 0.55:
            return self._format_match(best_entry, round(best_score, 3), area)

        return {
            "equipment_id": None,
            "confidence": round(best_score, 3),
            "candidates": [],
            "matched_term": None,
            "needs_confirmation": True,
        }

    def _format_match(
        self,
        entry: dict[str, Any],
        confidence: float,
        area: Optional[str],
    ) -> dict[str, Any]:
        targets = list(entry.get("targets", []))
        candidates = self._build_candidates(targets)

        if area:
            area_lower = area.lower()
            filtered = [c for c in candidates if area_lower in c.get("area", "").lower()]
            if len(filtered) == 1:
                candidates = filtered
                targets = [filtered[0]["id"]]

        ambiguous = len(targets) > 1
        needs_confirmation = ambiguous or confidence < 0.8
        equipment_id = targets[0] if len(targets) == 1 and confidence >= 0.8 else None

        return {
            "equipment_id": equipment_id,
            "confidence": confidence,
            "candidates": candidates,
            "matched_term": entry["term"],
            "needs_confirmation": needs_confirmation,
        }

    def learn_mapping(
        self,
        term: str,
        target_id: str,
        target_type: str = "equipment",
        lang: str = "hi",
    ) -> dict[str, Any]:
        """Append a user-corrected mapping to glossary.json and reload."""
        new_entry = {
            "term": term.strip().lower(),
            "lang": lang,
            "targets": [target_id],
            "target_type": target_type,
        }
        self._entries.append(new_entry)
        self.glossary_path.write_text(
            json.dumps(self._entries, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        logger.info("Learned glossary mapping: %s -> %s", term, target_id)
        return new_entry
