"""Integration tests for FastAPI endpoints, noise filter, and knowledge write-back."""

from fastapi.testclient import TestClient
import numpy as np

from backend.app.audio.noise import NoiseSuppressor
from backend.app.main import app
from backend.app.store.seed import seed_database
from backend.app.tools.save_knowledge_entry import save_knowledge_entry
from backend.app.tools.search_knowledge import search_knowledge


def test_endpoints_and_phase_override():
    seed_database()
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/api/metrics").status_code == 200
    r = client.post("/api/phase", json={"phase": "BRIEF"})
    assert r.status_code == 200
    assert r.json()["phase"] == "BRIEF"


def test_knowledge_write_back_and_requery(tmp_path, monkeypatch):
    from backend.app.rag.search import LocalKnowledgeSearch
    import backend.app.tools.search_knowledge as sk_mod

    seed_database()
    isolated_search = LocalKnowledgeSearch(embeddings_path=tmp_path / "test_emb.npz")
    monkeypatch.setattr(sk_mod, "_search_backend", isolated_search)

    res = save_knowledge_entry(
        equipment_id="CHK-L3-007",
        symptom="Checkweigher oscillating +/-15g on 500g pack",
        cause="Loose conveyor belt tensioner bracket",
        fix="Torqued bracket bolts and re-zeroed load cell LC-5KG-01",
        source_handover_id="HND-TEST-01",
    )
    assert res["indexed"] is True
    found = search_knowledge("Checkweigher oscillating bracket bolts LC-5KG-01")
    assert found["found"] is True
    assert any(p["section"] == res["entry_id"] for p in found["passages"])


def test_noise_suppressor_latency_and_shape():
    pcm = (np.sin(np.linspace(0, 20, 1600)) * 10000).astype(np.int16).tobytes()
    sup = NoiseSuppressor(mode="rnnoise")
    out, lat_ms = sup.process(pcm)
    assert len(out) == len(pcm)
    assert lat_ms >= 0.0
