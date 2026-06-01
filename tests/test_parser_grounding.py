from pathlib import Path

from anki_star.coverage import measure_coverage
from anki_star.grounding import SourceBinder
from anki_star.models import Concept, KnowledgeAtom, KnowledgeType
from anki_star.parser import DocumentParser


def test_markdown_spans_and_verbatim_grounding(tmp_path: Path) -> None:
    source = tmp_path / "lesson.md"
    source.write_text("# 标题\n\n梯度下降通过梯度方向调整参数。\n", encoding="utf-8")
    document = DocumentParser().parse(source)
    atom = KnowledgeAtom(
        id="atom_1",
        content="梯度下降通过梯度方向调整参数。",
        type=KnowledgeType.CONCEPT,
        source_quote="梯度下降通过梯度方向调整参数。",
    )

    bound = SourceBinder(document).bind_atom(atom)

    assert document.sha256
    assert len(document.spans) == 2
    assert bound.source_span_ids == ["lesson.md:L0003-L0003"]
    assert bound.apt_self_check.apt4_source_traceable is True


def test_unverifiable_quote_is_downgraded(tmp_path: Path) -> None:
    source = tmp_path / "lesson.txt"
    source.write_text("原文只说明事实 A。", encoding="utf-8")
    document = DocumentParser().parse(source)
    atom = KnowledgeAtom(
        id="atom_1",
        content="事实 B。",
        type=KnowledgeType.CONCEPT,
        source_quote="事实 B。",
        confidence=0.95,
    )

    bound = SourceBinder(document).bind_atom(atom)

    assert not bound.source_span_ids
    assert bound.confidence == 0.54
    assert bound.apt_self_check.apt4_source_traceable is False


def test_quote_across_multiple_contiguous_spans_is_grounded(tmp_path: Path) -> None:
    source = tmp_path / "lesson.md"
    source.write_text(
        "# 标题\n\n天体在运动。\n\n相互吸引。\n\n形成天体系统。\n",
        encoding="utf-8",
    )
    document = DocumentParser().parse(source)
    atom = KnowledgeAtom(
        id="atom_multi",
        content="天体形成系统。",
        type=KnowledgeType.CONCEPT,
        source_quote="天体在运动。相互吸引。形成天体系统。",
    )

    bound = SourceBinder(document).bind_atom(atom)

    assert bound.source_span_ids == [
        "lesson.md:L0003-L0003",
        "lesson.md:L0005-L0005",
        "lesson.md:L0007-L0007",
    ]
    assert bound.apt_self_check.apt4_source_traceable is True


def test_coverage_counts_concept_with_grounded_evidence_span(tmp_path: Path) -> None:
    source = tmp_path / "lesson.txt"
    source.write_text("水循环持续更新陆地水资源。", encoding="utf-8")
    document = DocumentParser().parse(source)
    atom = SourceBinder(document).bind_atom(
        KnowledgeAtom(
            id="atom_evidence",
            content="陆地水资源可以得到更新。",
            type=KnowledgeType.CAUSAL,
            source_quote="水循环持续更新陆地水资源。",
        )
    )
    concept = Concept(concept="水循环的地理意义", span_ids=atom.source_span_ids)

    coverage = measure_coverage(document, [concept], [atom])

    assert coverage.covered_count == 1
    assert coverage.coverage_rate == 1.0
