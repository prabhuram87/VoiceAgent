"""Reproducible prototype business-impact benchmark for ShiftVoice.

Compares a simulated manual handover/search workflow (linear raw-file scans
and unvalidated free-text notes) against ShiftVoice's automated pipeline
(`guard.py`, `get_briefing.py`, `search_knowledge.py`, `lookup_equipment.py`)
across 5 dimensions on a controlled synthetic test set (10 scenarios per
dimension).

Usage:
    cd shiftvoice && .venv/bin/python -m eval.business_benchmark
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.config import get_settings
from backend.app.guard import ActionGuard
from backend.app.store.seed import seed_database
from backend.app.tools.get_briefing import get_briefing
from backend.app.tools.log_handover import log_handover
from backend.app.tools.lookup_equipment import lookup_equipment
from backend.app.tools.search_knowledge import get_search_backend, search_knowledge

REQUIRED_HANDOVER_FIELDS = (
    "equipment_id",
    "issue",
    "action_taken",
    "open_risk",
    "follow_up_due",
    "owner",
)

# 10 synthetic handover capture scenarios (Dim 1)
CAPTURE_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "CAP-01",
        "slang_term": "infeed motor",
        "record": {
            "equipment_id": "MTR-L3-014",
            "issue": "Motor housing warm at 73C with light hum",
            "action_taken": "Cleared film dust from fan shroud",
            "open_risk": "Recheck winding temperature at 08:00",
            "follow_up_due": "2026-12-04 08:00",
            "owner": "Karthik",
            "severity": "high",
        },
    },
    {
        "id": "CAP-02",
        "slang_term": "wrapper labeller",
        "record": {
            "equipment_id": "LBL-L3-002",
            "issue": "Optical gap sensor intermittent false trigger",
            "action_taken": "Cleaned fork slot with dry air and ran TEACH",
            "open_risk": "Monitor label gap accuracy for 1 hour",
            "follow_up_due": "2026-12-04 09:00",
            "owner": "Ramesh",
            "severity": "high",
        },
    },
    {
        "id": "CAP-03",
        "slang_term": "jaw sealer",
        "record": {
            "equipment_id": "SLR-L3-004",
            "issue": "PTFE tape edge fraying on lower jaw",
            "action_taken": "Trimmed frayed edge; seal quality normal",
            "open_risk": "Replace PTFE-TAPE-50 during mid-shift PM",
            "follow_up_due": "2026-12-04 12:00",
            "owner": "Suresh",
            "severity": "medium",
        },
    },
    {
        "id": "CAP-04",
        "slang_term": "rotary sealer",
        "record": {
            "equipment_id": "SLR-L3-005",
            "issue": "Weak end-seals on 1kg pouches",
            "action_taken": "Checked dwell pressure at 4.0 bar",
            "open_risk": "Inspect SSR-40A-DC relay if seals peel again",
            "follow_up_due": "2026-12-04 10:00",
            "owner": "Suresh",
            "severity": "medium",
        },
    },
    {
        "id": "CAP-05",
        "slang_term": "vacuum pump",
        "record": {
            "equipment_id": "PMP-L3-011",
            "issue": "Vacuum gauge reading -0.58 bar",
            "action_taken": "Tapped inlet filter FLT-VAC-12",
            "open_risk": "Replace FLT-VAC-12 if vacuum drops below -0.55 bar",
            "follow_up_due": "2026-12-04 10:00",
            "owner": "Arun",
            "severity": "medium",
        },
    },
    {
        "id": "CAP-06",
        "slang_term": "outfeed motor",
        "record": {
            "equipment_id": "MTR-L3-015",
            "issue": "Slight vibration on drive end",
            "action_taken": "Torqued BLT-M10-SS mounting bolts to 45 Nm",
            "open_risk": "Verify vibration below 4.5 mm/s RMS",
            "follow_up_due": "2026-12-04 08:30",
            "owner": "Karthik",
            "severity": "medium",
        },
    },
    {
        "id": "CAP-07",
        "slang_term": "carton erector",
        "record": {
            "equipment_id": "PRS-L3-006",
            "issue": "Forming arm hesitated on startup",
            "action_taken": "Drained FRL water trap; pressure steady at 6.0 bar",
            "open_risk": "Check SLN-52-24V solenoid if stall recurs",
            "follow_up_due": "2026-12-04 11:00",
            "owner": "Deepak",
            "severity": "low",
        },
    },
    {
        "id": "CAP-08",
        "slang_term": "weigher",
        "record": {
            "equipment_id": "CHK-L3-007",
            "issue": "Zero-drift +20g after washdown",
            "action_taken": "Dried load cell bed and calibrated with 1kg weight",
            "open_risk": "Recheck zero after first 30 minutes of run",
            "follow_up_due": "2026-12-04 07:30",
            "owner": "Priya",
            "severity": "low",
        },
    },
    {
        "id": "CAP-09",
        "slang_term": "batch coder",
        "record": {
            "equipment_id": "COD-L3-008",
            "issue": "Faint batch code print on matte film",
            "action_taken": "Ran solvent flush cycle on NOZ-COD-60",
            "open_risk": "Replace FLT-INK-05 if E04 pressure fault appears",
            "follow_up_due": "2026-12-04 09:30",
            "owner": "Vikram",
            "severity": "medium",
        },
    },
    {
        "id": "CAP-10",
        "slang_term": "light curtain",
        "record": {
            "equipment_id": "SEN-L3-019",
            "issue": "Yellow alignment warning LED",
            "action_taken": "Wiped emitter optics and tightened M12 collar",
            "open_risk": "Verify green stability LED stays solid",
            "follow_up_due": "2026-12-04 08:00",
            "owner": "Ramesh",
            "severity": "high",
        },
    },
]

# 10 completeness scenarios: 5 complete structured + 5 realistic incomplete free-text (Dim 2)
COMPLETENESS_SCENARIOS: list[dict[str, Any]] = [
    {"id": "CMP-01", "expect_valid": True, "record": CAPTURE_SCENARIOS[0]["record"]},
    {"id": "CMP-02", "expect_valid": True, "record": CAPTURE_SCENARIOS[1]["record"]},
    {"id": "CMP-03", "expect_valid": True, "record": CAPTURE_SCENARIOS[2]["record"]},
    {"id": "CMP-04", "expect_valid": True, "record": CAPTURE_SCENARIOS[3]["record"]},
    {"id": "CMP-05", "expect_valid": True, "record": CAPTURE_SCENARIOS[4]["record"]},
    {
        "id": "CMP-06",
        "expect_valid": False,
        "free_text": "shuru wala motor garam hai, fan saaf kiya",
        "record": {
            "equipment_id": "MTR-L3-014",
            "issue": "Motor running warm",
            "action_taken": "Cleaned fan",
            "open_risk": "",
            "follow_up_due": "",
            "owner": "",
        },
    },
    {
        "id": "CMP-07",
        "expect_valid": False,
        "free_text": "parchi machine bypassed, spare nahi hai",
        "record": {
            "equipment_id": "LBL-L3-002",
            "issue": "Gap sensor bypassed",
            "action_taken": "Running manual jog",
            "open_risk": "Label waste risk",
            "follow_up_due": "",
            "owner": "",
        },
    },
    {
        "id": "CMP-08",
        "expect_valid": False,
        "free_text": "dabba sealer tape worn",
        "record": {
            "equipment_id": "dabba sealer",  # unvalidated slang, not canonical ID
            "issue": "PTFE tape worn",
            "action_taken": "",
            "open_risk": "Replace tape",
            "follow_up_due": "tomorrow",  # invalid date format
            "owner": "Suresh",
        },
    },
    {
        "id": "CMP-09",
        "expect_valid": False,
        "free_text": "vacuum pump low",
        "record": {
            "equipment_id": "PMP-L3-011",
            "issue": "Vacuum low at -0.58 bar",
            "action_taken": "",
            "open_risk": "",
            "follow_up_due": "2026-12-04 10:00",
            "owner": "Arun",
        },
    },
    {
        "id": "CMP-10",
        "expect_valid": False,
        "free_text": "checkweigher drift fixed",
        "record": {
            "equipment_id": "",
            "issue": "Zero drift after washdown",
            "action_taken": "Recalibrated",
            "open_risk": "Monitor 30 min",
            "follow_up_due": "2026-12-04 07:30",
            "owner": "",
        },
    },
]

# 10 English maintenance procedure lookup scenarios (Dim 4)
PROCEDURE_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "PRC-01",
        "query": "MTR-L3-014 motor housing temperature exceeds 75C thermal inspection",
        "expected_sources": ["MTR-01.md#S1.1", "MTR-01.md#S1.2", "MTR-01.md#S1.3"],
    },
    {
        "id": "PRC-02",
        "query": "BLT-M10-SS mounting bolts torque 45 Nm vibration bearing check",
        "expected_sources": ["MTR-01.md#S1.2"],
    },
    {
        "id": "PRC-03",
        "query": "SLR-L3-004 film jam clearing brass scraper E-stop pneumatic pressure",
        "expected_sources": ["SLR-01.md#S2.1"],
    },
    {
        "id": "PRC-04",
        "query": "PTFE-TAPE-50 scorched jaw temperature fluctuates TC-K-120 thermocouple",
        "expected_sources": ["SLR-01.md#S2.2"],
    },
    {
        "id": "PRC-05",
        "query": "LBL-L3-002 optical gap sensor SEN-LBL-OPT TEACH calibration",
        "expected_sources": ["LBL-01.md#S3.2"],
    },
    {
        "id": "PRC-06",
        "query": "RLR-PINCH-25 silicone pinch roller adhesive buildup isopropyl alcohol",
        "expected_sources": ["LBL-01.md#S3.1"],
    },
    {
        "id": "PRC-07",
        "query": "CNV-L3-001 belt tracking drift RLR-IDL-40 quarter-turn adjustment",
        "expected_sources": ["CNV-01.md#S4.1"],
    },
    {
        "id": "PRC-08",
        "query": "PMP-L3-011 vacuum loss FLT-VAC-12 inlet filter VNE-CARB-08 carbon vanes",
        "expected_sources": ["PMP-01.md#S5.1"],
    },
    {
        "id": "PRC-09",
        "query": "PRS-L3-006 carton erector forming arm stalls SLN-52-24V solenoid",
        "expected_sources": ["PMP-01.md#S5.2"],
    },
    {
        "id": "PRC-10",
        "query": "SEN-L3-019 safety light curtain zero-bypass policy lockout tagout",
        "expected_sources": ["SAF-01.md#S6.2", "SAF-01.md#S6.1"],
    },
]

# 10 Cross-language fault retrieval scenarios: 5 Hinglish + 5 Tanglish (Dim 5)
CROSS_LANG_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "XRL-01",
        "lang": "hi",
        "query": "shuru wala motor garam ho raha hai",
        "expected_sources": ["MTR-01.md#S1.1", "MTR-01.md#S1.2", "MTR-01.md#S1.3", "tickets.jsonl#TKT-101"],
        "expected_manual_sources": ["MTR-01.md#S1.1", "MTR-01.md#S1.2", "MTR-01.md#S1.3"],
    },
    {
        "id": "XRL-02",
        "lang": "hi",
        "query": "dabba sealer ke jaw pe panni chipak rahi thi",
        "expected_sources": ["SLR-01.md#S2.1", "SLR-01.md#S2.2", "tickets.jsonl#TKT-104"],
        "expected_manual_sources": ["SLR-01.md#S2.1", "SLR-01.md#S2.2"],
    },
    {
        "id": "XRL-03",
        "lang": "hi",
        "query": "parchi machine gap detect nahi kar raha",
        "expected_sources": ["LBL-01.md#S3.2", "tickets.jsonl#TKT-108"],
        "expected_manual_sources": ["LBL-01.md#S3.2"],
    },
    {
        "id": "XRL-04",
        "lang": "hi",
        "query": "belt patta ek taraf khisak raha hai kaise set kare",
        "expected_sources": ["CNV-01.md#S4.1", "tickets.jsonl#TKT-111"],
        "expected_manual_sources": ["CNV-01.md#S4.1"],
    },
    {
        "id": "XRL-05",
        "lang": "hi",
        "query": "box kholne wala arm beech mein atak gaya",
        "expected_sources": ["PMP-01.md#S5.2", "tickets.jsonl#TKT-119"],
        "expected_manual_sources": ["PMP-01.md#S5.2"],
    },
    {
        "id": "XRL-06",
        "lang": "ta",
        "query": "mudal motor soodu aagiduchu enna check pannanum",
        "expected_sources": ["MTR-01.md#S1.1", "MTR-01.md#S1.2", "MTR-01.md#S1.3", "tickets.jsonl#TKT-122"],
        "expected_manual_sources": ["MTR-01.md#S1.1", "MTR-01.md#S1.2", "MTR-01.md#S1.3"],
    },
    {
        "id": "XRL-07",
        "lang": "ta",
        "query": "kadaisi motor la sound jaasthi coupling shake aaguthu",
        "expected_sources": ["tickets.jsonl#TKT-103", "MTR-01.md#S1.2"],
        "expected_manual_sources": ["MTR-01.md#S1.2"],
    },
    {
        "id": "XRL-08",
        "lang": "ta",
        "query": "urundai sealer la pouch cut aagama jam aaguthu",
        "expected_sources": ["SLR-01.md#S2.1", "tickets.jsonl#TKT-106"],
        "expected_manual_sources": ["SLR-01.md#S2.1"],
    },
    {
        "id": "XRL-09",
        "lang": "ta",
        "query": "kaathu pump vacuum kammi ah irukku enna solli irukku",
        "expected_sources": ["PMP-01.md#S5.1", "tickets.jsonl#TKT-117"],
        "expected_manual_sources": ["PMP-01.md#S5.1"],
    },
    {
        "id": "XRL-10",
        "lang": "ta",
        "query": "suthi ottura machine la sticker crooked ah ottuthu",
        "expected_sources": ["LBL-01.md#S3.1", "tickets.jsonl#TKT-109"],
        "expected_manual_sources": ["LBL-01.md#S3.1"],
    },
]


def _latency_stats(samples_ms: list[float]) -> dict[str, float]:
    ordered = sorted(samples_ms)
    p95_idx = min(len(ordered) - 1, max(0, int(round(0.95 * (len(ordered) - 1)))))
    return {
        "mean_ms": round(statistics.mean(ordered), 3),
        "p50_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[p95_idx], 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
    }


def _load_corpus_docs(manuals_only: bool = False) -> list[dict[str, str]]:
    """Load raw manuals (and optionally tickets) from disk for linear-scan baseline."""
    docs: list[dict[str, str]] = []
    manuals_dir = ROOT_DIR / "data" / "manuals"
    for path in sorted(manuals_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        current_section = "HEADER"
        buf: list[str] = []
        for line in text.splitlines():
            if line.startswith("## "):
                if buf:
                    docs.append({
                        "source": f"{path.name}#{current_section}",
                        "text": "\n".join(buf),
                    })
                    buf = []
                current_section = line[3:].strip().split()[0]
            buf.append(line)
        if buf:
            docs.append({
                "source": f"{path.name}#{current_section}",
                "text": "\n".join(buf),
            })

    if not manuals_only:
        tickets_path = ROOT_DIR / "data" / "tickets.jsonl"
        for line in tickets_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            t = json.loads(line)
            docs.append({
                "source": f"tickets.jsonl#{t['id']}",
                "text": f"{t['equipment_id']} {t['symptom']} {t['root_cause']} {t['fix']}",
            })
    return docs


def _linear_keyword_scan(query: str, top_k: int = 4, manuals_only: bool = False) -> tuple[list[str], int]:
    """Simulate manual linear file read + case-insensitive keyword overlap scan."""
    docs = _load_corpus_docs(manuals_only=manuals_only)
    tokens = [tok.strip(".,?!:;()[]\"'").lower() for tok in query.split() if len(tok.strip(".,?!:;()[]\"'")) >= 3]
    scored: list[tuple[int, str]] = []
    bytes_scanned = 0
    for doc in docs:
        text_lower = doc["text"].lower()
        bytes_scanned += len(doc["text"].encode("utf-8"))
        hits = sum(1 for tok in tokens if tok in text_lower)
        if hits > 0:
            scored.append((hits, doc["source"]))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [src for _, src in scored[:top_k]], bytes_scanned


def benchmark_dim1_capture_latency(tmp_dir: Path) -> dict[str, Any]:
    """Dim 1: Time to capture & validate a handover vs linear file baseline."""
    guard = ActionGuard()
    sv_latencies: list[float] = []
    manual_latencies: list[float] = []
    equipment_path = ROOT_DIR / "data" / "equipment.json"
    manual_log_path = tmp_dir / "manual_handovers.jsonl"

    for idx, sc in enumerate(CAPTURE_SCENARIOS):
        sess = f"bench-cap-{idx}"

        # ShiftVoice pipeline: glossary lookup + ActionGuard propose + confirm + SQLite write
        t0 = time.perf_counter()
        _ = lookup_equipment(sc["slang_term"])
        prop = guard.propose_action(sess, "log_handover", {"record": sc["record"]})
        assert prop["accepted"] is True, prop
        conf = guard.confirm_action(
            sess,
            prop["pending_id"],
            True,
            executor=lambda _t, args: log_handover(args),
            expected_hash=prop["args_hash"],
        )
        assert conf["executed"] is True, conf
        sv_latencies.append((time.perf_counter() - t0) * 1000.0)

        # Simulated manual baseline: linear scan equipment.json + append unvalidated JSONL
        t1 = time.perf_counter()
        eq_list = json.loads(equipment_path.read_text(encoding="utf-8"))
        term_lower = sc["slang_term"].lower()
        _matched = next(
            (e["id"] for e in eq_list if term_lower in e.get("name", "").lower() or term_lower in " ".join(e.get("aliases", [])).lower()),
            None,
        )
        with manual_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(sc["record"]) + "\n")
        manual_latencies.append((time.perf_counter() - t1) * 1000.0)

    return {
        "scenarios": len(CAPTURE_SCENARIOS),
        "shiftvoice_pipeline": _latency_stats(sv_latencies),
        "manual_file_baseline": _latency_stats(manual_latencies),
    }


def benchmark_dim2_completeness() -> dict[str, Any]:
    """Dim 2: Completeness of 6 required handover fields enforced by ActionGuard."""
    guard = ActionGuard()
    manual_field_ratios: list[float] = []
    manual_complete_count = 0
    sv_caught_incomplete = 0
    sv_accepted_complete = 0
    sv_persisted_ratios: list[float] = []

    for idx, sc in enumerate(COMPLETENESS_SCENARIOS):
        rec = sc["record"]
        present = sum(1 for f in REQUIRED_HANDOVER_FIELDS if str(rec.get(f, "")).strip())
        manual_field_ratios.append(present / len(REQUIRED_HANDOVER_FIELDS))
        if present == len(REQUIRED_HANDOVER_FIELDS):
            manual_complete_count += 1

        prop = guard.propose_action(f"bench-cmp-{idx}", "log_handover", {"record": rec})
        if sc["expect_valid"]:
            if prop["accepted"]:
                sv_accepted_complete += 1
                sv_persisted_ratios.append(1.0)
        else:
            if not prop["accepted"]:
                sv_caught_incomplete += 1

    incomplete_total = sum(1 for sc in COMPLETENESS_SCENARIOS if not sc["expect_valid"])
    complete_total = sum(1 for sc in COMPLETENESS_SCENARIOS if sc["expect_valid"])

    return {
        "scenarios": len(COMPLETENESS_SCENARIOS),
        "required_fields": list(REQUIRED_HANDOVER_FIELDS),
        "manual_unvalidated_baseline": {
            "records_accepted": len(COMPLETENESS_SCENARIOS),
            "fully_complete_records": manual_complete_count,
            "fully_complete_pct": round(100.0 * manual_complete_count / len(COMPLETENESS_SCENARIOS), 1),
            "mean_field_completeness_pct": round(100.0 * statistics.mean(manual_field_ratios), 1),
        },
        "shiftvoice_action_guard": {
            "incomplete_inputs_rejected": sv_caught_incomplete,
            "incomplete_inputs_total": incomplete_total,
            "incomplete_rejection_rate_pct": round(100.0 * sv_caught_incomplete / incomplete_total, 1),
            "valid_inputs_accepted": sv_accepted_complete,
            "valid_inputs_total": complete_total,
            "persisted_field_completeness_pct": round(100.0 * statistics.mean(sv_persisted_ratios), 1),
        },
    }


def benchmark_dim3_safety_risk_detection(tmp_db_dir: Path) -> dict[str, Any]:
    """Dim 3: Surfacing critical/high open safety risks (e.g. HND-201) in top-5."""
    # Re-seed clean DB so Dim 1 writes don't alter baseline handovers
    seed_database(force=True)
    handovers_path = ROOT_DIR / "data" / "handovers.jsonl"

    sv_latencies: list[float] = []
    tail5_latencies: list[float] = []
    full_scan_latencies: list[float] = []

    sv_top5_ids: list[str] = []
    tail5_ids: list[str] = []

    for _ in range(10):
        t0 = time.perf_counter()
        briefing = get_briefing("Line 3", "Morning")
        sv_latencies.append((time.perf_counter() - t0) * 1000.0)
        sv_top5_ids = [item["id"] for item in briefing["items"]]

        t1 = time.perf_counter()
        raw_lines = [json.loads(line) for line in handovers_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        tail5 = raw_lines[-5:]
        tail5_latencies.append((time.perf_counter() - t1) * 1000.0)
        tail5_ids = [item["id"] for item in tail5]

        t2 = time.perf_counter()
        all_lines = [json.loads(line) for line in handovers_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        open_crit_high = [
            r for r in all_lines
            if r.get("status") == "open" and r.get("severity") in ("critical", "high")
        ]
        full_scan_latencies.append((time.perf_counter() - t2) * 1000.0)

    # Ground truth critical/high open risks in seeded handovers.jsonl
    seeded_rows = [json.loads(line) for line in handovers_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    expected_crit_high = [
        r["id"] for r in seeded_rows
        if r.get("status") == "open" and r.get("severity") in ("critical", "high")
    ]

    sv_recall = sum(1 for eid in expected_crit_high if eid in sv_top5_ids) / len(expected_crit_high)
    tail5_recall = sum(1 for eid in expected_crit_high if eid in tail5_ids) / len(expected_crit_high)

    return {
        "scenarios": 10,
        "expected_critical_high_open_ids": expected_crit_high,
        "shiftvoice_get_briefing": {
            "top5_ids": sv_top5_ids,
            "hnd_201_rank": (sv_top5_ids.index("HND-201") + 1) if "HND-201" in sv_top5_ids else None,
            "critical_high_top5_recall_pct": round(100.0 * sv_recall, 1),
            "latency": _latency_stats(sv_latencies),
        },
        "manual_tail5_unsorted_scan": {
            "tail5_ids": tail5_ids,
            "hnd_201_present": "HND-201" in tail5_ids,
            "critical_high_top5_recall_pct": round(100.0 * tail5_recall, 1),
            "latency": _latency_stats(tail5_latencies),
        },
        "manual_full_linear_scan": {
            "rows_scanned": len(seeded_rows),
            "found_ids": [r["id"] for r in open_crit_high],
            "latency": _latency_stats(full_scan_latencies),
        },
    }


def _evaluate_retrieval_set(scenarios: list[dict[str, Any]], use_lang: bool) -> dict[str, Any]:
    sv_latencies: list[float] = []
    manual_latencies: list[float] = []
    sv_hits = 0
    sv_manual_hits = 0
    manual_hits = 0
    manual_only_hits = 0
    sv_rr: list[float] = []
    manual_rr: list[float] = []
    sv_scores: list[float] = []
    bytes_scanned_per_query = 0
    has_manual_targets = all("expected_manual_sources" in sc for sc in scenarios)

    for sc in scenarios:
        q = sc["query"]
        expected = set(sc["expected_sources"])
        expected_manuals = set(sc.get("expected_manual_sources", []))
        lang = sc.get("lang") if use_lang else None

        t0 = time.perf_counter()
        if use_lang:
            _ = lookup_equipment(q)
        res = search_knowledge(q, lang=lang, top_k=4)
        sv_latencies.append((time.perf_counter() - t0) * 1000.0)

        sv_sources = [f"{p['source']}#{p['section']}" for p in res.get("passages", [])]
        sv_scores.append(float(res.get("top_score", 0.0)))
        sv_rank = next((i + 1 for i, s in enumerate(sv_sources) if s in expected), None)
        if res.get("found") and sv_rank is not None:
            sv_hits += 1
            sv_rr.append(1.0 / sv_rank)
        else:
            sv_rr.append(0.0)
        if has_manual_targets and res.get("found") and any(s in expected_manuals for s in sv_sources):
            sv_manual_hits += 1

        t1 = time.perf_counter()
        m_sources, bytes_scanned = _linear_keyword_scan(q, top_k=4)
        manual_latencies.append((time.perf_counter() - t1) * 1000.0)
        bytes_scanned_per_query = bytes_scanned

        m_rank = next((i + 1 for i, s in enumerate(m_sources) if s in expected), None)
        if m_rank is not None:
            manual_hits += 1
            manual_rr.append(1.0 / m_rank)
        else:
            manual_rr.append(0.0)

        if has_manual_targets:
            mo_sources, _ = _linear_keyword_scan(q, top_k=4, manuals_only=True)
            if any(s in expected_manuals for s in mo_sources):
                manual_only_hits += 1

    n = len(scenarios)
    out: dict[str, Any] = {
        "scenarios": n,
        "shiftvoice_search_knowledge": {
            "hit_at_4_count": sv_hits,
            "hit_at_4_pct": round(100.0 * sv_hits / n, 1),
            "mrr": round(statistics.mean(sv_rr), 4),
            "mean_top_score": round(statistics.mean(sv_scores), 4),
            "latency": _latency_stats(sv_latencies),
        },
        "manual_linear_keyword_scan": {
            "hit_at_4_count": manual_hits,
            "hit_at_4_pct": round(100.0 * manual_hits / n, 1),
            "mrr": round(statistics.mean(manual_rr), 4),
            "bytes_scanned_per_query": bytes_scanned_per_query,
            "latency": _latency_stats(manual_latencies),
        },
    }
    if has_manual_targets:
        out["english_manual_cross_lingual_hit_at_4"] = {
            "shiftvoice_pct": round(100.0 * sv_manual_hits / n, 1),
            "shiftvoice_count": sv_manual_hits,
            "manual_keyword_scan_pct": round(100.0 * manual_only_hits / n, 1),
            "manual_keyword_scan_count": manual_only_hits,
        }
    return out


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="shiftvoice_biz_bench_") as tmp:
        tmp_path = Path(tmp)
        os.environ["DB_PATH"] = str(tmp_path / "bench.db")
        get_settings.cache_clear()
        seed_database(force=True)

        # Warm up search backend once so cold-start index load is reported separately
        t_warm0 = time.perf_counter()
        backend = get_search_backend()
        warmup_ms = round((time.perf_counter() - t_warm0) * 1000.0, 3)

        results = {
            "environment": {
                "embedding_backend": backend.index_info.get("backend"),
                "embedding_model_id": backend.index_info.get("model_id"),
                "embedding_dimensions": backend.index_info.get("dimensions"),
                "index_chunk_count": backend.index_info.get("chunk_count"),
                "index_warmup_ms": warmup_ms,
            },
            "dim1_handover_capture_latency": benchmark_dim1_capture_latency(tmp_path),
            "dim2_handover_completeness": benchmark_dim2_completeness(),
            "dim3_safety_risk_detection": benchmark_dim3_safety_risk_detection(tmp_path),
            "dim4_procedure_lookup": _evaluate_retrieval_set(PROCEDURE_SCENARIOS, use_lang=False),
            "dim5_cross_language_fault_retrieval": _evaluate_retrieval_set(CROSS_LANG_SCENARIOS, use_lang=True),
        }

        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
