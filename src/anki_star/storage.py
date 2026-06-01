from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from .models import PipelineResult, Tier


def write_model(path: Path, value: BaseModel | list[BaseModel] | list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(value, BaseModel):
        payload = value.model_dump(mode="json")
    else:
        payload = [
            item.model_dump(mode="json") if isinstance(item, BaseModel) else item for item in value
        ]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def persist_result(result: PipelineResult, output_dir: Path) -> Path:
    run_dir = output_dir / result.audit.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    write_model(run_dir / "audit.json", result.audit)
    write_model(run_dir / "document.json", result.document)
    write_model(run_dir / "concept_index.json", result.scan)
    write_model(run_dir / "atoms.json", result.atoms)
    write_model(run_dir / "cards.json", result.cards)
    write_model(run_dir / "validation.json", result.validation)
    (run_dir / "reviews.json").write_text("{}", encoding="utf-8")
    events = [
        {
            "event": "source_parsed",
            "run_id": result.audit.run_id,
            "source_hash": result.audit.source_hash,
            "spans": result.audit.total_spans,
            "analysis_mode": result.audit.analysis_mode,
        },
        {
            "event": "atoms_grounded",
            "run_id": result.audit.run_id,
            "extracted": result.audit.atoms_extracted,
            "grounded": result.audit.atoms_grounded,
        },
        {
            "event": "cards_validated",
            "run_id": result.audit.run_id,
            "generated": result.audit.cards_generated,
            "tiers": result.audit.tiers,
            "rejected": sum(item.overall == Tier.D for item in result.validation),
        },
        {
            "event": "coverage_measured",
            "run_id": result.audit.run_id,
            "coverage": result.audit.coverage.model_dump(mode="json") if result.audit.coverage else {},
        },
    ]
    with (run_dir / "audit.jsonl").open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    return run_dir
