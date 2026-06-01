from __future__ import annotations

import re

from .config import AppConfig
from .grounding import SourceBinder
from .models import (
    BloomLevel,
    CandidateCard,
    ExtractionMethod,
    KnowledgeAtom,
    Tier,
    VerificationResult,
)


BLOOM_VALUE = {
    BloomLevel.REMEMBER: 0.4,
    BloomLevel.UNDERSTAND: 0.8,
    BloomLevel.APPLY: 0.9,
    BloomLevel.ANALYZE: 1.0,
    BloomLevel.EVALUATE: 1.0,
    BloomLevel.CREATE: 0.9,
}


class QualityEngine:
    def __init__(self, config: AppConfig, binder: SourceBinder, *, trusted_verifier: bool):
        self.config = config
        self.binder = binder
        self.trusted_verifier = trusted_verifier

    def assess(
        self, card: CandidateCard, atom: KnowledgeAtom, model_result: dict[str, object] | None
    ) -> VerificationResult:
        raw = model_result or {}
        issues = list(raw.get("issues", []))
        front_ok = len(card.front) <= self.config.card_generation.max_front_length
        back_ok = len(card.back.core_answer) <= self.config.card_generation.max_back_core_length
        atom_length_ok = (
            self.config.atomization.min_atom_length
            <= len(atom.content)
            <= self.config.atomization.max_atom_length
        )
        bad_question = bool(re.search(r"是否|对不对|有哪些.*以及|列出", card.front))
        local_atomicity = (
            atom.apt_self_check.score >= self.config.atomization.apt_min_pass and atom_length_ok
        )
        v1 = "pass" if front_ok and back_ok and not bad_question and local_atomicity else "fail"
        if raw.get("v1_atomicity") == "fail":
            v1 = "fail"
        if not front_ok:
            issues.append("正面超过字数限制")
        if not back_ok:
            issues.append("核心答案超过字数限制")
        if not atom_length_ok:
            issues.append(
                f"原子命题长度不在 {self.config.atomization.min_atom_length}-"
                f"{self.config.atomization.max_atom_length} 字范围内"
            )
        if bad_question:
            issues.append("正面触发反模式规则")
        if not local_atomicity:
            issues.append("APT 低于生成阈值")

        groundedness = self.binder.groundedness(card.back.core_answer, atom)
        if not atom.source_span_ids:
            groundedness = 0.0
            issues.append("原子没有可验证的源文锚点")
        if groundedness < self.config.quality.groundedness_min:
            issues.append("核心答案的溯源覆盖率不足")

        v2 = float(raw.get("v2_discrimination", 0.0))
        if len(card.distractors) != 3:
            v2 = min(v2, 0.4)
            issues.append("干扰项数量不是 3")
        v3 = str(raw.get("v3_consistency", "pass"))
        if v2 < 0.85:
            issues.append("区分度验证低于发布标准")
        if v3 == "conflict":
            issues.append("一致性验证发现冲突")
        if atom.extraction_method in {ExtractionMethod.SYNTHESIS, ExtractionMethod.INFERENCE}:
            issues.append("综合或推断内容需要人工复核")
        clarity = 1.0 if front_ok and back_ok and not bad_question else 0.3
        quality = round(
            0.30 * groundedness
            + 0.25 * (atom.apt_self_check.score / 5)
            + 0.20 * v2
            + 0.15 * BLOOM_VALUE[card.bloom_level]
            + 0.10 * clarity,
            4,
        )
        tier = self._tier(quality, v1, v2, v3, groundedness, atom)
        if not self.trusted_verifier and tier == Tier.A:
            tier = Tier.B
            issues.append("离线预览未执行真实模型三重验证，需人工确认")
        return VerificationResult(
            card_id=card.card_id,
            v1_atomicity=v1,
            v2_discrimination=v2,
            v3_consistency=v3,
            groundedness=groundedness,
            quality_score=quality,
            overall=tier,
            issues=list(dict.fromkeys(issues)),
        )

    def _tier(
        self,
        score: float,
        v1: str,
        v2: float,
        v3: str,
        groundedness: float,
        atom: KnowledgeAtom,
    ) -> Tier:
        thresholds = self.config.quality
        if not atom.source_span_ids or score < thresholds.tier_c_threshold or v1 == "fail":
            return Tier.D
        if atom.extraction_method == ExtractionMethod.INFERENCE:
            return Tier.C
        if v3 == "conflict" or groundedness < thresholds.groundedness_min or v2 < 0.85:
            return Tier.C
        if atom.extraction_method == ExtractionMethod.SYNTHESIS:
            return Tier.C
        if score >= thresholds.tier_a_threshold:
            return Tier.A
        if score >= thresholds.tier_b_threshold:
            return Tier.B
        return Tier.C
