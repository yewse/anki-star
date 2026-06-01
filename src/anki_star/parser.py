from __future__ import annotations

import hashlib
import re
from pathlib import Path

import fitz
from bs4 import BeautifulSoup
from ebooklib import ITEM_DOCUMENT, epub

from .models import ParsedDocument, SourceSpan


class DocumentParseError(ValueError):
    pass


class DocumentParser:
    """Extract semantic text blocks while preserving program-verifiable source locations."""

    def parse(self, path: Path) -> ParsedDocument:
        path = path.resolve()
        if not path.exists():
            raise DocumentParseError(f"Source document does not exist: {path}")
        suffix = path.suffix.lower().lstrip(".")
        data = path.read_bytes()
        sha256 = hashlib.sha256(data).hexdigest()
        if suffix in {"md", "markdown", "txt"}:
            spans = self._parse_text(path, markdown=suffix != "txt")
        elif suffix in {"html", "htm"}:
            spans = self._parse_html(path)
        elif suffix == "pdf":
            spans = self._parse_pdf(path)
        elif suffix == "epub":
            spans = self._parse_epub(path)
        else:
            raise DocumentParseError(f"Unsupported format: .{suffix}")
        if not spans:
            raise DocumentParseError("No readable text was extracted from the source document.")
        title = next((s.text.lstrip("# ").strip() for s in spans if s.kind == "heading"), path.stem)
        return ParsedDocument(
            source_path=path,
            filename=path.name,
            sha256=sha256,
            title=title,
            format=suffix,
            spans=spans,
        )

    def _parse_text(self, path: Path, *, markdown: bool) -> list[SourceSpan]:
        content = path.read_text(encoding="utf-8-sig")
        lines = content.splitlines()
        blocks: list[tuple[list[str], int, int, str]] = []
        current: list[str] = []
        start = 1
        in_fence = False
        kind = "paragraph"
        for number, line in enumerate(lines, 1):
            heading = markdown and re.match(r"^\s{0,3}#{1,6}\s+\S", line)
            if heading and current:
                blocks.append((current, start, number - 1, kind))
                current = []
            if heading:
                blocks.append(([line], number, number, "heading"))
                start = number + 1
                kind = "paragraph"
                continue
            if markdown and line.lstrip().startswith("```"):
                if current and not in_fence:
                    blocks.append((current, start, number - 1, kind))
                    current = []
                    start = number
                in_fence = not in_fence
                kind = "code"
            if not line.strip() and current and not in_fence:
                blocks.append((current, start, number - 1, kind))
                current = []
                start = number + 1
                kind = "paragraph"
                continue
            if line.strip() or in_fence:
                if not current:
                    start = number
                current.append(line)
        if current:
            blocks.append((current, start, len(lines), kind))
        return self._spans(path.name, [(("\n".join(b)).strip(), s, e, k, None) for b, s, e, k in blocks])

    def _parse_html(self, path: Path) -> list[SourceSpan]:
        soup = BeautifulSoup(path.read_text(encoding="utf-8-sig"), "html.parser")
        blocks = []
        line = 1
        for node in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "pre", "table"]):
            text = node.get_text(" ", strip=True)
            if not text:
                continue
            kind = "heading" if node.name.startswith("h") else ("code" if node.name == "pre" else node.name)
            blocks.append((text, line, line, kind, None))
            line += 1
        return self._spans(path.name, blocks)

    def _parse_pdf(self, path: Path) -> list[SourceSpan]:
        blocks = []
        with fitz.open(path) as document:
            for page_number, page in enumerate(document, 1):
                line = 1
                for raw in page.get_text("blocks"):
                    text = raw[4].strip()
                    if not text:
                        continue
                    line_count = max(1, len(text.splitlines()))
                    blocks.append((text, line, line + line_count - 1, "paragraph", page_number))
                    line += line_count
        return self._spans(path.name, blocks)

    def _parse_epub(self, path: Path) -> list[SourceSpan]:
        book = epub.read_epub(str(path), options={"ignore_ncx": True})
        blocks = []
        line = 1
        for item in book.get_items_of_type(ITEM_DOCUMENT):
            soup = BeautifulSoup(item.get_content(), "html.parser")
            for node in soup.find_all(["h1", "h2", "h3", "p", "li", "pre"]):
                text = node.get_text(" ", strip=True)
                if text:
                    kind = "heading" if node.name.startswith("h") else node.name
                    blocks.append((text, line, line, kind, None))
                    line += 1
        return self._spans(path.name, blocks)

    @staticmethod
    def _spans(
        filename: str, blocks: list[tuple[str, int, int, str, int | None]]
    ) -> list[SourceSpan]:
        spans = []
        chapter: str | None = None
        for ordinal, (text, start, end, kind, page) in enumerate(blocks, 1):
            if kind == "heading":
                chapter = text.lstrip("# ").strip()
            location = f"p{page:04d}:" if page is not None else ""
            span_id = f"{filename}:{location}L{start:04d}-L{end:04d}"
            spans.append(
                SourceSpan(
                    span_id=span_id,
                    ordinal=ordinal,
                    text=text,
                    kind=kind,
                    chapter=chapter,
                    page=page,
                    start_line=start,
                    end_line=end,
                )
            )
        return spans

