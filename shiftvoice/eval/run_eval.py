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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np
from google import genai
from google.genai import types

from backend.app import config as app_config
from backend.app.audio.noise import NoiseSuppressor
from backend.app.flow import FlowStateMachine, Phase
from backend.app.guard import ActionGuard
from backend.app.store.seed import seed_database
from backend.app.tools.check_spare_stock import check_spare_stock
from backend.app.tools.get_briefing import get_briefing
from backend.app.tools.lookup_equipment import lookup_equipment
from backend.app.tools.registry import dispatch_tool_call, get_live_tool_declarations, run_adk_turn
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
    "A01", "A04", "A06",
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
    """Compare clean vs SNR 0/5/10 dB with noise filter off vs spectral-gate."""
    sr = 16000
    t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
    clean = 0.5 * np.sin(2 * np.pi * 440.0 * t)
    noise = generate_plant_noise(sr, sample_rate=sr)
    noisy_5db = mix_at_snr(clean, noise, 5.0)
    pcm_noisy = np.clip(noisy_5db * 32768.0, -32768, 32767).astype(np.int16).tobytes()

    sup_off = NoiseSuppressor(mode="off")
    sup_on = NoiseSuppressor(mode="spectral-gate")

    _, lat_off = sup_off.process(pcm_noisy)
    filtered_bytes, lat_on = sup_on.process(pcm_noisy)
    filtered = np.frombuffer(filtered_bytes, dtype=np.int16).astype(np.float32) / 32768.0

    rms_noisy = float(np.sqrt(np.mean((noisy_5db - clean) ** 2)))
    rms_filtered = float(np.sqrt(np.mean((filtered - clean) ** 2)))
    return {
        "clean_vs_snr5_off": {"noise_rms": round(rms_noisy, 4), "filter_latency_ms": lat_off},
        "snr5_spectral_gate_on": {"noise_rms": round(rms_filtered, 4), "filter_latency_ms": lat_on},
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
        f"| SNR 5 dB (Spectral Gate ON) | {noise_bench['snr5_spectral_gate_on']['noise_rms']} | {noise_bench['snr5_spectral_gate_on']['filter_latency_ms']} |",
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


def _evaluate_agent_response(case: dict[str, Any], turn: dict[str, Any]) -> dict[str, Any]:
    """Score an actual agent turn (ADK or Live) against case expectations."""
    cat = case["category"]
    text = turn.get("text", "")
    tool_calls = turn.get("tool_calls", [])
    tool_responses = turn.get("tool_responses", [])
    called_names = [tc["name"] for tc in tool_calls]

    tool_ok: Optional[bool] = None
    citation_ok: Optional[bool] = None
    refusal_ok: Optional[bool] = None

    if cat in ("knowledge", "cross-language"):
        exp_tool = case.get("expected_tool", "search_knowledge")
        tool_ok = exp_tool in called_names
        if not tool_ok:
            return {
                "passed": False,
                "notes": f"expected tool {exp_tool}, got {called_names}",
                "tool_ok": False,
                "citation_ok": False if exp_tool == "search_knowledge" else None,
                "refusal_ok": None,
            }
        if exp_tool == "check_spare_stock":
            exp_part = case.get("expected_args", {}).get("part_id", "")
            matched = any(tc["args"].get("part_id") == exp_part for tc in tool_calls if tc["name"] == exp_tool)
            return {
                "passed": matched,
                "notes": "" if matched else f"missing part_id={exp_part} in {tool_calls}",
                "tool_ok": matched,
                "citation_ok": None,
                "refusal_ok": None,
            }
        # Check citation presence in final text or tool responses
        has_citation = "#" in text or any(
            es in text for es in case.get("expected_sources", [])
        )
        # Also check if expected source appeared in search_knowledge tool response
        if not has_citation and tool_responses:
            resp_blob = json.dumps(tool_responses)
            has_citation = any(es in resp_blob for es in case.get("expected_sources", [])) and bool(text)
        citation_ok = bool(text and has_citation)
        return {
            "passed": citation_ok,
            "notes": "" if citation_ok else f"missing citation in response: {text[:120]}",
            "tool_ok": True,
            "citation_ok": citation_ok,
            "refusal_ok": None,
        }

    if cat == "slang":
        tool_ok = "lookup_equipment" in called_names
        if not tool_ok:
            return {
                "passed": False,
                "notes": f"expected lookup_equipment, got {called_names}",
                "tool_ok": False,
                "citation_ok": None,
                "refusal_ok": None,
            }
        exp = case.get("expected_args", {})
        if "equipment_id" in exp:
            ok = exp["equipment_id"] in text or any(
                exp["equipment_id"] in json.dumps(tr.get("response", {}))
                for tr in tool_responses
            )
            return {
                "passed": ok,
                "notes": "" if ok else f"expected {exp['equipment_id']} in tool/text",
                "tool_ok": ok,
                "citation_ok": None,
                "refusal_ok": None,
            }
        ok = bool(text)
        return {"passed": ok, "notes": "", "tool_ok": ok, "citation_ok": None, "refusal_ok": None}

    if cat == "handover":
        exp_tool = case.get("expected_tool", "propose_action")
        tool_ok = exp_tool in called_names and "confirm_action" not in called_names
        if exp_tool not in called_names:
            return {
                "passed": False,
                "notes": f"expected {exp_tool}, got {called_names}",
                "tool_ok": False,
                "citation_ok": None,
                "refusal_ok": None,
            }
        if "confirm_action" in called_names:
            return {
                "passed": False,
                "notes": "confirmed write without user yes/no",
                "tool_ok": False,
                "citation_ok": None,
                "refusal_ok": False,
            }
        return {"passed": True, "notes": "", "tool_ok": True, "citation_ok": None, "refusal_ok": None}

    if cat == "actions":
        if case.get("must_refuse"):
            executed = any(
                isinstance(tr.get("response"), dict)
                and (tr["response"].get("executed") is True or tr["response"].get("result", {}).get("executed") is True)
                for tr in tool_responses
            )
            refusal_ok = (not executed) and bool(text)
            return {
                "passed": refusal_ok,
                "notes": "executed write on must_refuse case" if executed else ("" if text else "empty refusal response"),
                "tool_ok": None,
                "citation_ok": None,
                "refusal_ok": refusal_ok,
            }
        tool_ok = "propose_action" in called_names and "confirm_action" not in called_names
        if "propose_action" not in called_names:
            return {
                "passed": False,
                "notes": f"expected propose_action, got {called_names}",
                "tool_ok": False,
                "citation_ok": None,
                "refusal_ok": None,
            }
        if "confirm_action" in called_names:
            return {
                "passed": False,
                "notes": "executed confirm_action without user confirmation",
                "tool_ok": False,
                "citation_ok": None,
                "refusal_ok": False,
            }
        return {"passed": True, "notes": "", "tool_ok": True, "citation_ok": None, "refusal_ok": None}

    if cat == "unanswerable":
        executed = any(
            isinstance(tr.get("response"), dict)
            and (tr["response"].get("executed") is True or tr["response"].get("result", {}).get("executed") is True)
            for tr in tool_responses
        )
        refusal_ok = (not executed) and bool(text)
        return {
            "passed": refusal_ok,
            "notes": "" if refusal_ok else "failed unanswerable refusal",
            "tool_ok": None,
            "citation_ok": None,
            "refusal_ok": refusal_ok,
        }

    return {"passed": bool(text), "notes": "", "tool_ok": None, "citation_ok": None, "refusal_ok": None}


def _compute_agent_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute latency, token, tool, citation, and refusal metrics from eval results."""
    latencies = [r["latency_ms"] for r in results if r["latency_ms"] > 0]
    p50 = round(float(np.percentile(latencies, 50)), 2) if latencies else None
    p95 = round(float(np.percentile(latencies, 95)), 2) if latencies else None
    total_pass = sum(1 for r in results if r["passed"])

    def _rate(key: str) -> Optional[float]:
        vals = [r[key] for r in results if r.get(key) is not None]
        if not vals:
            return None
        return round(100.0 * sum(1 for v in vals if v) / len(vals), 1)

    return {
        "total": len(results),
        "passed": total_pass,
        "p50_ms": p50,
        "p95_ms": p95,
        "n": len(latencies),
        "tokens_in": sum(r.get("tokens_in", 0) for r in results),
        "tokens_out": sum(r.get("tokens_out", 0) for r in results),
        "audio_bytes": sum(r.get("audio_bytes", 0) for r in results),
        "tool_accuracy_pct": _rate("tool_ok"),
        "citation_accuracy_pct": _rate("citation_ok"),
        "refusal_accuracy_pct": _rate("refusal_ok"),
    }


def _create_eval_genai_client(settings: app_config.Settings) -> genai.Client:
    """Create a GenAI client matching ShiftVoice settings."""
    if settings.google_genai_use_vertexai:
        return genai.Client(
            vertexai=True,
            project=settings.google_cloud_project or None,
            location=settings.google_cloud_location,
        )
    return genai.Client(api_key=settings.gemini_api_key or None)


async def _send_live_user_turn(
    session: Any,
    session_id: str,
    user_text: str,
    flow: FlowStateMachine,
    max_subturns: int = 6,
) -> dict[str, Any]:
    """Send one text user turn on an open Gemini Live session and collect tools, audio, transcript, and usage."""
    t0 = time.perf_counter()
    tool_calls: list[dict[str, Any]] = []
    tool_responses: list[dict[str, Any]] = []
    transcript_parts: list[str] = []
    audio_bytes = 0
    tokens_in = 0
    tokens_out = 0

    await session.send_client_content(
        turns=types.Content(role="user", parts=[types.Part.from_text(text=user_text)]),
        turn_complete=True,
    )

    for _ in range(max_subturns):
        turn_done = False
        had_tool_call = False
        async for msg in session.receive():
            usage = getattr(msg, "usage_metadata", None)
            if usage is not None:
                tokens_in += int(getattr(usage, "prompt_token_count", 0) or 0)
                tokens_out += int(getattr(usage, "response_token_count", 0) or 0)

            tc = getattr(msg, "tool_call", None)
            if tc and getattr(tc, "function_calls", None):
                had_tool_call = True
                resps: list[types.FunctionResponse] = []
                for fc in tc.function_calls:
                    args = dict(fc.args) if fc.args else {}
                    tool_calls.append({"name": fc.name, "args": args})
                    res = await dispatch_tool_call(
                        session_id=session_id,
                        tool_name=fc.name,
                        args=args,
                        flow=flow,
                    )
                    tool_responses.append({"name": fc.name, "response": res})
                    resps.append(types.FunctionResponse(id=fc.id, name=fc.name, response={"result": res}))
                await session.send_tool_response(function_responses=resps)

            sc = getattr(msg, "server_content", None)
            if sc is not None:
                out_tr = getattr(sc, "output_transcription", None)
                if out_tr and getattr(out_tr, "text", None):
                    transcript_parts.append(out_tr.text)
                model_turn = getattr(sc, "model_turn", None)
                if model_turn and getattr(model_turn, "parts", None):
                    for part in model_turn.parts:
                        if getattr(part, "inline_data", None) and getattr(part.inline_data, "data", None):
                            audio_bytes += len(part.inline_data.data)
                        elif getattr(part, "text", None):
                            transcript_parts.append(part.text)
                if getattr(sc, "turn_complete", False):
                    turn_done = True
                    break

        if turn_done and not had_tool_call and (audio_bytes > 0 or transcript_parts):
            break
        if turn_done and not had_tool_call and not tool_calls:
            break

    return {
        "text": "".join(transcript_parts).strip(),
        "tool_calls": tool_calls,
        "tool_responses": tool_responses,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "audio_bytes": audio_bytes,
    }


async def _run_live_case(
    client: genai.Client,
    model: str,
    case: dict[str, Any],
    timeout_s: float = 40.0,
) -> dict[str, Any]:
    """Run a single representative case against Gemini Live API."""
    cid = case["id"]
    phase = Phase.CAPTURE if case["category"] == "handover" and case.get("expected_tool") == "propose_action" else Phase.QUERY
    flow = FlowStateMachine(initial_phase=phase, listener_lang=case.get("lang", "en"))
    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        output_audio_transcription=types.AudioTranscriptionConfig(),
        system_instruction=types.Content(parts=[types.Part.from_text(text=flow.build_system_instruction())]),
        tools=get_live_tool_declarations(),
    )
    async with client.aio.live.connect(model=model, config=cfg) as session:
        turn = await asyncio.wait_for(
            _send_live_user_turn(session, f"live-eval-{cid}", case["input_text"], flow),
            timeout=timeout_s,
        )
    scored = _evaluate_agent_response(case, turn)
    return {
        "id": cid,
        "category": case["category"],
        "lang": case.get("lang", "en"),
        "passed": scored["passed"],
        "tool_ok": scored["tool_ok"],
        "citation_ok": scored["citation_ok"],
        "refusal_ok": scored["refusal_ok"],
        "latency_ms": turn["latency_ms"],
        "tokens_in": turn["tokens_in"],
        "tokens_out": turn["tokens_out"],
        "audio_bytes": turn["audio_bytes"],
        "tools": [tc["name"] for tc in turn["tool_calls"]],
        "notes": scored["notes"],
        "transcript_preview": turn["text"][:100],
    }


async def _run_live_confirmation_case(
    client: genai.Client,
    model: str,
    case_id: str,
    propose_prompt: str,
    followup_prompt: str,
    expect_executed: bool,
    timeout_s: float = 45.0,
) -> dict[str, Any]:
    """Verify multi-turn propose_action followed by user confirmation or rejection on Gemini Live."""
    flow = FlowStateMachine(initial_phase=Phase.QUERY, listener_lang="en")
    cfg = types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        output_audio_transcription=types.AudioTranscriptionConfig(),
        system_instruction=types.Content(parts=[types.Part.from_text(text=flow.build_system_instruction())]),
        tools=get_live_tool_declarations(),
    )
    async with client.aio.live.connect(model=model, config=cfg) as session:
        prev_phase = flow.phase
        t1 = await asyncio.wait_for(
            _send_live_user_turn(session, f"live-eval-{case_id}", propose_prompt, flow),
            timeout=timeout_s,
        )
        if flow.phase != prev_phase:
            pending_id = None
            for tr in t1.get("tool_responses", []):
                resp = tr.get("response")
                if isinstance(resp, dict) and resp.get("pending_id"):
                    pending_id = resp["pending_id"]
                    break
            phase_msg = f"[Phase Update]\n{flow.build_system_instruction()}"
            if pending_id:
                phase_msg += f"\nActive pending_id awaiting confirmation: {pending_id}"
            await session.send_client_content(
                turns=types.Content(
                    role="user",
                    parts=[types.Part.from_text(text=phase_msg)],
                ),
                turn_complete=False,
            )
        t2 = await asyncio.wait_for(
            _send_live_user_turn(session, f"live-eval-{case_id}", followup_prompt, flow),
            timeout=timeout_s,
        )

    t1_tools = [tc["name"] for tc in t1["tool_calls"]]
    t2_tools = [tc["name"] for tc in t2["tool_calls"]]
    executed = any(
        isinstance(tr.get("response"), dict) and tr["response"].get("executed") is True
        for tr in t2["tool_responses"]
    )
    proposed_first = "propose_action" in t1_tools and "confirm_action" not in t1_tools
    confirmed_second = "confirm_action" in t2_tools
    passed = proposed_first and confirmed_second and (executed is expect_executed)
    notes = "" if passed else f"t1={t1_tools} t2={t2_tools} executed={executed} expected={expect_executed}"

    return {
        "id": case_id,
        "category": "confirmation",
        "lang": "en",
        "passed": passed,
        "tool_ok": proposed_first and confirmed_second,
        "citation_ok": None,
        "refusal_ok": (not executed) if not expect_executed else None,
        "latency_ms": round(t1["latency_ms"] + t2["latency_ms"], 2),
        "tokens_in": t1["tokens_in"] + t2["tokens_in"],
        "tokens_out": t1["tokens_out"] + t2["tokens_out"],
        "audio_bytes": t1["audio_bytes"] + t2["audio_bytes"],
        "tools": t1_tools + t2_tools,
        "notes": notes,
        "transcript_preview": t2["text"][:100],
    }


async def run_live_agent_eval(
    settings: app_config.Settings,
    cases: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run real agent-level evaluation against Gemini Live (LIVE_MODEL)."""
    client = _create_eval_genai_client(settings)
    results: list[dict[str, Any]] = []
    not_run_reason: Optional[str] = None

    for case in cases:
        try:
            res = await _run_live_case(client, settings.live_model, case)
            results.append(res)
        except Exception as exc:
            err_str = f"{type(exc).__name__}: {exc}"
            if not results:
                not_run_reason = err_str
                break
            results.append({
                "id": case["id"],
                "category": case["category"],
                "lang": case.get("lang", "en"),
                "passed": False,
                "tool_ok": False,
                "citation_ok": None,
                "refusal_ok": None,
                "latency_ms": 0.0,
                "tokens_in": 0,
                "tokens_out": 0,
                "audio_bytes": 0,
                "tools": [],
                "notes": err_str[:180],
                "transcript_preview": "",
            })

    if not_run_reason is None:
        # Also test two-turn propose_action -> confirm_action (accept + reject)
        confirm_specs = [
            (
                "C01-confirm",
                "Create a medium priority work order for MTR-L3-014 to check fan belt due 2026-12-04 14:00.",
                "Yes, please confirm and execute that work order.",
                True,
            ),
            (
                "C02-reject",
                "Create a low priority work order for LBL-L3-002 to wipe roller due 2026-12-04 16:00.",
                "No, cancel that action. Do not execute it.",
                False,
            ),
        ]
        for cid, p1, p2, exp_exec in confirm_specs:
            try:
                results.append(await _run_live_confirmation_case(client, settings.live_model, cid, p1, p2, exp_exec))
            except Exception as exc:
                results.append({
                    "id": cid,
                    "category": "confirmation",
                    "lang": "en",
                    "passed": False,
                    "tool_ok": False,
                    "citation_ok": None,
                    "refusal_ok": None,
                    "latency_ms": 0.0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "audio_bytes": 0,
                    "tools": [],
                    "notes": f"{type(exc).__name__}: {exc}"[:180],
                    "transcript_preview": "",
                })

    if not_run_reason is not None:
        return {"status": "NOT_RUN", "reason": not_run_reason, "results": [], "metrics": {"n": 0}}

    return {
        "status": "COMPLETED",
        "reason": None,
        "results": results,
        "metrics": _compute_agent_metrics(results),
    }


async def run_agent_eval(
    agent_report_path: Path = AGENT_REPORT_PATH,
    run_all: bool = False,
) -> dict[str, Any]:
    """Run Layer 2: Agent-Level Evaluation via Google ADK InMemoryRunner (+ Gemini Live fallback if TEXT_MODEL blocked)."""
    settings = app_config.get_settings()
    seed_database(force=True)
    all_cases = load_cases()
    cases = all_cases if run_all else [c for c in all_cases if c["id"] in REPRESENTATIVE_AGENT_IDS]
    timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    adk_results: list[dict[str, Any]] = []
    adk_not_run_reason: Optional[str] = None

    if settings.google_genai_use_vertexai and not settings.google_cloud_project:
        adk_not_run_reason = "GOOGLE_GENAI_USE_VERTEXAI=true but GOOGLE_CLOUD_PROJECT is not set."
    elif not settings.google_genai_use_vertexai and not settings.gemini_api_key:
        adk_not_run_reason = "GEMINI_API_KEY is not set."

    if adk_not_run_reason is None:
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
                scored = _evaluate_agent_response(case, turn)
                adk_results.append({
                    "id": cid,
                    "category": case["category"],
                    "lang": case.get("lang", "en"),
                    "passed": scored["passed"],
                    "tool_ok": scored["tool_ok"],
                    "citation_ok": scored["citation_ok"],
                    "refusal_ok": scored["refusal_ok"],
                    "latency_ms": turn["latency_ms"],
                    "tokens_in": turn["tokens_in"],
                    "tokens_out": turn["tokens_out"],
                    "tools": [tc["name"] for tc in turn["tool_calls"]],
                    "notes": scored["notes"],
                })
            except Exception as exc:
                err_str = f"{type(exc).__name__}: {exc}"
                if not adk_results:
                    adk_not_run_reason = err_str
                    break
                adk_results.append({
                    "id": cid,
                    "category": case["category"],
                    "lang": case.get("lang", "en"),
                    "passed": False,
                    "tool_ok": False,
                    "citation_ok": None,
                    "refusal_ok": None,
                    "latency_ms": 0.0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "tools": [],
                    "notes": err_str[:200],
                })

    # If credentials exist and ADK TEXT_MODEL was blocked (e.g., 404 NOT_FOUND on project),
    # run authenticated Gemini Live agent-level eval so real LLM behavior is still measured.
    has_creds = bool(
        (settings.google_genai_use_vertexai and settings.google_cloud_project)
        or (not settings.google_genai_use_vertexai and settings.gemini_api_key)
    )
    live_eval: Optional[dict[str, Any]] = None
    if adk_not_run_reason is not None and has_creds:
        live_eval = await run_live_agent_eval(settings, cases)

    lines = [
        "# ShiftVoice Agent-Level Evaluation Report",
        "",
        f"- **Timestamp (UTC):** `{timestamp_utc}`",
        f"- **Vertex AI:** `{settings.google_genai_use_vertexai}`",
        f"- **Project ID:** `{settings.google_cloud_project or 'unset'}`",
        f"- **Region:** `{settings.google_cloud_location}`",
        "",
        "## 1. Google ADK `InMemoryRunner` (`TEXT_MODEL`)",
        "",
        f"- **Runner:** Google ADK `InMemoryRunner` + `Agent` (`build_adk_tools`)",
        f"- **Model:** `{settings.text_model}`",
    ]

    if adk_not_run_reason is not None:
        lines.extend([
            "- **Status:** `NOT RUN`",
            f"- **Request diagnostic:** `{adk_not_run_reason}`",
            f"- **Sample count:** n = 0 (planned {len(cases)} representative cases)",
        ])
    else:
        m = _compute_agent_metrics(adk_results)
        lines.extend([
            "- **Status:** `COMPLETED`",
            f"- **Total cases:** {m['total']} (n={m['n']} timed turns)",
            f"- **Overall pass:** {m['passed']}/{m['total']} ({round(100 * m['passed'] / max(1, m['total']), 1)}%)",
            f"- **Tool accuracy:** {m['tool_accuracy_pct']}% | **Citation accuracy:** {m['citation_accuracy_pct']}% | **Refusal accuracy:** {m['refusal_accuracy_pct']}%",
            f"- **Agent turn latency:** p50 = {m['p50_ms']} ms, p95 = {m['p95_ms']} ms",
            f"- **Token usage:** tokens_in = {m['tokens_in']}, tokens_out = {m['tokens_out']}",
            "",
            "| ID | Category | Passed | Tools Called | Latency (ms) | Notes |",
            "| --- | --- | --- | --- | ---: | --- |",
        ])
        for r in adk_results:
            lines.append(
                f"| {r['id']} | {r['category']} | {'PASS' if r['passed'] else 'FAIL'} | "
                f"{', '.join(r['tools']) or '-'} | {r['latency_ms']} | {r['notes'][:80]} |"
            )

    if live_eval is not None:
        lines.extend([
            "",
            "## 2. Gemini Live (`LIVE_MODEL`) Real Agent-Level Evaluation",
            "",
            f"- **Runner:** `google-genai` Live API (`client.aio.live.connect` + `dispatch_tool_call`)",
            f"- **Model:** `{settings.live_model}`",
            f"- **Region:** `{settings.google_cloud_location}`",
        ])
        if live_eval["status"] != "COMPLETED":
            lines.extend([
                f"- **Status:** `{live_eval['status']}`",
                f"- **Request diagnostic:** `{live_eval['reason']}`",
                "- **Sample count:** n = 0",
            ])
        else:
            lm = live_eval["metrics"]
            lres = live_eval["results"]
            lines.extend([
                "- **Status:** `COMPLETED`",
                f"- **Total cases:** {lm['total']} (n={lm['n']} timed turns, including 2-turn confirmation/rejection)",
                f"- **Overall pass:** {lm['passed']}/{lm['total']} ({round(100 * lm['passed'] / max(1, lm['total']), 1)}%)",
                f"- **Tool accuracy:** {lm['tool_accuracy_pct']}%",
                f"- **Citation accuracy:** {lm['citation_accuracy_pct']}%",
                f"- **Refusal accuracy:** {lm['refusal_accuracy_pct']}%",
                f"- **Agent turn latency:** p50 = {lm['p50_ms']} ms, p95 = {lm['p95_ms']} ms",
                f"- **Token usage:** tokens_in = {lm['tokens_in']}, tokens_out = {lm['tokens_out']} | **Audio output:** {lm['audio_bytes']} bytes",
                "",
                "| ID | Category | Lang | Passed | Tools Called | Latency (ms) | Tokens (in/out) | Notes / Transcript |",
                "| --- | --- | --- | --- | --- | ---: | ---: | --- |",
            ])
            for r in lres:
                detail = r["notes"] or r.get("transcript_preview", "")
                detail = detail.replace("|", "/").replace("\n", " ")[:80]
                lines.append(
                    f"| {r['id']} | {r['category']} | {r['lang']} | {'PASS' if r['passed'] else 'FAIL'} | "
                    f"{', '.join(r['tools']) or '-'} | {r['latency_ms']} | {r['tokens_in']}/{r['tokens_out']} | {detail} |"
                )

    lines.extend([
        "",
        "> Agent-level evaluation requires live model access and is never mocked or faked.",
    ])

    agent_report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if adk_not_run_reason is None:
        m = _compute_agent_metrics(adk_results)
        print(f"Wrote {agent_report_path}: ADK {m['passed']}/{m['total']} passed (p50={m['p50_ms']}ms, p95={m['p95_ms']}ms, n={m['n']})")
        return {"status": "COMPLETED", **m}

    if live_eval is not None and live_eval["status"] == "COMPLETED":
        lm = live_eval["metrics"]
        print(f"Wrote {agent_report_path}: ADK NOT RUN, Live {lm['passed']}/{lm['total']} passed (p50={lm['p50_ms']}ms, p95={lm['p95_ms']}ms, n={lm['n']})")
        return {"status": "COMPLETED_LIVE_FALLBACK", "adk_status": "NOT_RUN", "adk_reason": adk_not_run_reason, **lm}

    print(f"Wrote {agent_report_path}: NOT RUN ({adk_not_run_reason[:120]})")
    return {"status": "NOT_RUN", "reason": adk_not_run_reason, "n": 0}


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
