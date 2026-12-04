"""Domain-aware deterministic ASR transcript normalizer for ShiftVoice.

Normalizes noisy speech-to-text transcripts from factory-floor maintenance
technicians (English, Hinglish, Tanglish) into canonical equipment IDs, alarm
codes, spare-part SKUs, and maintenance vocabulary while strictly preserving
raw text, safety-critical instructions, negations, units, and ambiguity/conflicts.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"

# Safety-critical tokens that must never be silently rewritten or removed.
SAFETY_CRITICAL_TERMS: frozenset[str] = frozenset({
    "bypass",
    "override",
    "loto",
    "lockout",
    "tagout",
    "lockout-tagout",
    "e-stop",
    "estop",
    "interlock",
    "energize",
    "de-energize",
    "jumper",
})

# Multilingual negation markers (English, Hindi/Hinglish, Tamil/Tanglish).
NEGATION_WORDS: frozenset[str] = frozenset({
    "no",
    "not",
    "never",
    "none",
    "neither",
    "nor",
    "don't",
    "dont",
    "didn't",
    "didnt",
    "isn't",
    "isnt",
    "aren't",
    "arent",
    "won't",
    "wont",
    "nahi",
    "nahin",
    "nhi",
    "na",
    "mat",
    "illa",
    "illai",
    "alla",
    "venda",
    "vendam",
})

# Conflict / self-correction markers between values or IDs.
_CORRECTION_CUES: frozenset[str] = frozenset({
    "nahi",
    "nahin",
    "nhi",
    "not",
    "no",
    "illa",
    "illai",
    "alla",
    "instead",
    "actually",
    "sorry",
    "matlab",
})

_SINGLE_DIGITS: dict[str, str] = {
    "zero": "0",
    "oh": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
}

_TEENS: dict[str, str] = {
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
}

_TENS: dict[str, int] = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}

_NUMBER_WORDS: frozenset[str] = (
    frozenset(_SINGLE_DIGITS) | frozenset(_TEENS) | frozenset(_TENS)
)

# Configurable English / Hinglish / Tanglish maintenance vocabulary & ASR phonetic fixes.
DEFAULT_VOCABULARY: dict[str, str] = {
    # English maintenance ASR phonetic confusions
    "coolent": "coolant",
    "cool ant": "coolant",
    "beering": "bearing",
    "baering": "bearing",
    "vibrashun": "vibration",
    "vybration": "vibration",
    "waibration": "vibration",
    "temprature": "temperature",
    "temparature": "temperature",
    "presure": "pressure",
    "leekage": "leakage",
    "alram": "alarm",
    "spindal": "spindle",
    "nozel": "nozzle",
    "tharmocouple": "thermocouple",
    "solinoid": "solenoid",
    "pneumatik": "pneumatic",
    "conveyer": "conveyor",
    "seeler": "sealer",
    "labler": "labeller",
    "labeler": "labeller",
    "check weigher": "checkweigher",
    "chekcweigher": "checkweigher",
    # Hinglish / Tanglish phonetic canonicalizations
    "gharam": "garam",
    "garam patti": "garam patti",
    "soodhu": "soodu",
    "sudu": "soodu",
    "othuthu": "ottuthu",
    "ottudu": "ottuthu",
    "kathu pump": "kaathu pump",
    "kaatu pump": "kaathu pump",
    "daba sealer": "dabba sealer",
    "dabba seeler": "dabba sealer",
    "shuru vala motor": "shuru wala motor",
    "aage vala motor": "aage wala motor",
    "piche vala motor": "piche wala motor",
}

# Spoken prefix -> canonical 3-letter Line-3 equipment prefix.
_LINE3_PREFIX_WORDS: dict[str, str] = {
    "mtr": "MTR",
    "motor": "MTR",
    "slr": "SLR",
    "sealer": "SLR",
    "lbl": "LBL",
    "labeller": "LBL",
    "labeler": "LBL",
    "cnv": "CNV",
    "conveyor": "CNV",
    "chk": "CHK",
    "checkweigher": "CHK",
    "cod": "COD",
    "coder": "COD",
    "pmp": "PMP",
    "pump": "PMP",
    "prs": "PRS",
    "press": "PRS",
    "sen": "SEN",
    "sensor": "SEN",
}

# 2-part machine prefixes (e.g., VMC-04, CNC-01).
_TWO_PART_MACHINE_PREFIXES: frozenset[str] = frozenset({
    "VMC",
    "CNC",
    "HMC",
    "PLC",
})

# Spaced letter-by-letter prefixes to collapse before pattern matching.
_SPACED_PREFIX_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bV\s+M\s+C\b", re.IGNORECASE), "VMC"),
    (re.compile(r"\bC\s+N\s+C\b", re.IGNORECASE), "CNC"),
    (re.compile(r"\bH\s+M\s+C\b", re.IGNORECASE), "HMC"),
    (re.compile(r"\bP\s+L\s+C\b", re.IGNORECASE), "PLC"),
    (re.compile(r"\bM\s+T\s+R\b", re.IGNORECASE), "MTR"),
    (re.compile(r"\bS\s+L\s+R\b", re.IGNORECASE), "SLR"),
    (re.compile(r"\bL\s+B\s+L\b", re.IGNORECASE), "LBL"),
    (re.compile(r"\bC\s+N\s+V\b", re.IGNORECASE), "CNV"),
    (re.compile(r"\bC\s+H\s+K\b", re.IGNORECASE), "CHK"),
    (re.compile(r"\bC\s+O\s+D\b", re.IGNORECASE), "COD"),
    (re.compile(r"\bP\s+M\s+P\b", re.IGNORECASE), "PMP"),
    (re.compile(r"\bP\s+R\s+S\b", re.IGNORECASE), "PRS"),
    (re.compile(r"\bS\s+E\s+N\b", re.IGNORECASE), "SEN"),
    (re.compile(r"\bS\s+K\s+F\b", re.IGNORECASE), "SKF"),
    (re.compile(r"\bB\s+R\s+G\b", re.IGNORECASE), "BRG"),
    (re.compile(r"\bT\s+H\s+M\b", re.IGNORECASE), "THM"),
    (re.compile(r"\bB\s+L\s+T\b", re.IGNORECASE), "BLT"),
    (re.compile(r"\bC\s+P\s+L\b", re.IGNORECASE), "CPL"),
    (re.compile(r"\bR\s+L\s+R\b", re.IGNORECASE), "RLR"),
    (re.compile(r"\bH\s+T\s+R\b", re.IGNORECASE), "HTR"),
    (re.compile(r"\bC\s+R\s+T\b", re.IGNORECASE), "CRT"),
    (re.compile(r"\bP\s+T\s+F\s+E\b", re.IGNORECASE), "PTFE"),
    (re.compile(r"\bS\s+S\s+R\b", re.IGNORECASE), "SSR"),
    (re.compile(r"\bB\s+L\s+D\b", re.IGNORECASE), "BLD"),
    (re.compile(r"\bN\s+O\s+Z\b", re.IGNORECASE), "NOZ"),
    (re.compile(r"\bF\s+L\s+T\b", re.IGNORECASE), "FLT"),
    (re.compile(r"\bV\s+N\s+E\b", re.IGNORECASE), "VNE"),
    (re.compile(r"\bS\s+L\s+N\b", re.IGNORECASE), "SLN"),
    (re.compile(r"\bC\s+Y\s+L\b", re.IGNORECASE), "CYL"),
    (re.compile(r"\bC\s+B\s+L\b", re.IGNORECASE), "CBL"),
    (re.compile(r"\bO\s+P\s+T\b", re.IGNORECASE), "OPT"),
    (re.compile(r"\bR\s+S\b", re.IGNORECASE), "RS"),
]

_NUM_TOKEN_RE = (
    r"(?:\d+|zero|oh|one|two|three|four|five|six|seven|eight|nine|"
    r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
)


@dataclass
class NormalizationResult:
    """Structured output of domain-aware ASR transcript normalization."""

    raw_text: str
    normalized_text: str
    corrections: list[dict[str, str]] = field(default_factory=list)
    detected_ids: list[str] = field(default_factory=list)
    detected_alarms: list[str] = field(default_factory=list)
    detected_skus: list[str] = field(default_factory=list)
    negation_preserved: bool = False
    ambiguous_candidates: list[str] = field(default_factory=list)
    has_conflict: bool = False


@lru_cache(maxsize=1)
def _load_domain_data() -> tuple[set[str], set[str], list[dict[str, Any]]]:
    """Load canonical equipment IDs, spare part SKUs, and glossary entries."""
    eq_ids: set[str] = set()
    skus: set[str] = set()
    glossary: list[dict[str, Any]] = []

    eq_path = _DATA_DIR / "equipment.json"
    if eq_path.exists():
        for item in json.loads(eq_path.read_text(encoding="utf-8")):
            if item.get("id"):
                eq_ids.add(str(item["id"]).upper())

    stock_path = _DATA_DIR / "stock.json"
    if stock_path.exists():
        for item in json.loads(stock_path.read_text(encoding="utf-8")):
            if item.get("part_id"):
                skus.add(str(item["part_id"]).upper())

    glossary_path = _DATA_DIR / "glossary.json"
    if glossary_path.exists():
        glossary = json.loads(glossary_path.read_text(encoding="utf-8"))

    return eq_ids, skus, glossary


def _parse_spoken_number_sequence(tokens: list[str]) -> str:
    """Convert spoken number tokens (digits, digit words, teens, tens) to digits."""
    out: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i].lower()
        if tok.isdigit():
            out.append(tok)
            i += 1
        elif tok in _SINGLE_DIGITS:
            out.append(_SINGLE_DIGITS[tok])
            i += 1
        elif tok in _TEENS:
            out.append(_TEENS[tok])
            i += 1
        elif tok in _TENS:
            tens_val = _TENS[tok]
            if i + 1 < len(tokens):
                nxt = tokens[i + 1].lower()
                if nxt in _SINGLE_DIGITS and nxt not in ("zero", "oh"):
                    out.append(str(tens_val + int(_SINGLE_DIGITS[nxt])))
                    i += 2
                    continue
            out.append(str(tens_val))
            i += 1
        else:
            i += 1
    return "".join(out)


def _extract_negation_tokens(text: str) -> set[str]:
    """Return lowercase negation tokens present in text."""
    words = re.findall(r"[a-zA-Z']+", text.lower())
    return {w for w in words if w in NEGATION_WORDS}


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


class TranscriptNormalizer:
    """Deterministic domain-aware ASR transcript normalizer."""

    def __init__(
        self,
        vocabulary: Optional[dict[str, str]] = None,
        equipment_ids: Optional[set[str]] = None,
        sku_ids: Optional[set[str]] = None,
        glossary_entries: Optional[list[dict[str, Any]]] = None,
    ) -> None:
        default_eq, default_skus, default_glossary = _load_domain_data()
        self.equipment_ids = equipment_ids if equipment_ids is not None else default_eq
        self.sku_ids = sku_ids if sku_ids is not None else default_skus
        self.glossary_entries = (
            glossary_entries if glossary_entries is not None else default_glossary
        )
        self.vocabulary = dict(DEFAULT_VOCABULARY)
        if vocabulary:
            self.vocabulary.update(vocabulary)

    def normalize(self, text: str) -> NormalizationResult:
        """Normalize an ASR transcript without mutating raw_text or safety intent."""
        raw_text = text
        if not raw_text or not raw_text.strip():
            return NormalizationResult(
                raw_text=raw_text,
                normalized_text=raw_text,
            )

        corrections: list[dict[str, str]] = []
        working = raw_text

        # Step 1: Collapse spaced-out domain abbreviations (e.g., "V M C" -> "VMC").
        for pat, repl in _SPACED_PREFIX_PATTERNS:
            def _collapse_abbr(m: re.Match[str], r: str = repl) -> str:
                src = m.group(0)
                if src != r:
                    corrections.append({"from": src, "to": r, "kind": "abbreviation"})
                return r

            working = pat.sub(_collapse_abbr, working)

        # Step 2: Normalize Line-3 equipment IDs (e.g., "MTR L three zero one four" -> "MTR-L3-014").
        line3_prefix_alt = "|".join(sorted(_LINE3_PREFIX_WORDS.keys(), key=len, reverse=True))
        line3_re = re.compile(
            rf"\b(?P<prefix>{line3_prefix_alt})\s*[- ]?\s*(?P<line>(?:L|line)\s*[- ]?\s*(?:3|three))\s*[- ]?\s*(?P<num>{_NUM_TOKEN_RE}(?:\s+{_NUM_TOKEN_RE}){{0,3}})\b",
            re.IGNORECASE,
        )

        def _repl_line3(m: re.Match[str]) -> str:
            raw_prefix = m.group("prefix").lower()
            canon_prefix = _LINE3_PREFIX_WORDS.get(raw_prefix, raw_prefix.upper())
            num_tokens = m.group("num").split()
            digits = _parse_spoken_number_sequence(num_tokens)
            if not digits:
                return m.group(0)
            if len(digits) < 3:
                digits = digits.zfill(3)
            canon = f"{canon_prefix}-L3-{digits}"
            if m.group(0) != canon:
                corrections.append({"from": m.group(0), "to": canon, "kind": "equipment_id"})
            return canon

        working = line3_re.sub(_repl_line3, working)

        # Step 3: Normalize 2-part machine IDs (e.g., "VMC zero four", "vmc four", "VMC 04" -> "VMC-04").
        two_part_alt = "|".join(sorted(_TWO_PART_MACHINE_PREFIXES))
        two_part_re = re.compile(
            rf"\b(?P<prefix>{two_part_alt})\s*[- ]?\s*(?P<num>{_NUM_TOKEN_RE}(?:\s+{_NUM_TOKEN_RE}){{0,2}})\b",
            re.IGNORECASE,
        )

        def _repl_two_part(m: re.Match[str]) -> str:
            canon_prefix = m.group("prefix").upper()
            num_tokens = m.group("num").split()
            digits = _parse_spoken_number_sequence(num_tokens)
            if not digits:
                return m.group(0)
            if len(digits) == 1:
                digits = digits.zfill(2)
            canon = f"{canon_prefix}-{digits}"
            if m.group(0) != canon:
                corrections.append({"from": m.group(0), "to": canon, "kind": "equipment_id"})
            return canon

        working = two_part_re.sub(_repl_two_part, working)

        # Step 4: Normalize Alarm & Error codes ("alarm four zero one two" -> "Alarm 4012", "E zero four" -> "E04").
        alarm_re = re.compile(
            rf"\b(?P<label>alarm|fault)\s*#?\s*(?P<num>{_NUM_TOKEN_RE}(?:\s+{_NUM_TOKEN_RE}){{0,4}})\b",
            re.IGNORECASE,
        )

        def _repl_alarm(m: re.Match[str]) -> str:
            digits = _parse_spoken_number_sequence(m.group("num").split())
            if not digits:
                return m.group(0)
            label = m.group("label").capitalize()
            canon = f"{label} {digits}"
            if m.group(0) != canon:
                corrections.append({"from": m.group(0), "to": canon, "kind": "alarm_code"})
            return canon

        working = alarm_re.sub(_repl_alarm, working)

        e_code_re = re.compile(
            rf"\b(?P<letter>[EF])\s*[- ]?\s*(?P<num>{_NUM_TOKEN_RE}(?:\s+{_NUM_TOKEN_RE}){{0,2}})\b",
            re.IGNORECASE,
        )

        def _repl_ecode(m: re.Match[str]) -> str:
            num_tokens = m.group("num").split()
            # Guard against English phrase like "F one" only if clearly a code; E/F + 1-2 digits.
            digits = _parse_spoken_number_sequence(num_tokens)
            if not digits or len(digits) > 3:
                return m.group(0)
            if len(digits) == 1:
                digits = digits.zfill(2)
            canon = f"{m.group('letter').upper()}{digits}"
            if m.group(0) != canon:
                corrections.append({"from": m.group(0), "to": canon, "kind": "alarm_code"})
            return canon

        working = e_code_re.sub(_repl_ecode, working)

        # Step 5: Normalize Spare Part SKUs.
        # 5a: Bearing SKUs: SKF-6205-2RS, BRG-6205-2RS (and spoken variants).
        bearing_re = re.compile(
            rf"\b(?P<brand>SKF|BRG)\s*[- ]?\s*(?P<num>{_NUM_TOKEN_RE}(?:\s+{_NUM_TOKEN_RE}){{0,3}})\s*[- ]?\s*(?P<suffix>(?:2|two)\s*RS|ZZ|(?:2|two)\s*Z)\b",
            re.IGNORECASE,
        )

        def _repl_bearing(m: re.Match[str]) -> str:
            brand = m.group("brand").upper()
            digits = _parse_spoken_number_sequence(m.group("num").split())
            if not digits:
                return m.group(0)
            suf_raw = m.group("suffix").upper()
            suf_raw = re.sub(r"\bTWO\b", "2", suf_raw).replace(" ", "")
            canon = f"{brand}-{digits}-{suf_raw}"
            if m.group(0) != canon:
                corrections.append({"from": m.group(0), "to": canon, "kind": "sku"})
            return canon

        working = bearing_re.sub(_repl_bearing, working)

        # 5b: Known stock SKUs spoken with spaces or lowercase (e.g. "SEN LBL OPT" -> "SEN-LBL-OPT").
        for sku in sorted(self.sku_ids, key=len, reverse=True):
            parts = sku.split("-")
            if len(parts) < 2:
                continue
            pattern_str = r"\b" + r"\s*[- ]?\s*".join(re.escape(p) for p in parts) + r"\b"
            sku_pat = re.compile(pattern_str, re.IGNORECASE)

            def _repl_known_sku(m: re.Match[str], c: str = sku) -> str:
                if m.group(0) != c:
                    corrections.append({"from": m.group(0), "to": c, "kind": "sku"})
                return c

            working = sku_pat.sub(_repl_known_sku, working)

        # Step 6: Vocabulary & phonetic confusion normalization (never touch safety-critical terms).
        for src_term, dst_term in sorted(
            self.vocabulary.items(), key=lambda kv: len(kv[0]), reverse=True
        ):
            if src_term.lower() in SAFETY_CRITICAL_TERMS:
                continue
            if src_term.lower() == dst_term.lower():
                continue
            vocab_pat = re.compile(rf"\b{re.escape(src_term)}\b", re.IGNORECASE)

            def _repl_vocab(m: re.Match[str], d: str = dst_term) -> str:
                if m.group(0).lower() == d.lower():
                    return m.group(0)
                corrections.append({"from": m.group(0), "to": d, "kind": "vocabulary"})
                return d

            working = vocab_pat.sub(_repl_vocab, working)

        # Step 7: Extract detected IDs, alarms, SKUs.
        detected_ids = _dedupe_preserve_order(
            re.findall(r"\b(?:[A-Z]{2,4}-L\d+-\d{3}|(?:VMC|CNC|HMC|PLC)-\d{2,})\b", working)
        )
        detected_alarms = _dedupe_preserve_order(
            re.findall(r"\b(?:(?:Alarm|Fault)\s+\d+|[EF]\d{2,3})\b", working)
        )
        sku_candidates: list[str] = []
        sku_candidates.extend(re.findall(r"\b(?:SKF|BRG)-\d{4}-(?:2RS|ZZ|2Z)\b", working))
        for sku in self.sku_ids:
            if re.search(rf"\b{re.escape(sku)}\b", working):
                sku_candidates.append(sku)
        detected_skus = _dedupe_preserve_order(sku_candidates)

        # Step 8: Detect ambiguous equipment references (from glossary) when no explicit ID resolves them.
        ambiguous_candidates: list[str] = []
        if not detected_ids:
            lowered_work = working.lower()
            matched_multi_targets: list[str] = []
            has_unambiguous_glossary_match = False

            for entry in self.glossary_entries:
                if entry.get("target_type") != "equipment":
                    continue
                term = str(entry.get("term", "")).lower().strip()
                targets = [str(t).upper() for t in entry.get("targets", [])]
                if not term or not targets:
                    continue
                if re.search(rf"\b{re.escape(term)}\b", lowered_work):
                    if len(targets) == 1:
                        has_unambiguous_glossary_match = True
                    elif len(targets) > 1:
                        matched_multi_targets.extend(targets)

            if matched_multi_targets and not has_unambiguous_glossary_match:
                ambiguous_candidates = _dedupe_preserve_order(matched_multi_targets)

        # Step 9: Detect conflicting values or multiple conflicting IDs in the same utterance.
        has_conflict = self._detect_conflict(working, detected_ids, detected_alarms, detected_skus)

        # Step 10: Verify negation preservation.
        raw_negs = _extract_negation_tokens(raw_text)
        norm_negs = _extract_negation_tokens(working)
        negation_preserved = bool(raw_negs) and raw_negs.issubset(norm_negs)

        return NormalizationResult(
            raw_text=raw_text,
            normalized_text=working,
            corrections=corrections,
            detected_ids=detected_ids,
            detected_alarms=detected_alarms,
            detected_skus=detected_skus,
            negation_preserved=negation_preserved,
            ambiguous_candidates=ambiguous_candidates,
            has_conflict=has_conflict,
        )

    def _detect_conflict(
        self,
        text: str,
        detected_ids: list[str],
        detected_alarms: list[str],
        detected_skus: list[str],
    ) -> bool:
        """Detect conflicting equipment IDs, alarms, SKUs, or measurements in one utterance."""
        if len(detected_ids) >= 2:
            return True

        words = set(re.findall(r"[a-zA-Z']+", text.lower()))
        has_correction_cue = bool(words & _CORRECTION_CUES)

        if has_correction_cue and (len(detected_alarms) >= 2 or len(detected_skus) >= 2):
            return True

        # Check for multiple distinct numeric measurements with the same unit (e.g., "80 C nahi 95 C").
        unit_patterns = [
            r"(\d+(?:\.\d+)?)\s*°?\s*C\b",
            r"(\d+(?:\.\d+)?)\s*bar\b",
            r"(\d+(?:\.\d+)?)\s*mm/s\b",
            r"(\d+(?:\.\d+)?)\s*Nm\b",
        ]
        for upat in unit_patterns:
            vals = re.findall(upat, text, flags=re.IGNORECASE)
            if len(set(vals)) >= 2:
                return True

        return False


_DEFAULT_NORMALIZER: Optional[TranscriptNormalizer] = None


def get_normalizer() -> TranscriptNormalizer:
    """Return the cached default TranscriptNormalizer instance."""
    global _DEFAULT_NORMALIZER
    if _DEFAULT_NORMALIZER is None:
        _DEFAULT_NORMALIZER = TranscriptNormalizer()
    return _DEFAULT_NORMALIZER


def normalize_transcript(
    text: str,
    vocabulary: Optional[dict[str, str]] = None,
) -> NormalizationResult:
    """Normalize an ASR transcript using the default domain normalizer."""
    if vocabulary is not None:
        return TranscriptNormalizer(vocabulary=vocabulary).normalize(text)
    return get_normalizer().normalize(text)
