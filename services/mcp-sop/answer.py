"""Build an answer from retrieved clauses, and check it before it goes out.

Two paths:
- extractive: the answer is the clause's own sentences that best match the
  question, with the citation. No model. Cannot invent anything.
- model: a model (via the gateway) writes a short answer from the clauses.
  The verifier then checks that (1) every citation in the answer was retrieved,
  (2) there is at least one citation, (3) every number in the answer appears
  in a cited clause. If any check fails, the extractive answer is returned
  instead and the failure is recorded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from retrieval import Hit

CITE = re.compile(r"\[([A-Z]{2,4}-\d{2,3}) §(\d+(?:\.\d+)*), v([\d.]+)\]")
NUM = re.compile(r"\d+(?:[.,]\d+)?")
SENT = re.compile(r"(?<=[.!?])\s+")
STOP = set("""a an the is are be to of in on at for and or what when how many much do does i we my our can
must should with from by it this that which who where why any there near behind front before after""".split())

SYSTEM = """You answer airport ground-procedure questions using ONLY the clauses provided.
Write 1-3 short sentences in the language of the question. After each sentence put the
citation of the clause it comes from, copied exactly, e.g. [RS-01 §4.2, v2.1].
Never add numbers, limits or steps that are not in the clauses. If the clauses do not
answer the question, reply exactly: NO_BASIS"""


def _tokens(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-zA-Z]+|\d+", text.lower()) if w not in STOP and len(w) > 1}


@dataclass
class Answer:
    status: str  # ok | no_basis
    text: str
    citations: list[str]
    mode: str  # extractive | model | model_rejected
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = {"status": self.status, "answer": self.text, "citations": self.citations, "mode": self.mode}
        if self.problems:
            d["verifier"] = self.problems
        return d


def extractive(question: str, hits: list[Hit], max_sentences: int = 2) -> Answer:
    top = hits[0].clause
    q = _tokens(question)
    sents = [s.strip() for s in SENT.split(top.text) if s.strip()]
    scored = sorted(range(len(sents)), key=lambda i: (-len(q & _tokens(sents[i])), i))
    keep = sorted(scored[:max_sentences])
    body = " ".join(sents[i] for i in keep)
    return Answer("ok", f"{body} {top.citation}", [top.citation], "extractive")


def verify(text: str, hits: list[Hit]) -> list[str]:
    problems: list[str] = []
    allowed = {h.clause.citation: h.clause for h in hits}
    found = [f"[{a} §{b}, v{c}]" for a, b, c in CITE.findall(text)]
    if not found:
        problems.append("no citation")
    unknown = [c for c in found if c not in allowed]
    if unknown:
        problems.append(f"citation not retrieved: {unknown}")
    cited_text = " ".join(allowed[c].text + " " + allowed[c].title for c in found if c in allowed)
    stripped = CITE.sub("", text)
    cited_nums = {n.replace(",", ".") for n in NUM.findall(cited_text)}
    extra = [n for n in NUM.findall(stripped) if n.replace(",", ".") not in cited_nums]
    if extra:
        problems.append(f"numbers not in cited clauses: {extra}")
    return problems


def with_model(question: str, hits: list[Hit], generate) -> Answer:
    """generate(system, user, sources) -> str. Falls back to extractive on any failed check."""
    context = "\n\n".join(f"{h.clause.citation} {h.clause.title}: {h.clause.text}" for h in hits)
    raw = generate(SYSTEM, f"Clauses:\n{context}\n\nQuestion: {question}", [h.clause.citation for h in hits]).strip()
    if raw == "NO_BASIS":
        return Answer("no_basis", "", [], "model")
    problems = verify(raw, hits)
    if problems:
        fb = extractive(question, hits)
        fb.mode, fb.problems = "model_rejected", problems
        return fb
    cites = list(dict.fromkeys(f"[{a} §{b}, v{c}]" for a, b, c in CITE.findall(raw)))
    return Answer("ok", raw, cites, "model")
