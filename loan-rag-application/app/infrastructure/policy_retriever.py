import re
from pathlib import Path

from app.domain.models import Evidence


def tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


class PolicyRetriever:
    """Small transparent lexical retriever for a zero-service local demo."""

    def __init__(self, directory: Path):
        self.chunks = []
        for path in sorted(directory.glob("*.md")):
            raw = path.read_text(encoding="utf-8")
            for index, paragraph in enumerate(p for p in raw.split("\n\n") if p.strip()):
                self.chunks.append((path.name, index, paragraph.strip(), tokens(paragraph)))

    def search(self, query: str, limit: int = 4) -> list[Evidence]:
        query_tokens = tokens(query)
        scored = []
        for source, index, text, terms in self.chunks:
            overlap = len(query_tokens & terms)
            score = overlap / max(1, len(query_tokens))
            if score > 0:
                scored.append((score, source, index, text))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            Evidence(
                source=source,
                text=text,
                score=score,
                chunk_id=f"{source}#{index}",
            )
            for score, source, index, text in scored[:limit]
        ]
