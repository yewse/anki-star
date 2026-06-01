from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path


class ReviewStore:
    def __init__(self, runs_dir: Path):
        self.runs_dir = runs_dir.resolve()

    def list_runs(self) -> list[dict[str, object]]:
        if not self.runs_dir.exists():
            return []
        result = []
        for audit_file in sorted(self.runs_dir.glob("run_*/audit.json"), reverse=True):
            result.append(json.loads(audit_file.read_text(encoding="utf-8")))
        return result

    def cards(self, run_id: str) -> list[dict[str, object]]:
        run_dir = self._run_dir(run_id)
        cards = self._load(run_dir / "cards.json")
        validations = {row["card_id"]: row for row in self._load(run_dir / "validation.json")}
        reviews = self._load(run_dir / "reviews.json")
        document = self._load(run_dir / "document.json")
        spans = {span["span_id"]: span["text"] for span in document["spans"]}
        for card in cards:
            card["validation"] = validations.get(card["card_id"], {})
            card["review"] = reviews.get(card["card_id"])
            card["source_quotes"] = [
                {"span_id": span_id, "text": spans.get(span_id, "")}
                for span_id in card.get("source_span_ids", [])
            ]
        return cards

    def decide(self, run_id: str, card_id: str, decision: str, note: str = "") -> dict[str, str]:
        if decision not in {"accepted", "rejected", "edited"}:
            raise ValueError("Decision must be accepted, rejected, or edited.")
        run_dir = self._run_dir(run_id)
        known_ids = {card["card_id"] for card in self._load(run_dir / "cards.json")}
        if card_id not in known_ids:
            raise KeyError(card_id)
        reviews = self._load(run_dir / "reviews.json")
        reviews[card_id] = {
            "decision": decision,
            "note": note,
            "reviewed_at": datetime.now(UTC).isoformat(),
        }
        (run_dir / "reviews.json").write_text(
            json.dumps(reviews, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return reviews[card_id]

    def approved_card_ids(self, run_dir: Path) -> set[str]:
        validation = self._load(run_dir / "validation.json")
        reviews = self._load(run_dir / "reviews.json")
        approved = {item["card_id"] for item in validation if item["overall"] == "tier_a"}
        approved.update(card_id for card_id, item in reviews.items() if item["decision"] == "accepted")
        approved.difference_update(
            card_id for card_id, item in reviews.items() if item["decision"] == "rejected"
        )
        return approved

    def _run_dir(self, run_id: str) -> Path:
        run_dir = (self.runs_dir / run_id).resolve()
        if run_dir.parent != self.runs_dir or not run_dir.exists():
            raise FileNotFoundError(run_id)
        return run_dir

    @staticmethod
    def _load(path: Path) -> dict | list:
        return json.loads(path.read_text(encoding="utf-8"))

