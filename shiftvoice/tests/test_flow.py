"""Unit tests for flow.py state machine and prompt cards."""

from backend.app.flow import FlowStateMachine, Phase


def test_flow_transitions():
    flow = FlowStateMachine()
    assert flow.phase == Phase.IDLE
    flow.transition(Phase.CAPTURE)
    assert flow.phase == Phase.CAPTURE
    flow.transition(Phase.CONFIRM)
    assert flow.phase == Phase.CONFIRM
    flow.transition(Phase.QUERY)
    assert flow.phase == Phase.QUERY


def test_prompt_cards_are_compact():
    flow = FlowStateMachine(initial_phase=Phase.CAPTURE, listener_lang="ta-en")
    prompt = flow.build_system_instruction()
    assert "ShiftVoice" in prompt
    assert "CAPTURE" in prompt
    assert "ta-en" in prompt
    # Base + phase card should stay compact (< 400 words)
    assert len(prompt.split()) < 400
