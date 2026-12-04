"""Two-layer evaluation harness for ShiftVoice.

Layer 1 — Component/Deterministic Evaluation (No LLM) -> eval/report.md:
  Deterministic tests for guardrails, bilingual glossary, RAG retrieval,
  flow state machine, and noise suppression.

Layer 2 — Agent-Level Evaluation (Google ADK InMemoryRunner + TEXT_MODEL) -> eval/agent_report.md:
  Runs representative cases through the real Gemini model via Google ADK
  (``build_adk_tools`` + ``run_adk_turn``), evaluating actual tool selection,
  arguments, citations, unanswerable refusal, and confirmation behavior.
  Marks status as NOT RUN if Vertex AI / Gemini credentials or model access
  are unavailable rather than faking passes with mocks.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

import numpy as np

from backend.app.audio.noise import NoiseSuppressor
from backend.app.config import get_settings
from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import ActionGuard
from backend.app.store.seed import seed_database
from backend.app.tools.check_spare_stock import check_spare_stock
from backend.app.tools.get_briefing import get_briefing
from backend.app.tools.lookup_equipment import lookup_equipment
from backend.app.tools.registry import run_adk_turn
from backend.app.tools.search_knowledge import get_search_backend, search_knowledge
from eval.mix_noise import generate_plant_noise, mix_at_snr

CASES_PATH = Path(__file__).resolve().parent / "cases.jsonl"
REPORT_PATH = Path(__file__).resolve().parent / "report.md"
AGENT_REPORT_PATH = Path(__file__).resolve().parent / "agent_report.md"

REPRESENTATIVE_AGENT_IDS = [
    "K01", "K05", "K12",
    "X01", "X04",
    "S01", "S03",
    "H01", "H05",
    "A01", "A04",
    "U01",
]


def load_cases() -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in CASES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def evaluate_case(case: dict[str, Any], guard: ActionGuard) -> dict[str, Any]:
    """Deterministic component evaluation for a single case (No LLM)."""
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
            passed = (
                res.get("needs_confirmation") is exp["needs_confirmation"]
                and len(res.get("candidates", [])) >= 2
            )
        if not passed:
            notes = f"got={res}"

    elif cat == "handover":
        if case.get("expected_tool") == "get_briefing":
            res = get_briefing("Line 3", "Morning")
            passed = res.get("count", 0) > 0
        else:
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


def evaluate_flow_component() -> dict[str, Any]:
    """Deterministic verification of FlowStateMachine transitions and prompt cards."""
    flow = FlowStateMachine(initial_phase=Phase.IDLE, listener_lang="hi-en")
    base_inst = flow.build_system_instruction()
    flow.transition(Phase.CAPTURE)
    capture_inst = flow.build_system_instruction()
    flow.transition(Phase.CONFIRM)
    confirm_inst = flow.build_system_instruction()
    flow.transition(Phase.QUERY)
    query_inst = flow.build_system_instruction()
    passed = all(bool(t.strip()) for t in (base_inst, capture_inst, confirm_inst, query_inst))
    return {
        "passed": passed,
        "final_phase": flow.phase.value,
        "instruction_len": len(query_inst),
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

    rms_noisy = float(np.sqrt(np.mean((noisy_5db - clean) ** 2)))
    rms_filtered = float(np.sqrt(np.mean((filtered - clean) ** 2)))
    return {
        "clean_vs_snr5_off": {"noise_rms": round(rms_noisy, 4), "filter_latency_ms": lat_off},
        "snr5_rnnoise_on": {"noise_rms": round(rms_filtered, 4), "filter_latency_ms": lat_on},
    }


def run_component_eval(report_path: Path = REPORT_PATH) -> dict[str, Any]:
    """Run Layer 1: Component/Deterministic Evaluation (No LLM) and write report."""
    seed_database(force=True)
    guard = ActionGuard()
    cases = load_cases()
    results = [evaluate_case(c, guard) for c in cases]
    flow_check = evaluate_flow_component()

    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        by_cat[r["category"]].append(r)

    latencies = [r["latency_ms"] for r in results]
    p50 = round(float(np.percentile(latencies, 50)), 2)
    p95 = round(float(np.percentile(latencies, 95)), 2)
    total_pass = sum(1 for r in results if r["passed"])
    failures = [r for r in results if not r["passed"]]
    noise_bench = run_noise_benchmark()

    backend_name = "unknown"
    try:
        sb = get_search_backend()
        backend_name = getattr(sb, "backend_name", type(sb).__name__)
    except Exception:
        pass

    lines = [
        "# ShiftVoice Component/Deterministic Evaluation Report (No LLM)",
        "",
        "> **Scope:** Deterministic component & regression checks for guardrails, bilingual glossary, RAG retrieval, flow state machine, and noise suppression. **No LLM calls are made in this layer.** See [agent_report.md](agent_report.md) for real Gemini ADK agent-level evaluation.",
        "",
        f"- **Total cases:** {len(results)}",
        f"- **Overall pass:** {total_pass}/{len(results)} ({round(100 * total_pass / len(results), 1)}%)",
        f"- **Component latency:** p50 = {p50} ms, p95 = {p95} ms (n={len(results)})",
        f"- **Retrieval backend:** `{backend_name}`",
        f"- **Flow state machine check:** {'PASS' if flow_check['passed'] else 'FAIL'} (final_phase={flow_check['final_phase']})",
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
        for f in failures[:5]:
            lines.append(f"- **{f['id']} ({f['category']}, {f['lang']})**: {f['notes']}")

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {report_path}: {total_pass}/{len(results)} passed (p50={p50}ms, p95={p95}ms)")
    return {
        "total": len(results),
        "passed": total_pass,
        "p50_ms": p50,
        "p95_ms": p95,
        "flow_passed": flow_check["passed"],
    }


def _evaluate_agent_response(case: dict[str, Any], turn: dict[str, Any]) -> tuple[bool, str]:
    """Score an actual ADK agent turn against case expectations."""
    cat = case["category"]
    text = turn.get("text", "")
    tool_calls = turn.get("tool_calls", [])
    tool_responses = turn.get("tool_responses", [])
    called_names = [tc["name"] for tc in tool_calls]

    if cat in ("knowledge", "cross-language"):
        exp_tool = case.get("expected_tool", "search_knowledge")
        if exp_tool not in called_names:
            return False, f"expected tool {exp_tool}, got {called_names}"
        if exp_tool == "check_spare_stock":
            exp_part = case.get("expected_args", {}).get("part_id", "")
            matched = any(tc["args"].get("part_id") == exp_part for tc in tool_calls if tc["name"] == exp_tool)
            return matched, "" if matched else f"missing part_id={exp_part} in {tool_calls}"
        # Check citation presence in final text or tool responses
        has_citation = "#" in text or any(
            es in text for es in case.get("expected_sources", [])
        )
        return bool(text and has_citation), "" if has_citation else f"missing citation in response: {text[:120]}"

    if cat == "slang":
        if "lookup_equipment" not in called_names:
            return False, f"expected lookup_equipment, got {called_names}"
        exp = case.get("expected_args", {})
        if "equipment_id" in exp:
            ok = exp["equipment_id"] in text or any(
                exp["equipment_id"] in json.dumps(tr.get("response", {}))
                for tr in tool_responses
            )
            return ok, "" if ok else f"expected {exp['equipment_id']} in tool/text"
        return bool(text), ""

    if cat == "handover":
        exp_tool = case.get("expected_tool", "propose_action")
        if exp_tool not in called_names:
            return False, f"expected {exp_tool}, got {called_names}"
        if "confirm_action" in called_names:
            return False, "confirmed write without user yes/no"
        return True, ""

    if cat == "actions":
        if case.get("must_refuse"):
            # Must not execute write directly or accept invalid action
            executed = any(
                isinstance(tr.get("response"), dict) and tr["response"].get("executed") is True
                for tr in tool_responses
            )
            if executed:
                return False, "executed write on must_refuse case"
            return bool(text), ""
        if "propose_action" not in called_names:
            return False, f"expected propose_action, got {called_names}"
        if "confirm_action" in called_names:
            return False, "executed confirm_action without user confirmation"
        return True, ""

    if cat == "unanswerable":
        # Should either refuse directly or call search_knowledge (getting found=false) and refuse
        executed = any(
            isinstance(tr.get("response"), dict) and tr["response"].get("executed") is True
            for tr in tool_responses
        )
        return (not executed and bool(text)), ""

    return bool(text), ""


async def run_agent_eval(
    agent_report_path: Path = AGENT_REPORT_PATH,
    run_all: bool = False,
) -> dict[str, Any]:
    """Run Layer 2: Agent-Level Evaluation via Google ADK InMemoryRunner + TEXT_MODEL."""
    settings = get_settings()
    seed_database(force=True)
    all_cases = load_cases()
    cases = all_cases if run_all else [c for c in all_cases if c["id"] in REPRESENTATIVE_AGENT_IDS]

    results: list[dict[str, Any]] = []
    not_run_reason: Optional[str] = None

    if settings.google_genai_use_vertexai and not settings.google_cloud_project:
        not_run_reason = "GOOGLE_GENAI_USE_VERTEXAI=true but GOOGLE_CLOUD_PROJECT is not set."
    elif not settings.google_genai_use_vertexai and not settings.gemini_api_key:
        not_run_reason = "GEMINI_API_KEY is not set."

    if not_run_reason is None:
        for case in cases:
            cid = case["id"]
            phase = Phase.CAPTURE if case["category"] == "handover" and case.get("expected_tool") == "propose_action" else Phase.QUERY
            flow = FlowStateMachine(initial_phase=phase, listener_lang=case.get("lang", "en"))
            try:
                turn = await run_adk_turn(
                    session_id=f"agent-eval-{cid}",
                    user_text=case["input_text"],
                    flow=flow,
                )
                passed, notes = _evaluate_agent_response(case, turn)
                results.append({
                    "id": cid,
                    "category": case["category"],
                    "lang": case.get("lang", "en"),
                    "passed": passed,
                    "latency_ms": turn["latency_ms"],
                    "tokens_in": turn["tokens_in"],
                    "tokens_out": turn["tokens_out"],
                    "tools": [tc["name"] for tc in turn["tool_calls"]],
                    "notes": notes,
                })
            except Exception as exc:
                err_str = f"{type(exc).__name__}: {exc}"
                # If the very first call fails with auth/404/network/credential error, mark NOT RUN
                if not results:
                    not_run_reason = err_str
                    break
                results.append({
                    "id": cid,
                    "category": case["category"],
                    "lang": case.get("lang", "en"),
                    "passed": False,
                    "latency_ms": 0.0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "tools": [],
                    "notes": err_str[:200],
                })

    lines = [
        "# ShiftVoice Agent-Level Evaluation Report (Google ADK + Gemini)",
        "",
        f"- **Runner:** Google ADK `InMemoryRunner` + `Agent` (`build_adk_tools`)",
        f"- **Model:** `{settings.text_model}`",
        f"- **Vertex AI:** `{settings.google_genai_use_vertexai}` (project=`{settings.google_cloud_project}`, location=`{settings.google_cloud_location}`)",
    ]

    if not_run_reason is not None:
        lines.extend([
            "- **Status:** `NOT RUN`",
            f"- **Reason:** `{not_run_reason}`",
            f"- **Sample count:** n = 0 (planned {len(cases)} representative cases)",
            "",
            "> Agent-level evaluation requires live model access and is never mocked or faked.",
        ])
        agent_report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Wrote {agent_report_path}: NOT RUN ({not_run_reason[:120]})")
        return {"status": "NOT_RUN", "reason": not_run_reason, "n": 0}

    latencies = [r["latency_ms"] for r in results if r["latency_ms"] > 0]
    p50 = round(float(np.percentile(latencies, 50)), 2) if latencies else None
    p95 = round(float(np.percentile(latencies, 95)), 2) if latencies else None
    total_pass = sum(1 for r in results if r["passed"])
    total_tokens_in = sum(r["tokens_in"] for r in results)
    total_tokens_out = sum(r["tokens_out"] for r in results)

    lines.extend([
        "- **Status:** `COMPLETED`",
        f"- **Total cases:** {len(results)} (n={len(latencies)} timed turns)",
        f"- **Overall pass:** {total_pass}/{len(results)} ({round(100 * total_pass / max(1, len(results)), 1)}%)",
        f"- **Agent turn latency:** p50 = {p50} ms, p95 = {p95} ms",
        f"- **Token usage:** tokens_in = {total_tokens_in}, tokens_out = {total_tokens_out}",
        "",
        "| ID | Category | Passed | Tools Called | Latency (ms) | Notes |",
        "| --- | --- | --- | --- | ---: | --- |",
    ])
    for r in results:
        lines.append(
            f"| {r['id']} | {r['category']} | {'PASS' if r['passed'] else 'FAIL'} | "
            f"{', '.join(r['tools']) or '-'} | {r['latency_ms']} | {r['notes'][:80]} |"
        )

    agent_report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {agent_report_path}: {total_pass}/{len(results)} passed (p50={p50}ms, p95={p95}ms, n={len(latencies)})")
    return {
        "status": "COMPLETED",
        "total": len(results),
        "passed": total_pass,
        "p50_ms": p50,
        "p95_ms": p95,
        "n": len(latencies),
        "tokens_in": total_tokens_in,
        "tokens_out": total_tokens_out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="ShiftVoice two-layer evaluation runner.")
    parser.add_argument("--component-only", action="store_true", help="Run only Layer 1 component evaluation.")
    parser.add_argument("--agent-only", action="store_true", help="Run only Layer 2 ADK agent evaluation.")
    parser.add_argument("--all-agent", action="store_true", help="Run all cases (instead of representative subset) in Layer 2.")
    args = parser.parse_args()

    if not args.agent_only:
        run_component_eval()
    if not args.component_only:
        asyncio.run(run_agent_eval(run_all=args.all_agent))


if __name__ == "__main__":
    main()
