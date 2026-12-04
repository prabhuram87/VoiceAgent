"""Unit tests for domain-aware ASR transcript normalization and live_session wiring."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.app.asr_normalizer import (
    NormalizationResult,
    normalize_transcript,
)
from backend.app.live_session import LiveSessionManager


class TestEquipmentIdNormalization:
    @pytest.mark.parametrize(
        "spoken",
        [
            "V M C zero four has high vibration",
            "check vmc four please",
            "VMC 04 spindle noise",
        ],
    )
    def test_vmc_04_variations(self, spoken: str) -> None:
        res = normalize_transcript(spoken)
        assert isinstance(res, NormalizationResult)
        assert res.raw_text == spoken
        assert "VMC-04" in res.normalized_text
        assert "VMC-04" in res.detected_ids

    @pytest.mark.parametrize(
        "spoken",
        [
            "M T R L three zero one four is overheating",
            "motor L3 14 tripped",
            "mtr l3 014 bearing noise",
        ],
    )
    def test_mtr_l3_014_variations(self, spoken: str) -> None:
        res = normalize_transcript(spoken)
        assert res.raw_text == spoken
        assert "MTR-L3-014" in res.normalized_text
        assert "MTR-L3-014" in res.detected_ids

    def test_other_line3_equipment_ids(self) -> None:
        r_slr = normalize_transcript("S L R L3 004 jaw temperature high")
        assert "SLR-L3-004" in r_slr.normalized_text
        assert "SLR-L3-004" in r_slr.detected_ids

        r_lbl = normalize_transcript("L B L L3 002 sensor fault")
        assert "LBL-L3-002" in r_lbl.normalized_text
        assert "LBL-L3-002" in r_lbl.detected_ids


class TestAlarmCodeNormalization:
    @pytest.mark.parametrize(
        "spoken,expected",
        [
            ("alarm four zero one two on VMC 04", "Alarm 4012"),
            ("alarm forty twelve popped up", "Alarm 4012"),
            ("showing E zero four error", "E04"),
        ],
    )
    def test_alarm_variations(self, spoken: str, expected: str) -> None:
        res = normalize_transcript(spoken)
        assert res.raw_text == spoken
        assert expected in res.normalized_text
        assert expected in res.detected_alarms


class TestSparePartSkuNormalization:
    @pytest.mark.parametrize(
        "spoken,expected",
        [
            ("need S K F six two zero five two R S bearing", "SKF-6205-2RS"),
            ("issue SKF 6205 2RS from store", "SKF-6205-2RS"),
            ("replace B R G 6205 2RS", "BRG-6205-2RS"),
            ("check stock for S E N L B L opt", "SEN-LBL-OPT"),
        ],
    )
    def test_sku_variations(self, spoken: str, expected: str) -> None:
        res = normalize_transcript(spoken)
        assert res.raw_text == spoken
        assert expected in res.normalized_text
        assert expected in res.detected_skus


class TestVernacularAndPhoneticNormalization:
    def test_tamil_and_hindi_phonetic_transcripts(self) -> None:
        r_hi = normalize_transcript("dabba sealer bahut garam hai aur coolent leak ho raha hai")
        assert "dabba sealer" in r_hi.normalized_text
        assert "garam" in r_hi.normalized_text
        assert "coolant" in r_hi.normalized_text

        r_ta = normalize_transcript("kathu pump soodhu aaguthu vibrashun panni ottuthu")
        assert "kaathu pump" in r_ta.normalized_text
        assert "soodu" in r_ta.normalized_text
        assert "vibration" in r_ta.normalized_text
        assert "panni" in r_ta.normalized_text
        assert "ottuthu" in r_ta.normalized_text

    def test_custom_vocabulary_dict(self) -> None:
        res = normalize_transcript(
            "check beering on spindle",
            vocabulary={"beering": "bearing"},
        )
        assert "bearing" in res.normalized_text


class TestSafetyNegationAmbiguityAndConflicts:
    @pytest.mark.parametrize(
        "spoken,neg_word",
        [
            ("coolant low nahi hai", "nahi"),
            ("vibration illa", "illa"),
            ("do not bypass LOTO interlock", "not"),
        ],
    )
    def test_negation_preserved(self, spoken: str, neg_word: str) -> None:
        res = normalize_transcript(spoken)
        assert res.negation_preserved is True
        assert neg_word in res.normalized_text.lower()

    def test_safety_critical_terms_never_altered(self) -> None:
        spoken = "do not bypass or override LOTO on MTR-L3-014"
        res = normalize_transcript(spoken)
        assert res.raw_text == spoken
        assert "bypass" in res.normalized_text
        assert "override" in res.normalized_text
        assert "LOTO" in res.normalized_text

    def test_units_preserved(self) -> None:
        spoken = "vibration 7.4 mm/s pressure 4.2 bar torque 18 Nm temp 82 C"
        res = normalize_transcript(spoken)
        for unit in ("mm/s", "bar", "Nm", "C"):
            assert unit in res.normalized_text

    @pytest.mark.parametrize(
        "spoken,expected_candidates",
        [
            ("conveyor motor making noise", {"MTR-L3-014", "MTR-L3-015"}),
            ("sealer not heating", {"SLR-L3-004", "SLR-L3-005"}),
            ("labeller jamming", {"LBL-L3-002", "LBL-L3-003"}),
        ],
    )
    def test_ambiguous_equipment_not_collapsed(
        self, spoken: str, expected_candidates: set[str]
    ) -> None:
        res = normalize_transcript(spoken)
        assert res.detected_ids == []
        assert expected_candidates.issubset(set(res.ambiguous_candidates))
        for cid in expected_candidates:
            assert cid not in res.normalized_text

    def test_conflicting_equipment_ids(self) -> None:
        res = normalize_transcript("MTR-L3-014 nahi MTR-L3-015")
        assert res.has_conflict is True
        assert res.negation_preserved is True
        assert set(res.detected_ids) == {"MTR-L3-014", "MTR-L3-015"}

    def test_conflicting_measurements(self) -> None:
        res = normalize_transcript("temperature 80 C nahi 95 C on SLR-L3-004")
        assert res.has_conflict is True
        assert res.negation_preserved is True


class TestLiveSessionWiring:
    def test_input_transcription_sends_raw_and_normalized(self) -> None:
        ws = MagicMock()
        sent_payloads: list[str] = []

        async def _send_text(payload: str) -> None:
            sent_payloads.append(payload)

        ws.send_text = AsyncMock(side_effect=_send_text)
        metrics = MagicMock()
        metrics.record_transcript = MagicMock()

        mgr = LiveSessionManager(websocket=ws, metrics_collector=metrics)
        mgr._running = True

        fake_response = SimpleNamespace(
            voice_activity_detection_signal=None,
            usage_metadata=None,
            tool_call=None,
            server_content=SimpleNamespace(
                interrupted=False,
                input_transcription=SimpleNamespace(
                    text="V M C zero four alarm four zero one two",
                    finished=True,
                ),
                output_transcription=None,
                model_turn=None,
                turn_complete=True,
            ),
        )

        class _FakeSession:
            async def receive(self):
                yield fake_response

        asyncio.run(mgr._live_to_client_loop(_FakeSession()))

        import json

        transcript_msgs = [
            json.loads(p) for p in sent_payloads if json.loads(p).get("type") == "transcript"
        ]
        assert len(transcript_msgs) == 1
        msg = transcript_msgs[0]
        assert msg["text"] == "V M C zero four alarm four zero one two"
        assert msg["raw_text"] == "V M C zero four alarm four zero one two"
        assert "VMC-04" in msg["normalized_text"]
        assert "Alarm 4012" in msg["normalized_text"]
        assert isinstance(msg["corrections"], list)
        assert isinstance(msg["ambiguous_candidates"], list)
        metrics.record_transcript.assert_called_once()
