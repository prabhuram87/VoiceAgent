"""Unit tests for glossary.py resolution and ambiguity detection."""

from backend.app.rag.glossary import GlossaryResolver


def test_exact_hindi_and_tamil_slang():
    g = GlossaryResolver()
    r_hi = g.resolve("dabba sealer")
    assert r_hi["equipment_id"] == "SLR-L3-004"
    assert r_hi["needs_confirmation"] is False

    r_ta = g.resolve("mudal motor")
    assert r_ta["equipment_id"] == "MTR-L3-014"
    assert r_ta["needs_confirmation"] is False


def test_ambiguous_term_triggers_clarification():
    g = GlossaryResolver()
    res = g.resolve("conveyor motor")
    assert res["equipment_id"] is None
    assert res["needs_confirmation"] is True
    ids = {c["id"] for c in res["candidates"]}
    assert ids == {"MTR-L3-014", "MTR-L3-015"}


def test_area_disambiguation():
    g = GlossaryResolver()
    res = g.resolve("conveyor motor", area="Outfeed")
    assert res["equipment_id"] == "MTR-L3-015"
    assert res["needs_confirmation"] is False


def test_fuzzy_transliteration_match():
    g = GlossaryResolver()
    res = g.resolve("shuru vala motor")
    assert len(res["candidates"]) >= 1
    assert res["candidates"][0]["id"] == "MTR-L3-014"


def test_equipment_ambiguity_and_precision_cases():
    g = GlossaryResolver()

    # Ambiguous / generic descriptions must require confirmation
    for ambiguous_phrase in (
        "motor overheating",
        "conveyor motor",
        "sealer",
        "packaging machine",
        "machine 04",
    ):
        res = g.resolve(ambiguous_phrase)
        assert res["needs_confirmation"] is True, f"Expected needs_confirmation for '{ambiguous_phrase}'"
        assert res["equipment_id"] is None, f"Expected equipment_id=None for '{ambiguous_phrase}'"

    # Unique / unambiguous aliases & explicit IDs must resolve with high confidence
    assert g.resolve("infeed motor")["equipment_id"] == "MTR-L3-014"
    assert g.resolve("infeed motor")["needs_confirmation"] is False
    assert g.resolve("outfeed motor")["equipment_id"] == "MTR-L3-015"
    assert g.resolve("outfeed motor")["needs_confirmation"] is False
    assert g.resolve("first motor")["equipment_id"] == "MTR-L3-014"
    assert g.resolve("first motor")["needs_confirmation"] is False
    assert g.resolve("last motor")["equipment_id"] == "MTR-L3-015"
    assert g.resolve("last motor")["needs_confirmation"] is False
    assert g.resolve("MTR-L3-014")["equipment_id"] == "MTR-L3-014"
    assert g.resolve("MTR-L3-014")["needs_confirmation"] is False

    # Incorrect machine ID must not resolve
    bad = g.resolve("MTR-L3-999")
    assert bad["equipment_id"] is None
    assert bad["needs_confirmation"] is True

    # Conflicting machine IDs must require confirmation and return both candidates
    conflict = g.resolve("MTR-L3-014 and MTR-L3-015")
    assert conflict["equipment_id"] is None
    assert conflict["needs_confirmation"] is True
    assert {c["id"] for c in conflict["candidates"]} == {"MTR-L3-014", "MTR-L3-015"}
