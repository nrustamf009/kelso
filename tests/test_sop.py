from pathlib import Path

import pytest

import answer as ans
from ingest import load_dir
from retrieval import Index, normalize

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def index():
    _, clauses = load_dir(ROOT / "data" / "synthetic" / "sop")
    return Index(clauses)


def test_loads_all_documents():
    docs, clauses = load_dir(ROOT / "data" / "synthetic" / "sop")
    assert set(docs) == {"AR-01", "RS-01", "TA-03", "WX-02"}
    assert len(clauses) == 50
    assert all(c.text for c in clauses)


def test_normalize_stems_and_expands():
    assert normalize("Parked vehicles") == normalize("park vehicle")
    assert "personal" in normalize("What PPE?")


def test_not_covered_returns_nothing(index):
    assert index.search("What is the wifi password in the crew room?") == []


def test_extractive_answer_quotes_clause(index):
    hits = index.search("How far behind a wide-body jet engine must I stay at idle?")
    a = ans.extractive("How far behind a wide-body jet engine must I stay at idle?", hits)
    assert a.citations == ["[RS-01 §4.2, v2.1]"]
    assert "60 metres" in a.text
    assert not ans.verify(a.text, hits)


def test_verifier_rejects_invented_number(index):
    hits = index.search("speed limit near a parked aircraft")
    bad = "The limit is 10 km/h near aircraft. [RS-01 §3.1, v2.1]"
    assert any("numbers" in p for p in ans.verify(bad, hits))


def test_verifier_rejects_unretrieved_citation(index):
    hits = index.search("speed limit near a parked aircraft")
    assert any("not retrieved" in p for p in ans.verify("Go slow. [WX-02 §4, v3.0]", hits))


def test_verifier_rejects_missing_citation(index):
    hits = index.search("speed limit near a parked aircraft")
    assert "no citation" in ans.verify("Drive at 5 km/h.", hits)


def test_model_answer_falls_back_when_it_invents(index):
    q = "speed limit near a parked aircraft"
    hits = index.search(q)
    a = ans.with_model(q, hits, lambda s, u, src: "Keep it under 12 km/h. [RS-01 §3.1, v2.1]")
    assert a.mode == "model_rejected" and a.problems and "5 km/h" in a.text


def test_model_answer_kept_when_verified(index):
    q = "speed limit near a parked aircraft"
    hits = index.search(q)
    a = ans.with_model(q, hits, lambda s, u, src: "Within 15 metres of a parked aircraft drive at 5 km/h. [RS-01 §3.1, v2.1]")
    assert a.mode == "model" and a.citations == ["[RS-01 §3.1, v2.1]"]


class FakeEmbedder:
    """Stands in for a multilingual model: maps a few Spanish and English words to shared concepts."""
    name = "fake-multilingual"
    concepts = {"motor": 0, "engine": 0, "exhaust": 0, "velocidad": 1, "speed": 1, "wifi": 2}

    def encode(self, texts, query):
        out = []
        for t in texts:
            v = [0.0, 0.0, 0.0, 0.01]
            for w, i in self.concepts.items():
                if w in t.lower():
                    v[i] += 1.0
            n = sum(x * x for x in v) ** 0.5
            out.append([x / n for x in v])
        return out


def test_hybrid_finds_other_language_and_still_refuses():
    _, clauses = load_dir(ROOT / "data" / "synthetic" / "sop")
    ix = Index(clauses, embedder=FakeEmbedder(), embed_min=0.9)
    assert ix.mode.startswith("hybrid")
    es = ix.search("¿Qué distancia detrás del motor?")
    assert es and es[0].clause.doc_id == "RS-01" and es[0].coverage < ix.cover_min  # found by meaning, not words
    assert ix.search("contraseña del wifi") == []  # no clause is about wifi
