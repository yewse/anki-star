from __future__ import annotations

import re

from .models import KnowledgeAtom, ParsedDocument


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text).strip()


def _terms(text: str) -> set[str]:
    latin = re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", text.lower())
    chinese_chunks = re.findall(r"[\u4e00-\u9fff]{2,}", text)
    chinese = []
    for chunk in chinese_chunks:
        chinese.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return set(latin + chinese)


class SourceBinder:
    """Treat model span identifiers as claims and recompute them from verbatim evidence."""

    def __init__(self, document: ParsedDocument):
        self.document = document

    def bind_atom(self, atom: KnowledgeAtom) -> KnowledgeAtom:
        quote = _compact(atom.source_quote)
        hits = [span.span_id for span in self.document.spans if quote and quote in _compact(span.text)]
        if not hits and quote:
            hits = self._contiguous_hits(quote)
        atom.source_span_ids = hits
        atom.apt_self_check.apt4_source_traceable = bool(hits)
        if not hits:
            atom.grounding_issues.append("source_quote 无法在解析后的源文中逐字定位")
            atom.confidence = min(atom.confidence, 0.54)
        return atom

    def _contiguous_hits(self, quote: str, max_spans: int = 8) -> list[str]:
        span_limit = min(max_spans, len(self.document.spans))
        for width in range(2, span_limit + 1):
            for index in range(len(self.document.spans) - width + 1):
                group = self.document.spans[index : index + width]
                if quote in _compact("\n".join(item.text for item in group)):
                    return [item.span_id for item in group]
        return []

    def groundedness(self, answer: str, atom: KnowledgeAtom) -> float:
        evidence = f"{atom.source_quote} {atom.content}"
        target_terms = _terms(answer)
        if not target_terms:
            return 1.0 if _compact(answer) in _compact(evidence) else 0.0
        covered = target_terms & _terms(evidence)
        return round(len(covered) / len(target_terms), 4)
