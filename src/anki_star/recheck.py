from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from .config import AppConfig
from .coverage import measure_coverage
from .grounding import SourceBinder
from .models import CandidateCard, KnowledgeAtom, ParsedDocument, PipelineResult, RunAudit, ScanResult, Tier
from .quality import QualityEngine
from .storage import persist_result


def recheck_run(run_dir: Path, config: AppConfig) -> PipelineResult:
    """Reapply local gates to an existing run without making model calls."""
    run_dir = run_dir.resolve()
    audit = RunAudit.model_validate_json((run_dir / "audit.json").read_text(encoding="utf-8"))
    document = ParsedDocument.model_validate_json((run_dir / "document.json").read_text(encoding="utf-8"))
    scan = ScanResult.model_validate_json((run_dir / "concept_index.json").read_text(encoding="utf-8"))
    atoms = [
        KnowledgeAtom.model_validate(item)
        for item in json.loads((run_dir / "atoms.json").read_text(encoding="utf-8"))
    ]
    cards = [
        CandidateCard.model_validate(item)
        for item in json.loads((run_dir / "cards.json").read_text(encoding="utf-8"))
    ]
    previous_validation = {
        item["card_id"]: item
        for item in json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
    }

    binder = SourceBinder(document)
    atoms = [binder.bind_atom(atom) for atom in atoms]
    eligible = {
        atom.id: atom
        for atom in atoms
        if atom.source_span_ids
        and atom.apt_self_check.score >= config.atomization.apt_min_pass
        and config.atomization.min_atom_length
        <= len(atom.content)
        <= config.atomization.max_atom_length
    }
    cards = [card for card in cards if card.atom_id in eligible]
    trusted_verifier = bool(audit.model_usage or audit.model_cache_hits)
    engine = QualityEngine(config, binder, trusted_verifier=trusted_verifier)
    validation = []
    for card in cards:
        previous = previous_validation.get(card.card_id, {})
        model_result = {
            "v1_atomicity": previous.get("v1_atomicity", "fail"),
            "v2_discrimination": previous.get("v2_discrimination", 0.0),
            "v3_consistency": previous.get("v3_consistency", "pass"),
        }
        validation.append(engine.assess(card, eligible[card.atom_id], model_result))

    audit = audit.model_copy(
        update={
            "run_id": f"run_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_rechecked",
            "created_at": datetime.now(UTC),
            "atoms_grounded": sum(bool(atom.source_span_ids) for atom in atoms),
            "atoms_eligible": len(eligible),
            "cards_generated": len(cards),
            "tiers": dict(Counter(result.overall.value for result in validation)),
            "coverage": measure_coverage(document, scan.concepts, [eligible[card.atom_id] for card in cards]),
            "rejection_log": [
                {
                    "card_id": result.card_id,
                    "rejection_reason": "; ".join(result.issues) or "质量阈值未通过",
                }
                for result in validation
                if result.overall == Tier.D
            ],
        }
    )
    result = PipelineResult(
        audit=audit,
        document=document,
        scan=scan,
        atoms=atoms,
        cards=cards,
        validation=validation,
    )
    result.run_dir = persist_result(result, config.output.runs_dir.resolve())
    _copy_reviews(run_dir, result.run_dir, set(card.card_id for card in cards))
    return result


def _copy_reviews(source_dir: Path, target_dir: Path, card_ids: set[str]) -> None:
    source_path = source_dir / "reviews.json"
    if not source_path.exists():
        return
    reviews = json.loads(source_path.read_text(encoding="utf-8"))
    kept = {card_id: review for card_id, review in reviews.items() if card_id in card_ids}
    (target_dir / "reviews.json").write_text(
        json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8"
    )
