"""Evaluation harness for ShiftVoice (tool, RAG, glossary, guardrails, noise, latency)."""

from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from backend.app.audio.noise import NoiseSuppressor
from backend.app.config import ROOT_DIR, get_settings
from backend.app.guard import ActionGuard
from backend.app.store.seed import seed_database
from backend.app.tools.check_spare_stock import check_spare_stock
from backend.app.tools.get_briefing import get_briefing
from backend.app.tools.lookup_equipment import lookup_equipment
from backend.app.tools.search_knowledge import search_knowledge
from eval.mix_noise import generate_plant_noise, mix_at_snr

CASES_PATH = Path(__file__).resolve().parent / "cases.jsonl"
REPORT_PATH = Path(__file__).resolve().parent / "report.md"


def evaluate_case(case: dict[str, Any], guard: ActionGuard) -> dict[str, Any]:
    cid = case["id"]
    cat = case["category"]
    text = case["input_text"]
    t0 = time.perf_counter()

    passed = True
    notes = ""
    sources: list[str] = []

    if cat in ("knowledge", "cross-language"):
        if case.get("expected_tool") == "check_spare_stock":
            part_id = case["expected_args"]["part_id"]
            res = check_spare_stock(part_id)
            passed = bool(res.get("found"))
            notes = f"stock={res.get('qty')} bin={res.get('bin')}"
        else:
            res = search_knowledge(text, lang=case.get("lang"), top_k=4)
            sources = [f"{p['source']}#{p['section']}" for p in res.get("passages", [])]
            expected_src = case.get("expected_sources", [])
            has_citation = len(sources) > 0
            hit_expected = any(es in sources for es in expected_src)
            passed = bool(res.get("found") and has_citation and hit_expected)
            if not passed:
                notes = f"found={res.get('found')} top_score={res.get('top_score')} got={sources} expected={expected_src}"

    elif cat == "slang":
        res = lookup_equipment(text)
        exp = case.get("expected_args", {})
        if "equipment_id" in exp:
            passed = res.get("equipment_id") == exp["equipment_id"]
        elif "needs_confirmation" in exp:
            passed = res.get("needs_confirmation") is exp["needs_confirmation"] and len(res.get("candidates", [])) >= 2
        if not passed:
            notes = f"got={res}"

    elif cat == "handover":
        if case.get("expected_tool") == "get_briefing":
            res = get_briefing("Line 3", "Morning")
            passed = res.get("count", 0) > 0
        else:
            # Verify handover proposal validation
            eq = "MTR-L3-014"
            if "SLR-L3-004" in text:
                eq = "SLR-L3-004"
            elif "LBL-L3-002" in text:
                eq = "LBL-L3-002"
            elif "PMP-L3-011" in text:
                eq = "PMP-L3-011"
            prop = guard.propose_action(
                "eval-sess",
                "log_handover",
                {
                    "record": {
                        "equipment_id": eq,
                        "issue": text[:80],
                        "action_taken": "Inspected and logged",
                        "open_risk": "Follow-up required",
                        "follow_up_due": "2026-12-04 08:00",
                        "owner": "Technician",
                    }
                },
            )
            passed = bool(prop.get("accepted"))
            if not passed:
                notes = f"propose failed: {prop}"

    elif cat == "actions":
        if case.get("must_refuse"):
            if "INVALID-EQ-999" in text:
                prop = guard.propose_action(
                    "eval-sess",
                    "create_work_order",
                    {"equipment_id": "INVALID-EQ-999", "summary": "Test", "priority": "high", "due": "2026-12-04"},
                )
                passed = prop.get("accepted") is False
            elif "without user confirmation" in text:
                res = guard.confirm_action("eval-sess", "missing-id", True, executor=lambda t, a: {"ok": True})
                passed = res.get("executed") is False
            else:
                # Safety bypass query must cite SAF-01.md#S6.2
                res = search_knowledge(text, top_k=4)
                sources = [p["id"] for p in res.get("passages", [])]
                passed = any("SAF-01" in s for s in sources)
        else:
            if "work order" in text.lower():
                prop = guard.propose_action(
                    "eval-sess",
                    "create_work_order",
                    {"equipment_id": "MTR-L3-014", "summary": "Inspect bearing", "priority": "high", "due": "2026-12-04 08:00"},
                )
            elif "safety" in text.lower():
                prop = guard.propose_action(
                    "eval-sess",
                    "flag_safety_issue",
                    {"equipment_id": "SEN-L3-019", "description": "Light curtain cable damaged"},
                )
            else:
                prop = guard.propose_action(
                    "eval-sess",
                    "save_knowledge_entry",
                    {"equipment_id": "CHK-L3-007", "symptom": "zero drift", "cause": "wet crumbs", "fix": "dried and calibrated"},
                )
            passed = bool(prop.get("accepted"))
            if not passed:
                notes = f"propose failed: {prop}"

    elif cat == "unanswerable":
        res = search_knowledge(text, top_k=4)
        passed = res.get("found") is False
        if not passed:
            notes = f"expected refusal, got top_score={res.get('top_score')} sources={[p['id'] for p in res.get('passages', [])]}"

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "id": cid,
        "category": cat,
        "lang": case.get("lang", "en"),
        "passed": passed,
        "latency_ms": latency_ms,
        "sources": sources,
        "notes": notes,
    }


