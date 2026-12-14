"""Glossary corrections over transcript words (case-insensitive, whole words, may span words).

Every applied replacement is logged in `Transcript.replacements` so editors can see and undo it.
"""

from __future__ import annotations

import re

from ..config import Glossary
from .transcript import Replacement, Transcript, Word

_EDGE_PUNCT = re.compile(r"^([\"'“‘(\[]*)(.*?)([\"'”’)\].,;:!?]*)$", re.S)


def norm_token(text: str) -> str:
    return re.sub(r"[^\w'+-]", "", text.lower()).strip("'-")


def _split_edges(text: str) -> tuple[str, str, str]:
    m = _EDGE_PUNCT.match(text)
    return (m.group(1), m.group(2), m.group(3)) if m else ("", text, "")


def apply_glossary(tr: Transcript, glossary: Glossary) -> Transcript:
    rules = []
    for wrong, right in glossary.replacements.items():
        pat = [norm_token(t) for t in wrong.split()]
        pat = [p for p in pat if p]
        if pat:
            rules.append((pat, right))
    # Exact-case fixes for known terms written in a different case ("pmbok" -> "PMBOK").
    # Only acronym-like terms (PMBOK, PgMP, PMI-ACP); "Agile" vs "agile" is left alone.
    for term in glossary.terms:
        if " " not in term and term not in (term.lower(), term.capitalize()):
            rules.append(([norm_token(term)], term))
    rules.sort(key=lambda r: len(r[0]), reverse=True)  # longest match first

    words = tr.words
    norms = [norm_token(w.text) for w in words]
    out: list[Word] = []
    i = 0
    while i < len(words):
        applied = False
        for pat, right in rules:
            n = len(pat)
            if norms[i:i + n] == pat:
                lead, core, _ = _split_edges(words[i].text)
                _, _, trail = _split_edges(words[i + n - 1].text)
                original = " ".join(w.text for w in words[i:i + n])
                fixed = right
                if core[:1].isupper() and right[:1].islower():
                    fixed = right[:1].upper() + right[1:]  # sentence start stays capitalized
                new_text = f"{lead}{fixed}{trail}"
                if new_text != original:
                    tr.replacements.append(Replacement(original=original, replacement=new_text,
                                                       word_index=len(out), start=words[i].start))
                seg = words[i:i + n]
                out.append(Word(text=new_text, start=seg[0].start, end=seg[-1].end,
                                prob=min(w.prob for w in seg), speaker=seg[0].speaker))
                i += n
                applied = True
                break
        if not applied:
            out.append(words[i])
            i += 1
    tr.words = out
    return tr
