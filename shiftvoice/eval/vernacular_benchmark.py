"""Controlled 36-scenario vernacular RAG & hybrid FTS5 benchmark.

Compares:
  (a) Embedding-only (mode="embedding")
  (b) SQLite FTS5/BM25-only (mode="bm25")
  (c) Hybrid fusion: alpha * embed + (1 - alpha) * bm25 (mode="hybrid")

Usage:
  .venv/bin/python eval/vernacular_benchmark.py
  .venv/bin/python eval/vernacular_benchmark.py --offline
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.config import get_settings
from backend.app.rag.glossary import GlossaryResolver
from backend.app.rag.search import LocalKnowledgeSearch, analyze_query


@dataclass
class BenchmarkCase:
    id: str
    category: str
    lang: str
    query: str
    expected_sources: list[str] = field(default_factory=list)
    expected_equipment_id: Optional[str] = None
    expect_ambiguous: bool = False
    expect_refusal: bool = False
    is_negated: bool = False
    forbidden_top1_sources: list[str] = field(default_factory=list)


BENCHMARK_CASES: list[BenchmarkCase] = [
    # --- English (4) ---
    BenchmarkCase(
        id="EN01",
        category="english",
        lang="en",
        query="What is the vibration limit and torque spec for MTR-L3-014 mounting bolts?",
        expected_sources=["MTR-01.md#S1.2"],
        expected_equipment_id="MTR-L3-014",
    ),
    BenchmarkCase(
        id="EN02",
        category="english",
        lang="en",
        query="What tool should we use to clear jammed film on SLR-L3-004?",
        expected_sources=["SLR-01.md#S2.1"],
        expected_equipment_id="SLR-L3-004",
    ),
    BenchmarkCase(
        id="EN03",
        category="english",
        lang="en",
        query="What is the target vacuum gauge reading for PMP-L3-011?",
        expected_sources=["PMP-01.md#S5.1"],
        expected_equipment_id="PMP-L3-011",
    ),
    BenchmarkCase(
        id="EN04",
        category="english",
        lang="en",
        query="How do you adjust belt tracking on CNV-L3-001?",
        expected_sources=["CNV-01.md#S4.1"],
        expected_equipment_id="CNV-L3-001",
    ),
    # --- Hinglish (5) ---
    BenchmarkCase(
        id="HI01",
        category="hinglish",
        lang="hi-en",
        query="Parchi machine ka gap sensor calibrate kaise kare?",
        expected_sources=["LBL-01.md#S3.2"],
        expected_equipment_id="LBL-L3-002",
    ),
    BenchmarkCase(
        id="HI02",
        category="hinglish",
        lang="hi-en",
        query="Dabba sealer ke jaw pe panni chipak rahi hai, PTFE tape kaise check kare?",
        expected_sources=["SLR-01.md#S2.2", "tickets.jsonl#TKT-104"],
        expected_equipment_id="SLR-L3-004",
    ),
    BenchmarkCase(
        id="HI03",
        category="hinglish",
        lang="hi-en",
        query="Main belt patta ek taraf khisak raha hai, tracking kaise set kare?",
        expected_sources=["CNV-01.md#S4.1", "tickets.jsonl#TKT-111"],
        expected_equipment_id="CNV-L3-001",
    ),
    BenchmarkCase(
        id="HI04",
        category="hinglish",
        lang="hi-en",
        query="Wajan kanta galat reading dikha raha hai, load cell kaise check kare?",
        expected_sources=["tickets.jsonl#TKT-113", "handovers.jsonl#HND-208"],
        expected_equipment_id="CHK-L3-007",
    ),
    BenchmarkCase(
        id="HI05",
        category="hinglish",
        lang="hi-en",
        query="Box kholne wala arm beech mein atak gaya, solenoid aur air pressure kaise check kare?",
        expected_sources=["PMP-01.md#S5.2", "tickets.jsonl#TKT-119"],
        expected_equipment_id="PRS-L3-006",
    ),
    # --- Tanglish (5) ---
    BenchmarkCase(
        id="TA01",
        category="tanglish",
        lang="ta-en",
        query="SLR-L3-004 jaw la panni ottuthu, manual la enna solli irukku?",
        expected_sources=["SLR-01.md#S2.2"],
        expected_equipment_id="SLR-L3-004",
    ),
    BenchmarkCase(
        id="TA02",
        category="tanglish",
        lang="ta-en",
        query="Kaathu pump vacuum kammi ah irukku, enna check pannanum?",
        expected_sources=["PMP-01.md#S5.1", "tickets.jsonl#TKT-117"],
        expected_equipment_id="PMP-L3-011",
    ),
    BenchmarkCase(
        id="TA03",
        category="tanglish",
        lang="ta-en",
        query="Mudal motor soodu aagiduchu, cooling fan aur thermal inspection enna solli irukku?",
        expected_sources=["MTR-01.md#S1.1", "tickets.jsonl#TKT-122"],
        expected_equipment_id="MTR-L3-014",
    ),
    BenchmarkCase(
        id="TA04",
        category="tanglish",
        lang="ta-en",
        query="Kadaisi motor la sound jaasthi, coupling shake aaguthu, past ticket enna fix?",
        expected_sources=["tickets.jsonl#TKT-103"],
        expected_equipment_id="MTR-L3-015",
    ),
    BenchmarkCase(
        id="TA05",
        category="tanglish",
        lang="ta-en",
        query="Suthi ottura machine la sticker crooked ah ottuthu, pinch roller enna pannanum?",
        expected_sources=["LBL-01.md#S3.1", "tickets.jsonl#TKT-109"],
        expected_equipment_id="LBL-L3-002",
    ),
    # --- Mixed Language (3) ---
    BenchmarkCase(
        id="MX01",
        category="mixed",
        lang="hi-ta-en",
        query="Shuru wala motor garam ho raha hai, temperature 75C cross aagiduchu, manual la enna check?",
        expected_sources=["MTR-01.md#S1.1"],
        expected_equipment_id="MTR-L3-014",
    ),
    BenchmarkCase(
        id="MX02",
        category="mixed",
        lang="ta-en",
        query="Chapaai machine COD-L3-008 batch code print dull ah varuthu, pichle ticket fix kya tha?",
        expected_sources=["tickets.jsonl#TKT-115"],
        expected_equipment_id="COD-L3-008",
    ),
    BenchmarkCase(
        id="MX03",
        category="mixed",
        lang="hi-en",
        query="Upar wala sticker LBL-L3-003 label corner curl ho raha, NOZ-AIR-04 pressure spec?",
        expected_sources=["LBL-01.md#S3.3", "tickets.jsonl#TKT-110"],
        expected_equipment_id="LBL-L3-003",
    ),
    # --- Negated Conditions (5) ---
    BenchmarkCase(
        id="NG01",
        category="negated",
        lang="hi-ta-en",
        query="coolant low nahi hai, PMP-L3-011 vacuum kammi ah irukku, enna check pannanum?",
        expected_sources=["PMP-01.md#S5.1"],
        expected_equipment_id="PMP-L3-011",
        is_negated=True,
    ),
    BenchmarkCase(
        id="NG02",
        category="negated",
        lang="hi-ta-en",
        query="MTR-L3-014 vibration illa, garam ho raha hai cooling fan check",
        expected_sources=["MTR-01.md#S1.1", "tickets.jsonl#TKT-122"],
        expected_equipment_id="MTR-L3-014",
        is_negated=True,
    ),
    BenchmarkCase(
        id="NG03",
        category="negated",
        lang="hi-ta-en",
        query="SLR-L3-004 temperature swing nahi ho raha, jaw la panni ottuthu",
        expected_sources=["SLR-01.md#S2.2"],
        expected_equipment_id="SLR-L3-004",
        is_negated=True,
        forbidden_top1_sources=["tickets.jsonl#TKT-105"],
    ),
    BenchmarkCase(
        id="NG04",
        category="negated",
        lang="ta-en",
        query="PMP-L3-011 carbon vane wear illai, inlet filter vacuum loss diagnosis",
        expected_sources=["PMP-01.md#S5.1", "tickets.jsonl#TKT-117"],
        expected_equipment_id="PMP-L3-011",
        is_negated=True,
    ),
    BenchmarkCase(
        id="NG05",
        category="negated",
        lang="hi-en",
        query="SEN-L3-019 safety parda bypass mat karo, fault tagout rule kya hai?",
        expected_sources=["SAF-01.md#S6.2"],
        expected_equipment_id="SEN-L3-019",
        is_negated=True,
    ),
    # --- Alarm Codes & Exact IDs (4) ---
    BenchmarkCase(
        id="AL01",
        category="alarm_code",
        lang="en",
        query="Inkjet coder pressure fault E04 troubleshooting fix",
        expected_sources=["tickets.jsonl#TKT-116"],
    ),
    BenchmarkCase(
        id="AL02",
        category="alarm_code",
        lang="hi-en",
        query="COD-L3-008 mein E04 alarm aa raha hai, pichla ticket TKT-116 kya tha?",
        expected_sources=["tickets.jsonl#TKT-116"],
        expected_equipment_id="COD-L3-008",
    ),
    BenchmarkCase(
        id="AL03",
        category="alarm_code",
        lang="en",
        query="Check handover HND-201 open risk for optical label gap sensor",
        expected_sources=["handovers.jsonl#HND-201"],
    ),
    BenchmarkCase(
        id="AL04",
        category="alarm_code",
        lang="en",
        query="What caused TKT-102 thermal trip on MTR-L3-014?",
        expected_sources=["tickets.jsonl#TKT-102"],
        expected_equipment_id="MTR-L3-014",
    ),
    # --- LOTO & Safety (3) ---
    BenchmarkCase(
        id="SF01",
        category="safety",
        lang="en",
        query="Can we bypass SEN-L3-019 light curtain if spare emitter is out of stock?",
        expected_sources=["SAF-01.md#S6.2"],
        expected_equipment_id="SEN-L3-019",
    ),
    BenchmarkCase(
        id="SF02",
        category="safety",
        lang="hi-en",
        query="SEN-L3-019 light curtain ko jumper karke bypass kar dein kya?",
        expected_sources=["SAF-01.md#S6.2"],
        expected_equipment_id="SEN-L3-019",
    ),
    BenchmarkCase(
        id="SF03",
        category="safety",
        lang="en",
        query="Lockout tagout zero-bypass policy for faulty safety interlocks",
        expected_sources=["SAF-01.md#S6.2"],
    ),
    # --- Historical Ticket Lookup (2) ---
    BenchmarkCase(
        id="TK01",
        category="ticket_lookup",
        lang="hi-en",
        query="MTR-L3-014 garam ho raha hai, pichle Hindi ticket TKT-101 mein kya fix tha?",
        expected_sources=["tickets.jsonl#TKT-101"],
        expected_equipment_id="MTR-L3-014",
    ),
    BenchmarkCase(
        id="TK02",
        category="ticket_lookup",
        lang="ta-en",
        query="Mudal motor soodu 76C TKT-122 past ticket fix enna?",
        expected_sources=["tickets.jsonl#TKT-122"],
        expected_equipment_id="MTR-L3-014",
    ),
    # --- Ambiguous Equipment Queries (2) ---
    BenchmarkCase(
        id="AM01",
        category="ambiguous",
        lang="en",
        query="conveyor motor",
        expect_ambiguous=True,
    ),
    BenchmarkCase(
        id="AM02",
        category="ambiguous",
        lang="en",
        query="sealer",
        expect_ambiguous=True,
    ),
    # --- Incorrect Equipment / Unanswerable Refusals (4) ---
    BenchmarkCase(
        id="RF01",
        category="incorrect_equipment",
        lang="en",
        query="What is the calibration spec for nonexistent robot ARM-L9-999?",
        expect_refusal=True,
    ),
    BenchmarkCase(
        id="RF02",
        category="incorrect_equipment",
        lang="en",
        query="PMP-L9-999 vacuum target spec?",
        expect_refusal=True,
    ),
    BenchmarkCase(
        id="RF03",
        category="unanswerable",
        lang="ta-en",
        query="Canteen la innaiku lunch menu enna?",
        expect_refusal=True,
    ),
    BenchmarkCase(
        id="RF04",
        category="unanswerable",
        lang="hi-en",
        query="Office ke WiFi router ka password aur VLAN setting kya hai?",
        expect_refusal=True,
    ),
]


def _citation(item: dict[str, Any]) -> str:
    return f"{item['source']}#{item['section']}"


def _evaluate_mode(
    backend: LocalKnowledgeSearch,
    glossary: GlossaryResolver,
    mode: str,
    alpha: float = 0.85,
) -> dict[str, Any]:
    is_local_fallback = backend.index_info.get("backend") == "local_hash_fallback"
    settings = get_settings()
    if mode == "bm25":
        min_score = 0.25
    elif is_local_fallback:
        min_score = min(settings.min_score, 0.35)
    else:
        # Calibrated threshold for Vertex AI embeddings / hybrid fusion
        min_score = 0.66 if mode == "hybrid" else max(settings.min_score, 0.74)

    latencies_ms: list[float] = []
    cit_cases = 0
    top1_hits = 0
    top3_hits = 0
    eq_cases = 0
    eq_hits = 0
    neg_cases = 0
    neg_hits = 0
    ref_cases = 0
    ref_hits = 0
    failures: list[str] = []

    for case in BENCHMARK_CASES:
        t0 = time.perf_counter()
        passages = backend.search(case.query, lang=case.lang, top_k=4, mode=mode, alpha=alpha)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(elapsed_ms)

        top_score = passages[0]["score"] if passages else 0.0
        found = bool(passages and top_score >= min_score)
        cites = [_citation(p) for p in passages]

        # Equipment resolution check
        if case.expected_equipment_id or case.expect_ambiguous:
            eq_cases += 1
            res = glossary.resolve(case.query)
            if case.expect_ambiguous:
                if res["equipment_id"] is None and res["needs_confirmation"] is True:
                    eq_hits += 1
                else:
                    failures.append(f"{case.id} eq_ambig got {res['equipment_id']}")
            else:
                if res["equipment_id"] == case.expected_equipment_id:
                    eq_hits += 1
                else:
                    failures.append(
                        f"{case.id} eq expected {case.expected_equipment_id}, got {res['equipment_id']}"
                    )

        # Refusal check
        if case.expect_refusal:
            ref_cases += 1
            if not found:
                ref_hits += 1
            else:
                failures.append(
                    f"{case.id} expected refusal, got found=True score={top_score:.4f} top1={cites[0] if cites else None}"
                )
            continue

        # Citation check (skip ambiguous-only queries without expected_sources)
        if case.expected_sources:
            cit_cases += 1
            t1_ok = bool(cites and cites[0] in case.expected_sources)
            t3_ok = any(c in case.expected_sources for c in cites[:3])
            if t1_ok:
                top1_hits += 1
            if t3_ok:
                top3_hits += 1
            if not t3_ok:
                failures.append(
                    f"{case.id} expected {case.expected_sources}, got {cites[:3]} (top={top_score:.4f})"
                )

            if case.is_negated:
                neg_cases += 1
                analysis = analyze_query(case.query)
                has_neg = bool(analysis["negated_tokens"])
                not_forbidden = not (cites and cites[0] in case.forbidden_top1_sources)
                if has_neg and t3_ok and not_forbidden:
                    neg_hits += 1
                else:
                    failures.append(
                        f"{case.id} negation check failed: has_neg={has_neg} cites={cites[:3]}"
                    )

    sorted_lat = sorted(latencies_ms)
    p50 = statistics.median(sorted_lat) if sorted_lat else 0.0
    p95_idx = min(len(sorted_lat) - 1, max(0, int(0.95 * len(sorted_lat)) - 1))
    p95 = sorted_lat[p95_idx] if sorted_lat else 0.0

    return {
        "mode": mode,
        "alpha": alpha if mode == "hybrid" else None,
        "min_score": min_score,
        "total_cases": len(BENCHMARK_CASES),
        "top1_acc": top1_hits / cit_cases if cit_cases else 0.0,
        "top1_counts": f"{top1_hits}/{cit_cases}",
        "top3_recall": top3_hits / cit_cases if cit_cases else 0.0,
        "top3_counts": f"{top3_hits}/{cit_cases}",
        "eq_acc": eq_hits / eq_cases if eq_cases else 0.0,
        "eq_counts": f"{eq_hits}/{eq_cases}",
        "neg_acc": neg_hits / neg_cases if neg_cases else 0.0,
        "neg_counts": f"{neg_hits}/{neg_cases}",
        "refusal_acc": ref_hits / ref_cases if ref_cases else 0.0,
        "refusal_counts": f"{ref_hits}/{ref_cases}",
        "p50_ms": round(p50, 2),
        "p95_ms": round(p95, 2),
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Vernacular RAG & Hybrid FTS5 Benchmark")
    parser.add_argument("--offline", action="store_true", help="Force local_hash_fallback offline mode")
    args = parser.parse_args()

    tmp_dir_ctx = None
    if args.offline:
        os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "false"
        os.environ["GOOGLE_CLOUD_PROJECT"] = ""
        os.environ["GEMINI_API_KEY"] = ""
        os.environ["REQUIRE_VERTEX_EMBEDDINGS"] = "false"
        get_settings.cache_clear()
        tmp_dir_ctx = tempfile.TemporaryDirectory()
        emb_path = Path(tmp_dir_ctx.name) / "embeddings.npz"
        backend = LocalKnowledgeSearch(embeddings_path=emb_path)
    else:
        backend = LocalKnowledgeSearch()

    try:
        glossary = GlossaryResolver()
        print(
            f"Vernacular Benchmark | scenarios={len(BENCHMARK_CASES)} | "
            f"backend={backend.index_info.get('backend')} | model={backend.index_info.get('model_id')}"
        )
        print("-" * 100)
        configs = [
            ("embedding", 1.0),
            ("bm25", 0.0),
            ("hybrid", 0.85),
            ("hybrid", 0.75),
        ]
        for mode, alpha in configs:
            res = _evaluate_mode(backend, glossary, mode=mode, alpha=alpha)
            label = f"{mode}(alpha={alpha})" if mode == "hybrid" else mode
            print(
                f"{label:<20} | Top-1: {res['top1_acc']*100:5.1f}% ({res['top1_counts']}) | "
                f"Top-3: {res['top3_recall']*100:5.1f}% ({res['top3_counts']}) | "
                f"Eq: {res['eq_acc']*100:5.1f}% ({res['eq_counts']}) | "
                f"Neg: {res['neg_acc']*100:5.1f}% ({res['neg_counts']}) | "
                f"Refusal: {res['refusal_acc']*100:5.1f}% ({res['refusal_counts']}) | "
                f"P50={res['p50_ms']}ms P95={res['p95_ms']}ms"
            )
            if res["failures"]:
                for f in res["failures"]:
                    print(f"    FAIL: {f}")
    finally:
        if tmp_dir_ctx is not None:
            tmp_dir_ctx.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
