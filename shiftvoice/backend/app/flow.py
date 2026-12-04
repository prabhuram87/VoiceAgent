"""Server-side phase state machine and prompt card loader."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Optional

from backend.app.config import ROOT_DIR

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


class Phase(str, Enum):
    IDLE = "IDLE"
    CAPTURE = "CAPTURE"
    BRIEF = "BRIEF"
    QUERY = "QUERY"
    CONFIRM = "CONFIRM"


ALLOWED_TRANSITIONS: dict[Phase, set[Phase]] = {
    Phase.IDLE: {Phase.CAPTURE, Phase.BRIEF, Phase.QUERY, Phase.CONFIRM},
    Phase.CAPTURE: {Phase.BRIEF, Phase.QUERY, Phase.CONFIRM, Phase.IDLE},
    Phase.BRIEF: {Phase.QUERY, Phase.CAPTURE, Phase.CONFIRM, Phase.IDLE},
    Phase.QUERY: {Phase.CONFIRM, Phase.CAPTURE, Phase.BRIEF, Phase.IDLE},
    Phase.CONFIRM: {Phase.QUERY, Phase.CAPTURE, Phase.BRIEF, Phase.IDLE},
}


class FlowStateMachine:
    """Server-side phase state machine for ShiftVoice."""

    def __init__(self, initial_phase: Phase = Phase.IDLE, listener_lang: str = "hi-en") -> None:
        self.phase: Phase = initial_phase
        self.listener_lang: str = listener_lang

    def transition(self, target: str | Phase, force: bool = False) -> Phase:
        next_phase = target if isinstance(target, Phase) else Phase(target.upper())
        if next_phase == self.phase:
            return self.phase
        if not force and next_phase not in ALLOWED_TRANSITIONS[self.phase]:
            raise ValueError(f"Invalid phase transition: {self.phase.value} -> {next_phase.value}")
        self.phase = next_phase
        return self.phase

    def build_system_instruction(self) -> str:
        """Compose base prompt + active phase card + listener language preference."""
        base_file = PROMPTS_DIR / "base.md"
        base_text = base_file.read_text(encoding="utf-8").strip() if base_file.exists() else ""

        phase_name = self.phase.value.lower()
        card_file = PROMPTS_DIR / f"{phase_name}.md"
        card_text = card_file.read_text(encoding="utf-8").strip() if card_file.exists() else ""

        lang_hint = f"\nListener preferred language profile: {self.listener_lang}."
        parts = [p for p in (base_text, card_text, lang_hint) if p]
        return "\n\n".join(parts)
