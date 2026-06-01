from __future__ import annotations

import hashlib
import html
import json
from pathlib import Path

import genanki

from .review import ReviewStore


CARD_CSS = """
.card { font-family: -apple-system, "Noto Sans SC", sans-serif; font-size: 20px;
 color: #eef2ff; background: #111827; line-height: 1.55; text-align: left; }
.question { font-size: 25px; font-weight: 650; color: #f8fafc; }
.core { margin: 16px 0; padding: 14px; border-left: 4px solid #38bdf8; background: #1e293b; }
.aux { color: #cbd5e1; margin-top: 10px; }
.source { border-top: 1px solid #334155; margin-top: 18px; padding-top: 12px;
 font-size: 14px; color: #94a3b8; }
.meta { font-size: 13px; color: #64748b; }
"""


def _stable_id(value: str) -> int:
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest()[:8], 16)


def export_apkg(run_dir: Path, output_path: Path, deck_name: str) -> int:
    run_dir = run_dir.resolve()
    store = ReviewStore(run_dir.parent)
    approved = store.approved_card_ids(run_dir)
    cards = json.loads((run_dir / "cards.json").read_text(encoding="utf-8"))
    validations = {
        item["card_id"]: item
        for item in json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
    }
    document = json.loads((run_dir / "document.json").read_text(encoding="utf-8"))
    spans = {item["span_id"]: item["text"] for item in document["spans"]}
    model = genanki.Model(
        _stable_id("anki-star-grounded-v1"),
        "Anki Star Grounded Card",
        fields=[
            {"name": "Front"},
            {"name": "Core"},
            {"name": "Analogy"},
            {"name": "Boundary"},
            {"name": "Source"},
            {"name": "Extra"},
        ],
        templates=[
            {
                "name": "Grounded Recall",
                "qfmt": '<div class="question">{{Front}}</div>',
                "afmt": '{{FrontSide}}<hr id="answer"><div class="core">{{Core}}</div>'
                '<div class="aux">{{Analogy}}</div><div class="aux">{{Boundary}}</div>'
                '<div class="source">{{Source}}</div><div class="meta">{{Extra}}</div>',
            }
        ],
        css=CARD_CSS,
    )
    deck = genanki.Deck(_stable_id(deck_name), deck_name)
    count = 0
    for card in cards:
        if card["card_id"] not in approved:
            continue
        evidence = "<br>".join(
            f'{html.escape(span_id)}: {html.escape(spans.get(span_id, ""))}'
            for span_id in card.get("source_span_ids", [])
        )
        check = validations[card["card_id"]]
        extra = (
            f'confidence/Q: {check["quality_score"]} | validation: {check["overall"]}'
            f' | spans: {", ".join(card.get("source_span_ids", []))}'
        )
        note = genanki.Note(
            model=model,
            fields=[
                html.escape(card["front"]),
                html.escape(card["back"]["core_answer"]),
                html.escape(card["back"].get("analogy", "")),
                html.escape(card["back"].get("boundary", "")),
                evidence,
                html.escape(extra),
            ],
            tags=[tag.replace(" ", "_") for tag in card.get("tags", [])],
        )
        deck.add_note(note)
        count += 1
    output_path.parent.mkdir(parents=True, exist_ok=True)
    genanki.Package(deck).write_to_file(str(output_path))
    return count

