from __future__ import annotations

from .config import SourceConfig
from .models import ParsedDocument, SourceSpan


def estimate_tokens(text: str) -> int:
    """Conservative mixed Chinese/Latin estimate for routing, not billing."""
    cjk = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
    non_cjk = len(text) - cjk
    return cjk + (non_cjk + 3) // 4


class DocumentRouter:
    def __init__(self, config: SourceConfig):
        self.config = config

    def route(self, document: ParsedDocument) -> tuple[str, int, list[ParsedDocument]]:
        total = estimate_tokens(document.anchored_text)
        chunk_limit = min(self.config.full_document_input_limit, self.config.analysis_chunk_input_limit)
        if total <= chunk_limit:
            return "full_document", total, [document]
        volumes: list[ParsedDocument] = []
        current: list[SourceSpan] = []
        current_tokens = 0
        volume_limit = min(self.config.volume_input_limit, chunk_limit)
        for span in document.spans:
            cost = estimate_tokens(span.text) + 30
            if current and current_tokens + cost > volume_limit:
                volumes.append(self._volume(document, current, len(volumes) + 1))
                current = []
                current_tokens = 0
            current.append(span)
            current_tokens += cost
        if current:
            volumes.append(self._volume(document, current, len(volumes) + 1))
        return "analysis_volumes", total, volumes

    @staticmethod
    def _volume(document: ParsedDocument, spans: list[SourceSpan], number: int) -> ParsedDocument:
        return document.model_copy(
            update={
                "title": f"{document.title} / volume {number}",
                "spans": spans,
                "metadata": {**document.metadata, "volume": str(number)},
            }
        )
