"""Hybrid clause retrieval: BM25 (always) + multilingual embeddings (optional).

A clause is a candidate if its query coverage >= cover_min OR its embedding
cosine >= embed_min. Query coverage = IDF-weighted share of the question's
content words that appear in the clause; a word that appears in no procedure
(e.g. "wifi") pulls coverage down, which is what makes "not covered" work.
Candidates are ordered by reciprocal rank fusion of BM25, coverage and embeddings.
No candidate -> the caller must answer "no_basis".

Embeddings switch on when CLEARWAY_EMBED_MODEL is set and the model loads,
for example: intfloat/multilingual-e5-small (runs on CPU). Without it,
only words in the question's language can match.
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from dataclasses import dataclass

from haystack import Document
from haystack.components.retrievers.in_memory import InMemoryBM25Retriever
from haystack.document_stores.in_memory import InMemoryDocumentStore

from ingest import Clause

RRF_K = 60

# Domain words people use on the ramp -> words used in procedures.
GLOSSARY = {
    "ppe": "personal protective equipment",
    "tug": "vehicle",
    "props": "propellers",
    "prop": "propeller",
    "gpu": "ground power",
    "apu": "apu auxiliary power",
    "dg": "dangerous goods",
    "jet blast": "engine exhaust",
    "hi-vis": "high-visibility",
}
STOPWORDS = frozenset("""a an the is are am be been was were to of in on at for and or what when where which who whom
why how do does did i we you my our your me us it its this that these those there can could should would will shall
may with from by as if then than so any some all about has have had""".split())  # keep spatial words: under, over, into
_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)?")


def stem(w: str) -> str:
    """Light English stemmer: enough to match vehicle/vehicles, park/parked/parking, leave/left."""
    irregular = {"left": "leav", "leave": "leav", "children": "child"}
    if w in irregular:
        return irregular[w]
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            w = w[: -len(suf)]
            break
    return w[:-1] if len(w) > 3 and w.endswith("e") else w


def normalize(text: str) -> str:
    t = text.lower()
    for k, v in GLOSSARY.items():
        t = re.sub(rf"\b{re.escape(k)}\b", f"{k} {v}", t)
    return " ".join(stem(w) for w in _WORD.findall(t) if w not in STOPWORDS)


@dataclass
class Hit:
    clause: Clause
    bm25: float
    coverage: float
    cosine: float | None
    rrf: float

    def to_dict(self) -> dict:
        d = self.clause.to_dict()
        d["score"] = round(self.coverage, 3)
        d["bm25"] = round(self.bm25, 3)
        if self.cosine is not None:
            d["semantic"] = round(self.cosine, 3)
        return d


class Embedder:
    def __init__(self, name: str):
        from sentence_transformers import SentenceTransformer

        self.name = name
        self.model = SentenceTransformer(name)
        self.e5 = "e5" in name.lower()

    def encode(self, texts: list[str], query: bool) -> list[list[float]]:
        if self.e5:
            texts = [("query: " if query else "passage: ") + t for t in texts]
        return self.model.encode(texts, normalize_embeddings=True).tolist()


def load_embedder() -> Embedder | None:
    name = os.getenv("CLEARWAY_EMBED_MODEL", "").strip()
    if not name:
        return None
    try:
        return Embedder(name)
    except Exception as e:  # model missing or no network: run BM25-only, loudly
        print(f"[retrieval] embeddings disabled: {type(e).__name__}: {e}")
        return None


class Index:
    def __init__(self, clauses: list[Clause], cover_min: float | None = None, embed_min: float | None = None,
                 embedder: Embedder | None = None):
        self.clauses = clauses
        self.by_key = {c.key: c for c in clauses}
        self.cover_min = cover_min if cover_min is not None else float(os.getenv("SOP_MIN_COVERAGE", "0.40"))
        self.embed_min = embed_min if embed_min is not None else float(os.getenv("SOP_EMBED_MIN", "0.82"))
        self.title_terms = {c.key: set(normalize(c.title).split()) for c in clauses}
        self.terms = {c.key: set(normalize(f"{c.doc_title}. {c.title}. {c.text}").split()) for c in clauses}
        n = len(clauses)
        df = Counter(t for ts in self.terms.values() for t in ts)
        self._idf = lambda t: math.log((n - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5) + 1)
        self.store = InMemoryDocumentStore()
        self.store.write_documents([
            Document(id=f"{c.doc_id}#{c.number}", content=normalize(f"{c.doc_title}. {c.title}. {c.text}"),
                     meta={"key": list(c.key)})
            for c in clauses
        ])
        self.bm25 = InMemoryBM25Retriever(self.store, scale_score=True)
        self.embedder = embedder
        self._vecs = embedder.encode([f"{c.title}. {c.text}" for c in clauses], query=False) if embedder else None

    @property
    def mode(self) -> str:
        return f"hybrid({self.embedder.name})" if self.embedder else "bm25"

    def coverage(self, query_terms: set[str], key: tuple) -> float:
        total = sum(self._idf(t) for t in query_terms)
        return sum(self._idf(t) for t in query_terms & self.terms[key]) / total if total else 0.0

    def search(self, query: str, top_k: int = 4) -> list[Hit]:
        pool = max(top_k * 3, 10)
        bm = self.bm25.run(query=normalize(query), top_k=pool)["documents"]
        bm_score = {tuple(d.meta["key"]): float(d.score or 0) for d in bm}
        bm_rank = {k: i for i, k in enumerate(bm_score)}
        cos: dict[tuple, float] = {}
        cos_rank: dict[tuple, int] = {}
        if self.embedder:
            q = self.embedder.encode([query], query=True)[0]
            sims = [(c.key, sum(a * b for a, b in zip(q, v, strict=True))) for c, v in zip(self.clauses, self._vecs, strict=True)]
            sims.sort(key=lambda x: -x[1])
            for i, (k, s) in enumerate(sims[:pool]):
                cos[k] = s
                cos_rank[k] = i
        qt = set(normalize(query).split())
        keys = set(bm_rank) | set(cos_rank)
        cov = {k: self.coverage(qt, k) for k in keys}
        cov_rank = {k: i for i, k in enumerate(sorted(keys, key=lambda k: (-cov[k], bm_rank.get(k, 999))))}
        # clause titles summarise the clause: a question that matches the title is a strong signal
        tmatch = {k: self.coverage(qt & self.title_terms[k], k) * len(qt & self.title_terms[k]) for k in keys}
        title_rank = {k: i for i, k in enumerate(sorted(keys, key=lambda k: (-tmatch[k], bm_rank.get(k, 999))))}
        hits = []
        for k in keys:
            if cov[k] < self.cover_min and cos.get(k, -1) < self.embed_min:
                continue
            rrf = 1 / (RRF_K + cov_rank[k]) + 0.5 / (RRF_K + title_rank[k])  # title: half weight
            rrf += 1 / (RRF_K + bm_rank[k]) if k in bm_rank else 0
            rrf += 1 / (RRF_K + cos_rank[k]) if k in cos_rank else 0
            hits.append(Hit(self.by_key[k], bm_score.get(k, 0.0), cov[k], cos.get(k), rrf))
        hits.sort(key=lambda h: (-h.rrf, -h.coverage))
        return hits[:top_k]
