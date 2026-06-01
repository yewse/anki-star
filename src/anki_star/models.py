from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field, computed_field, field_validator


class KnowledgeType(StrEnum):
    CONCEPT = "概念定义"
    CAUSAL = "因果关系"
    PROCEDURE = "程序步骤"
    CONDITION = "条件适用"
    COMPARISON = "比较对比"
    MISCONCEPTION = "误解纠正"
    BOUNDARY = "边界条件"
    DECISION = "决策规则"
    DEBUGGING = "调试知识"

    @classmethod
    def normalize(cls, value: object) -> object:
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            return value
        cleaned = value.strip()
        aliases = {
            "概念": cls.CONCEPT,
            "定义": cls.CONCEPT,
            "事实知识": cls.CONCEPT,
            "事实性知识": cls.CONCEPT,
            "陈述性知识": cls.CONCEPT,
            "知识点": cls.CONCEPT,
            "能力要求": cls.CONCEPT,
            "技能方法": cls.PROCEDURE,
            "方法步骤": cls.PROCEDURE,
            "操作步骤": cls.PROCEDURE,
            "流程步骤": cls.PROCEDURE,
            "因果": cls.CAUSAL,
            "原因结果": cls.CAUSAL,
            "适用条件": cls.CONDITION,
            "前提条件": cls.CONDITION,
            "区别比较": cls.COMPARISON,
            "常见误解": cls.MISCONCEPTION,
            "限制条件": cls.BOUNDARY,
            "选择规则": cls.DECISION,
            "故障排查": cls.DEBUGGING,
        }
        return aliases.get(cleaned, cleaned if cleaned in cls._value2member_map_ else cls.CONCEPT)


class BloomLevel(StrEnum):
    REMEMBER = "记忆"
    UNDERSTAND = "理解"
    APPLY = "应用"
    ANALYZE = "分析"
    EVALUATE = "评估"
    CREATE = "创造"

    @classmethod
    def normalize(cls, value: object) -> object:
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            return value
        cleaned = value.strip()
        aliases = {
            "识记": cls.REMEMBER,
            "记住": cls.REMEMBER,
            "领会": cls.UNDERSTAND,
            "掌握": cls.UNDERSTAND,
            "运用": cls.APPLY,
            "实践": cls.APPLY,
            "解析": cls.ANALYZE,
            "评价": cls.EVALUATE,
            "判断": cls.EVALUATE,
            "综合": cls.CREATE,
            "设计": cls.CREATE,
        }
        return aliases.get(cleaned, cleaned if cleaned in cls._value2member_map_ else cls.UNDERSTAND)


class ExtractionMethod(StrEnum):
    DIRECT_QUOTE = "direct_quote"
    PARAPHRASE = "paraphrase"
    SYNTHESIS = "synthesis"
    INFERENCE = "inference"

    @classmethod
    def normalize(cls, value: object) -> object:
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            return value
        cleaned = value.strip().lower()
        aliases = {
            "直接提取": cls.DIRECT_QUOTE,
            "直接引用": cls.DIRECT_QUOTE,
            "原文引用": cls.DIRECT_QUOTE,
            "直接摘录": cls.DIRECT_QUOTE,
            "direct_extract": cls.DIRECT_QUOTE,
            "direct extraction": cls.DIRECT_QUOTE,
            "改写": cls.PARAPHRASE,
            "转述": cls.PARAPHRASE,
            "释义": cls.PARAPHRASE,
            "综合": cls.SYNTHESIS,
            "归纳": cls.SYNTHESIS,
            "推断": cls.INFERENCE,
            "推理": cls.INFERENCE,
        }
        return aliases.get(cleaned, cleaned if cleaned in cls._value2member_map_ else cls.PARAPHRASE)


class Tier(StrEnum):
    A = "tier_a"
    B = "tier_b"
    C = "tier_c"
    D = "tier_d"


class SourceSpan(BaseModel):
    span_id: str
    ordinal: int
    text: str
    kind: str = "paragraph"
    chapter: str | None = None
    page: int | None = None
    start_line: int
    end_line: int


class ParsedDocument(BaseModel):
    source_path: Path
    filename: str
    sha256: str
    title: str
    format: str
    spans: list[SourceSpan]
    metadata: dict[str, str] = Field(default_factory=dict)

    @computed_field
    @property
    def anchored_text(self) -> str:
        blocks = []
        for span in self.spans:
            blocks.append(f'<ANCHOR id="{span.span_id}" kind="{span.kind}">\n{span.text}')
        return "\n\n".join(blocks)


class Concept(BaseModel):
    concept: str
    span_ids: list[str] = Field(default_factory=list)
    importance: str = "supporting"
    knowledge_type: KnowledgeType = KnowledgeType.CONCEPT

    @field_validator("knowledge_type", mode="before")
    @classmethod
    def normalize_knowledge_type(cls, value: object) -> object:
        return KnowledgeType.normalize(value)


