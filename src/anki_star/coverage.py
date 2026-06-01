from __future__ import annotations

from .models import Concept, CoverageReport, KnowledgeAtom, ParsedDocument


WEIGHTS = {"core": 3.0, "supporting": 2.0, "peripheral": 1.0}


def measure_coverage(
    document: ParsedDocument, concepts: list[Concept], atoms: list[KnowledgeAtom]
) -> CoverageReport:
    atom_text = " ".join(f"{atom.content} {atom.source_quote}" for atom in atoms)
    span_chapters = {span.span_id: span.chapter or "" for span in document.spans}
    atom_span_ids = {span_id for atom in atoms for span_id in atom.source_span_ids}
    atom_chapters = {
        span_chapters.get(span_id, "") for atom in atoms for span_id in atom.source_span_ids
    }
    covered = []
    for concept in concepts:
        directly_present = concept.concept.lower() in atom_text.lower()
        chapter_covered = concept.concept in atom_chapters
        source_covered = bool(atom_span_ids & set(concept.span_ids))
        if directly_present or chapter_covered or source_covered:
            covered.append(concept)
    total_weight = sum(WEIGHTS.get(concept.importance, 2.0) for concept in concepts) or 1.0
    covered_weight = sum(WEIGHTS.get(concept.importance, 2.0) for concept in covered)
    denominator = len(concepts) or 1
    return CoverageReport(
        concept_count=len(concepts),
        covered_count=len(covered),
        coverage_rate=round(len(covered) / denominator, 4),
        weighted_coverage=round(covered_weight / total_weight, 4),
        gaps=[concept.concept for concept in concepts if concept not in covered],
    )
