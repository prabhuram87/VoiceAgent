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