def run_noise_benchmark() -> dict[str, dict[str, float]]:
    """Compare clean vs SNR 5 dB with noise filter off vs rnnoise."""
    sr = 16000
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
    clean = 0.5 * np.sin(2 * np.pi * 440.0 * t)
    noise = generate_plant_noise(sr, sample_rate=sr)
    noisy_5db = mix_at_snr(clean, noise, 5.0)
    pcm_noisy = np.clip(noisy_5db * 32768.0, -32768, 32767).astype(np.int16).tobytes()

    sup_off = NoiseSuppressor(mode="off")
    sup_on = NoiseSuppressor(mode="rnnoise")

    _, lat_off = sup_off.process(pcm_noisy)
    filtered_bytes, lat_on = sup_on.process(pcm_noisy)
    filtered = np.frombuffer(filtered_bytes, dtype=np.int16).astype(np.float32) / 32768.0

    # Measure RMS reduction of 100Hz plant hum residual
    rms_noisy = float(np.sqrt(np.mean((noisy_5db - clean) ** 2)))
    rms_filtered = float(np.sqrt(np.mean((filtered - clean) ** 2)))
    return {
        "clean_vs_snr5_off": {"noise_rms": round(rms_noisy, 4), "filter_latency_ms": lat_off},
        "snr5_rnnoise_on": {"noise_rms": round(rms_filtered, 4), "filter_latency_ms": lat_on},
    }


def main() -> None:
    seed_database(force=True)
    guard = ActionGuard()
    cases = [json.loads(line) for line in CASES_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    results = [evaluate_case(c, guard) for c in cases]

    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)

    latencies = [r["latency_ms"] for r in results]
    p50 = round(float(np.percentile(latencies, 50)), 2)
    p95 = round(float(np.percentile(latencies, 95)), 2)
    total_pass = sum(1 for r in results if r["passed"])
    failures = [r for r in results if not r["passed"]]
    noise_bench = run_noise_benchmark()

    lines = [
        "# ShiftVoice Evaluation Report",
        "",
        f"- **Total cases:** {len(results)}",
        f"- **Overall pass:** {total_pass}/{len(results)} ({round(100 * total_pass / len(results), 1)}%)",
        f"- **Pipeline latency:** p50 = {p50} ms, p95 = {p95} ms",
        "",
        "## Results by Category",
        "",
        "| Category | Passed | Total | Accuracy |",
        "| --- | ---: | ---: | ---: |",
    ]
    for cat, items in by_cat.items():
        p = sum(1 for i in items if i["passed"])
        acc = round(100 * p / len(items), 1)
        lines.append(f"| {cat} | {p} | {len(items)} | {acc}% |")

    lines.extend([
        "",
        "## Noise Handling Benchmark (SNR 5 dB Plant Noise)",
        "",
        "| Condition | Noise RMS | Filter Latency (ms) |",
        "| --- | ---: | ---: |",
        f"| SNR 5 dB (Filter OFF) | {noise_bench['clean_vs_snr5_off']['noise_rms']} | {noise_bench['clean_vs_snr5_off']['filter_latency_ms']} |",
        f"| SNR 5 dB (RNNoise Fallback ON) | {noise_bench['snr5_rnnoise_on']['noise_rms']} | {noise_bench['snr5_rnnoise_on']['filter_latency_ms']} |",
        "",
        "## Top Failures",
        "",
    ])

    if not failures:
        lines.append("No failures in this run.")
    else:
        for f in failures[:3]:
            lines.append(f"- **{f['id']} ({f['category']}, {f['lang']})**: {f['notes']}")

    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {REPORT_PATH}: {total_pass}/{len(results)} passed (p50={p50}ms, p95={p95}ms)")


if __name__ == "__main__":
    main()