class ScanResult(BaseModel):
    pre_scan_summary: str
    concepts: list[Concept] = Field(default_factory=list)
    cross_chapter_relations: list[dict[str, str]] = Field(default_factory=list)
    estimated_total_atoms: int = 0
    estimated_total_cards: int = 0

    @field_validator("cross_chapter_relations", mode="before")
    @classmethod
    def normalize_cross_chapter_relations(cls, value: object) -> object:
        if not isinstance(value, list):
            return []
        normalized = []
        for relation in value:
            if isinstance(relation, dict):
                normalized.append({str(key): str(item) for key, item in relation.items()})
            elif isinstance(relation, str) and relation.strip():
                normalized.append({"description": relation.strip()})
        return normalized


class APTCheck(BaseModel):
    apt1_single_assertion: bool = True
    apt2_independently_testable: bool = True
    apt3_minimal_context: bool = True
    apt4_source_traceable: bool = False
    apt5_cognitive_value: bool = True

    @computed_field
    @property
    def score(self) -> int:
        return sum(
            (
                self.apt1_single_assertion,
                self.apt2_independently_testable,
                self.apt3_minimal_context,
                self.apt4_source_traceable,
                self.apt5_cognitive_value,
            )
        )


class KnowledgeAtom(BaseModel):
    id: str
    content: str = Field(max_length=200)
    type: KnowledgeType
    bloom_level: BloomLevel = BloomLevel.UNDERSTAND
    context_label: str = ""
    source_quote: str
    claimed_span_id: str | None = None
    source_span_ids: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    apt_self_check: APTCheck = Field(default_factory=APTCheck)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    extraction_method: ExtractionMethod = ExtractionMethod.PARAPHRASE
    requires_reconciliation: bool = False
    grounding_issues: list[str] = Field(default_factory=list)

    @field_validator("type", mode="before")
    @classmethod
    def normalize_type(cls, value: object) -> object:
        return KnowledgeType.normalize(value)

    @field_validator("bloom_level", mode="before")
    @classmethod
    def normalize_bloom_level(cls, value: object) -> object:
        return BloomLevel.normalize(value)

    @field_validator("apt_self_check", mode="before")
    @classmethod
    def normalize_apt_check(cls, value: object) -> object:
        if isinstance(value, (APTCheck, dict)):
            return value
        return {}

    @field_validator("extraction_method", mode="before")
    @classmethod
    def normalize_extraction_method(cls, value: object) -> object:
        return ExtractionMethod.normalize(value)


class CardBack(BaseModel):
    core_answer: str
    analogy: str = ""
    boundary: str = ""
    extended: str = ""
    analogy_provenance: str = "pedagogical_aid_not_source_claim"


class CandidateCard(BaseModel):
    card_id: str
    atom_id: str
    template: str
    front: str
    back: CardBack
    tags: list[str] = Field(default_factory=list)
    difficulty: int = Field(default=3, ge=1, le=5)
    bloom_level: BloomLevel = BloomLevel.UNDERSTAND
    distractors: list[str] = Field(default_factory=list)
    source_span_ids: list[str] = Field(default_factory=list)

    @field_validator("bloom_level", mode="before")
    @classmethod
    def normalize_bloom_level(cls, value: object) -> object:
        return BloomLevel.normalize(value)


class VerificationResult(BaseModel):
    card_id: str
    v1_atomicity: str = "fail"
    v2_discrimination: float = Field(default=0.0, ge=0.0, le=1.0)
    v3_consistency: str = "pass"
    groundedness: float = Field(default=0.0, ge=0.0, le=1.0)
    quality_score: float = Field(default=0.0, ge=0.0, le=1.0)
    overall: Tier = Tier.D
    issues: list[str] = Field(default_factory=list)


class CoverageReport(BaseModel):
    concept_count: int
    covered_count: int
    coverage_rate: float
    weighted_coverage: float
    gaps: list[str] = Field(default_factory=list)


class RunAudit(BaseModel):
    run_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source_file: str
    source_hash: str
    analysis_mode: str
    token_estimate: int
    total_spans: int
    analysis_volumes: int = 1
    refined_volumes: int = 0
    saturated_volumes: int = 0
    atoms_extracted: int = 0
    atoms_grounded: int = 0
    atoms_eligible: int = 0
    cards_generated: int = 0
    tiers: dict[str, int] = Field(default_factory=dict)
    coverage: CoverageReport | None = None
    model_usage: list[dict[str, int | str]] = Field(default_factory=list)
    model_cache_hits: int = 0
    response_issues: list[dict[str, str]] = Field(default_factory=list)
    rejection_log: list[dict[str, str]] = Field(default_factory=list)
    conflict_log: list[dict[str, str]] = Field(default_factory=list)


class PipelineResult(BaseModel):
    audit: RunAudit
    document: ParsedDocument
    scan: ScanResult
    atoms: list[KnowledgeAtom]
    cards: list[CandidateCard]
    validation: list[VerificationResult]
    run_dir: Path | None = None
