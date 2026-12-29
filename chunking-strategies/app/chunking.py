"""Six chunking strategies over the same corpus.

1. fixed       -- N characters, blind cuts, overlap. The baseline.
2. recursive   -- split on paragraph > line > sentence > word, merge to size.
3. semantic    -- split where adjacent-sentence similarity drops (topic shift).
4. structure   -- markdown headings define chunks; heading stays with its text.
5. parent-child-- index small children, return the larger parent section.
6. contextual  -- recursive chunks with "[Title > Section]" prepended before
                  embedding, so an orphan chunk still says what it is about.

Late chunking is NOT implemented as a seventh strategy: it embeds the whole
document with a long-context embedding model first and pools token vectors
per chunk afterwards, which needs that model. `late_chunking()` is the honest
interface stub -- see README. Contextual headers are the cheap approximation
that runs anywhere.

No API keys anywhere. Embeddings for retrieval are TF-IDF (app/retrieval.py),
labelled a stand-in for a real embedding model: the comparison between
chunkers is still meaningful, absolute numbers would move with real vectors.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from .corpus import Document

WORDS = re.compile(r"[a-z0-9$]+")


def tokens(text: str) -> list[str]:
    return WORDS.findall(text.lower())


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    section: str
    text: str           # what gets embedded / returned (may carry a header)
    start: int          # offsets into the source document (body, excl. header)
    end: int
    parent_id: str | None = None
    metadata: dict = field(default_factory=dict)

    @property
    def approx_tokens(self) -> int:
        return len(self.text.split())


# --------------------------------------------------------------------------
# Heading map: which section owns a character offset?
# --------------------------------------------------------------------------

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)


def sections(doc: Document) -> list[tuple[str, int, int]]:
    """[(section_name, start, end)] for level-2 headings (level-1 = title)."""
    heads = [(m.group(2).strip(), m.start(), len(m.group(1)))
             for m in _HEADING.finditer(doc.text)]
    out: list[tuple[str, int, int]] = []
    level2 = [(name, start) for name, start, lvl in heads if lvl == 2]
    for i, (name, start) in enumerate(level2):
        end = level2[i + 1][1] if i + 1 < len(level2) else len(doc.text)
        out.append((name, start, end))
    return out


def section_at(doc: Document, offset: int) -> str:
    current = doc.title
    for name, start, _end in sections(doc):
        if start <= offset:
            current = name
    return current


def _mk(doc: Document, strategy: str, i: int, text: str, start: int, end: int,
        **kw) -> Chunk:
    return Chunk(f"{doc.doc_id}:{strategy}:{i}", doc.doc_id, doc.title,
                 section_at(doc, start), text, start, end, **kw)


# --------------------------------------------------------------------------
# 1. Fixed-size
# --------------------------------------------------------------------------

def fixed_size(doc: Document, size: int = 220, overlap: int = 30) -> list[Chunk]:
    if not 0 <= overlap < size:
        raise ValueError("overlap must be smaller than size")
    chunks, start, i = [], 0, 0
    while start < len(doc.text):
        end = min(start + size, len(doc.text))
        chunks.append(_mk(doc, "fixed", i, doc.text[start:end], start, end))
        i += 1
        if end == len(doc.text):
            break
        start = end - overlap
    return chunks


# --------------------------------------------------------------------------
# 2. Recursive (separator hierarchy)
# --------------------------------------------------------------------------

_SEPARATORS = ["\n\n", "\n", ". ", " "]


def _split_pieces(text: str, base: int, size: int,
                  separators: list[str]) -> list[tuple[str, int]]:
    """(piece, offset) pieces each <= size, preferring coarse separators."""
    if len(text) <= size:
        return [(text, base)] if text.strip() else []
    if not separators:  # last resort: hard cut
        return [(text[i:i + size], base + i)
                for i in range(0, len(text), size)]
    sep, rest = separators[0], separators[1:]
    pieces, pos = [], 0
    parts = text.split(sep)
    for j, part in enumerate(parts):
        piece = part + (sep if j < len(parts) - 1 else "")
        if piece.strip():
            if len(piece) <= size:
                pieces.append((piece, base + pos))
            else:
                pieces.extend(_split_pieces(piece, base + pos, size, rest))
        pos += len(piece)
    return pieces


def _merge(pieces: list[tuple[str, int]], size: int,
           overlap: int) -> list[tuple[str, int, int]]:
    """Greedily merge pieces to <= size, carrying `overlap` chars of tail."""
    merged: list[tuple[str, int, int]] = []
    cur_text, cur_start = "", None
    for piece, off in pieces:
        if cur_start is not None and len(cur_text) + len(piece) > size:
            merged.append((cur_text, cur_start, cur_start + len(cur_text)))
            tail = cur_text[-overlap:] if overlap else ""
            cur_text, cur_start = tail, off - len(tail)
            # A single piece bigger than the remaining room: drop the tail
            # rather than emit an oversize chunk.
            if len(cur_text) + len(piece) > size:
                cur_text, cur_start = "", off
        if cur_start is None:
            cur_start = off
        cur_text += piece
    if cur_text.strip():
        merged.append((cur_text, cur_start, cur_start + len(cur_text)))
    return merged


def recursive(doc: Document, size: int = 240, overlap: int = 30) -> list[Chunk]:
    pieces = _split_pieces(doc.text, 0, size, _SEPARATORS)
    return [_mk(doc, "recursive", i, text, start, end)
            for i, (text, start, end) in enumerate(_merge(pieces, size, overlap))]


# --------------------------------------------------------------------------
# 3. Semantic (adjacent-sentence similarity breakpoints)
# --------------------------------------------------------------------------

_SENTENCE = re.compile(r"[^.!?]+[.!?]")
_STOP = {"the", "a", "an", "is", "are", "to", "of", "in", "on", "for", "and",
         "or", "you", "your", "we", "it", "with", "after", "before", "must",
         "may", "can", "will", "if", "when", "each", "any", "per", "that",
         "this", "from", "by", "at", "be", "not", "no"}


def _sentences(doc: Document) -> list[tuple[str, int]]:
    """Sentences with source offsets. Heading lines are blanked (same length,
    so offsets stay true) and line-wraps become spaces: the boundary detector
    sees prose only, which is semantic chunking's blind spot on structured
    docs."""
    blanked = "\n".join(" " * len(line) if line.startswith("#") else line
                        for line in doc.text.split("\n"))
    flat = blanked.replace("\n", " ")
    return [(m.group(), m.start()) for m in _SENTENCE.finditer(flat)
            if m.group().strip()]


def _cosine(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(a[t] * b[t] for t in a.keys() & b.keys())
    return dot / (math.sqrt(sum(v * v for v in a.values())) *
                  math.sqrt(sum(v * v for v in b.values())))


def semantic(doc: Document, max_chars: int = 520,
             breakpoint: float = 0.05) -> list[Chunk]:
    """New chunk where a sentence stops resembling the chunk so far.

    Each sentence is compared with the running centroid of the current chunk
    (a recognised variant of the adjacent-sentence method, and far more
    stable with a sparse stand-in). With a real embedding model both vectors
    are embeddings; here they are word-overlap counters -- same shape,
    weaker signal, labelled as such.
    """
    groups: list[list[tuple[str, int]]] = []
    cur: list[tuple[str, int]] = []
    cur_len = 0
    centroid: Counter = Counter()
    for text, off in _sentences(doc):
        vec = Counter(t for t in tokens(text) if t not in _STOP)
        shift = bool(cur) and _cosine(centroid, vec) < breakpoint
        if cur and (shift or cur_len + len(text) > max_chars):
            groups.append(cur)
            cur, cur_len, centroid = [], 0, Counter()
        cur.append((text, off))
        cur_len += len(text)
        centroid.update(vec)
    if cur:
        groups.append(cur)
    chunks = []
    for i, group in enumerate(groups):
        start = group[0][1]
        end = group[-1][1] + len(group[-1][0])
        chunks.append(_mk(doc, "semantic", i, doc.text[start:end], start, end))
    return chunks


# --------------------------------------------------------------------------
# 4. Structure-aware (markdown headings)
# --------------------------------------------------------------------------

def structure(doc: Document, max_chars: int = 700) -> list[Chunk]:
    """One chunk per heading section; oversize sections split by paragraph,
    with the heading repeated so no chunk is an orphan."""
    chunks: list[Chunk] = []
    for name, start, end in sections(doc):
        body = doc.text[start:end].strip()
        if len(body) <= max_chars:
            chunks.append(_mk(doc, "structure", len(chunks), body, start, end))
            continue
        heading = body.split("\n", 1)[0]
        pieces = _split_pieces(body, start, max_chars, ["\n\n", "\n", ". ", " "])
        for text, off in pieces:
            text = text.strip()
            if not text.startswith("#"):
                text = f"{heading}\n{text}"
            chunks.append(_mk(doc, "structure", len(chunks), text,
                              off, off + len(text)))
    return chunks


# --------------------------------------------------------------------------
# 5. Parent-child (index children, return parents)
# --------------------------------------------------------------------------

def parent_child(doc: Document, child_size: int = 160,
                 parent_max: int = 700) -> tuple[list[Chunk], dict[str, Chunk]]:
    """Returns (children to index, parents by id to return at query time)."""
    parents = {p.chunk_id: p for p in structure(doc, parent_max)}
    # structure() ids say "structure"; rename so ids tell the truth.
    parents = {pid.replace(":structure:", ":parent:"): Chunk(
        pid.replace(":structure:", ":parent:"), p.doc_id, p.title, p.section,
        p.text, p.start, p.end) for pid, p in parents.items()}
    children: list[Chunk] = []
    for parent in parents.values():
        pieces = _split_pieces(parent.text, parent.start, child_size,
                               _SEPARATORS)
        for text, off in pieces:
            if not text.strip():
                continue
            child = _mk(doc, "child", len(children), text, off, off + len(text),
                        parent_id=parent.chunk_id)
            children.append(child)
    return children, parents


# --------------------------------------------------------------------------
# 6. Contextual headers (+ late-chunking stub)
# --------------------------------------------------------------------------

def contextual(doc: Document, size: int = 240, overlap: int = 30) -> list[Chunk]:
    """Recursive chunks, each prepended with "[Title > Section]" before
    embedding. The header is part of the embedded/returned text; start/end
    still point at the body in the source."""
    out = []
    for chunk in recursive(doc, size, overlap):
        # Label by the section owning the chunk's midpoint: a chunk that
        # starts in the tail of the previous section is mostly about the next.
        section = section_at(doc, (chunk.start + chunk.end) // 2)
        header = f"[{doc.title} > {section}]\n"
        out.append(Chunk(chunk.chunk_id.replace(":recursive:", ":contextual:"),
                         doc.doc_id, doc.title, section,
                         header + chunk.text, chunk.start, chunk.end,
                         metadata={"context_header": header.strip()}))
    return out


def late_chunking(doc: Document, embed_document=None) -> list[Chunk]:
    """Interface stub -- deliberately not faked.

    Late chunking embeds the WHOLE document with a long-context embedding
    model, then mean-pools the token vectors inside each chunk span, so every
    chunk vector carries document context. That needs a long-context
    embedding model returning per-token vectors; TF-IDF cannot stand in for
    it honestly. Pass such a model as `embed_document` in a real deployment;
    until then, contextual headers (above) are the runnable approximation.
    """
    raise NotImplementedError(
        "late chunking requires a long-context embedding model with "
        "per-token vectors; use contextual() as the offline approximation")


STRATEGIES = ["fixed", "recursive", "semantic", "structure",
              "parent-child", "contextual"]


def chunk_corpus(strategy: str, docs: list[Document]
                 ) -> tuple[list[Chunk], dict[str, Chunk]]:
    """(indexed chunks, parents-by-id). Parents only for parent-child."""
    indexed: list[Chunk] = []
    parents: dict[str, Chunk] = {}
    for doc in docs:
        if strategy == "fixed":
            indexed += fixed_size(doc)
        elif strategy == "recursive":
            indexed += recursive(doc)
        elif strategy == "semantic":
            indexed += semantic(doc)
        elif strategy == "structure":
            indexed += structure(doc)
        elif strategy == "contextual":
            indexed += contextual(doc)
        elif strategy == "parent-child":
            children, doc_parents = parent_child(doc)
            indexed += children
            parents.update(doc_parents)
        else:
            raise ValueError(f"unknown strategy: {strategy}")
    return indexed, parents
