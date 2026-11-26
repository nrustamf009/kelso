"""Load procedure documents and split them into numbered clauses.

Markdown: YAML front matter (id, title, version, effective, owner, status) and
'## 4' / '### 4.2 Title' headings.
PDF / DOCX: optional (pip install clearway[docs]). Metadata comes from a sidecar
'<file>.meta.yaml'. Clauses are detected from lines that start with a number
such as '4.2 Engine start clearance'.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

MD_HEADING = re.compile(r"^(#{2,4})\s+(\d+(?:\.\d+)*)\.?\s+(.*)$")
PLAIN_HEADING = re.compile(r"^(\d+(?:\.\d+){0,3})\.?\s+([A-Z][^.]{2,80})$")
REQUIRED = ("id", "title", "version", "effective")


@dataclass
class Clause:
    doc_id: str
    number: str
    title: str
    text: str
    version: str
    effective: str
    doc_title: str
    owner: str = ""
    source: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.doc_id, self.number)

    @property
    def citation(self) -> str:
        return f"[{self.doc_id} §{self.number}, v{self.version}]"

    def to_dict(self) -> dict:
        return {
            "citation": self.citation, "doc_id": self.doc_id, "doc_title": self.doc_title,
            "clause": self.number, "clause_title": self.title, "version": self.version,
            "effective": self.effective, "text": self.text,
        }


@dataclass
class DocMeta:
    id: str
    title: str
    version: str
    effective: str
    owner: str = ""
    status: str = ""
    file: str = ""
    clauses: int = 0
    extra: dict = field(default_factory=dict)


def _meta_from(d: dict, file: str) -> DocMeta:
    missing = [k for k in REQUIRED if k not in d]
    if missing:
        raise ValueError(f"{file}: missing metadata {missing}")
    return DocMeta(id=str(d["id"]).upper(), title=str(d["title"]), version=str(d["version"]),
                   effective=str(d["effective"]), owner=str(d.get("owner", "")),
                   status=str(d.get("status", "")), file=file)


def _split(lines: list[str], heading: re.Pattern, meta: DocMeta, groups=(2, 3)) -> list[Clause]:
    out: list[Clause] = []
    cur: dict | None = None
    for raw in lines:
        line = raw.strip()
        m = heading.match(line)
        if m:
            if cur and cur["text"].strip():
                out.append(Clause(meta.id, cur["num"], cur["title"], cur["text"].strip(), meta.version,
                                  meta.effective, meta.title, meta.owner, meta.file))
            cur = {"num": m.group(groups[0]).rstrip("."), "title": m.group(groups[1]).strip(), "text": ""}
        elif cur is not None and line:
            cur["text"] += line + " "
    if cur and cur["text"].strip():
        out.append(Clause(meta.id, cur["num"], cur["title"], cur["text"].strip(), meta.version,
                          meta.effective, meta.title, meta.owner, meta.file))
    return out


def load_markdown(path: Path) -> tuple[DocMeta, list[Clause]]:
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        raise ValueError(f"{path.name}: no front matter")
    _, fm, body = raw.split("---", 2)
    meta = _meta_from(yaml.safe_load(fm), path.name)
    return meta, _split(body.splitlines(), MD_HEADING, meta)


def _sidecar(path: Path) -> DocMeta:
    side = path.with_suffix(path.suffix + ".meta.yaml")
    if not side.exists():
        raise ValueError(f"{path.name}: needs {side.name} with {REQUIRED}")
    return _meta_from(yaml.safe_load(side.read_text(encoding="utf-8")), path.name)


def load_pdf(path: Path) -> tuple[DocMeta, list[Clause]]:
    from pypdf import PdfReader

    meta = _sidecar(path)
    lines = [ln for page in PdfReader(str(path)).pages for ln in (page.extract_text() or "").splitlines()]
    return meta, _split(lines, PLAIN_HEADING, meta, groups=(1, 2))


def load_docx(path: Path) -> tuple[DocMeta, list[Clause]]:
    import docx

    meta = _sidecar(path)
    lines = [p.text for p in docx.Document(str(path)).paragraphs]
    return meta, _split(lines, PLAIN_HEADING, meta, groups=(1, 2))


LOADERS = {".md": load_markdown, ".pdf": load_pdf, ".docx": load_docx}


def load_dir(folder: Path) -> tuple[dict[str, DocMeta], list[Clause]]:
    docs: dict[str, DocMeta] = {}
    clauses: list[Clause] = []
    for path in sorted(folder.iterdir()):
        loader = LOADERS.get(path.suffix.lower())
        if not loader or path.name.endswith(".meta.yaml"):
            continue
        meta, cl = loader(path)
        if meta.id in docs:
            raise ValueError(f"duplicate document id {meta.id} in {path.name}")
        meta.clauses = len(cl)
        docs[meta.id] = meta
        clauses.extend(cl)
    return docs, clauses
