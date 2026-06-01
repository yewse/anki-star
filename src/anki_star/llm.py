from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Protocol

from openai import APIStatusError, AsyncOpenAI
from pydantic import ValidationError

from .config import AppConfig
from .models import (
    APTCheck,
    BloomLevel,
    CandidateCard,
    CardBack,
    Concept,
    ExtractionMethod,
    KnowledgeAtom,
    KnowledgeType,
    ParsedDocument,
    ScanResult,
)
from .prompts import atomize_prompt, generate_prompt, scan_prompt, verify_prompt


class LLMGateway(Protocol):
    usage: list[dict[str, int | str]]
    local_cache_hits: int
    response_issues: list[dict[str, str]]

    async def scan(self, document: ParsedDocument) -> ScanResult: ...

    async def atomize(self, document: ParsedDocument, scan: ScanResult) -> list[KnowledgeAtom]: ...

    async def generate_cards(
        self, atoms: list[KnowledgeAtom], *, high_value: bool
    ) -> list[CandidateCard]: ...

    async def verify(
        self, cards: list[CandidateCard], atoms: list[KnowledgeAtom]
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]: ...


class DeepSeekGateway:
    def __init__(self, config: AppConfig):
        key = os.getenv(config.model.api_key_env)
        if not key:
            raise RuntimeError(f"Environment variable {config.model.api_key_env} is not configured.")
        self.config = config
        self.client = AsyncOpenAI(api_key=key, base_url=config.model.base_url)
        self.usage: list[dict[str, int | str]] = []
        self.local_cache_hits = 0
        self.response_issues: list[dict[str, str]] = []
        self.cache_dir = config.output.runs_dir.resolve().parent / "artifacts" / "model_cache"

    async def _json(self, *, prompt: str, model: str, temperature: float) -> dict[str, Any]:
        cache_path = self._cache_path(prompt, model, temperature)
        if cache_path.exists():
            self.local_cache_hits += 1
            return json.loads(cache_path.read_text(encoding="utf-8"))
        last_error: Exception | None = None
        for attempt in range(self.config.model.max_retries):
            try:
                response = await self.client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=temperature,
                    response_format={"type": "json_object"},
                    extra_body={"thinking": {"type": self.config.model.thinking_mode}},
                )
                usage = response.usage
                if usage:
                    extra = getattr(usage, "model_extra", {}) or {}
                    self.usage.append(
                        {
                            "model": model,
                            "prompt_tokens": usage.prompt_tokens,
                            "completion_tokens": usage.completion_tokens,
                            "prompt_cache_hit_tokens": extra.get("prompt_cache_hit_tokens", 0),
                            "prompt_cache_miss_tokens": extra.get("prompt_cache_miss_tokens", 0),
                        }
                    )
                result = json.loads(response.choices[0].message.content or "{}")
                self._write_cache(cache_path, result)
                return result
            except APIStatusError as error:
                if error.status_code == 402:
                    raise RuntimeError(
                        "DeepSeek API 余额不足，请充值后重新运行；已缓存的成功请求会自动复用。"
                    ) from error
                if error.status_code in {400, 401, 403, 404}:
                    raise RuntimeError(f"DeepSeek API 请求被拒绝（HTTP {error.status_code}）。") from error
                last_error = error
                if attempt + 1 < self.config.model.max_retries:
                    await asyncio.sleep(2**attempt)
            except Exception as error:
                last_error = error
                if attempt + 1 < self.config.model.max_retries:
                    await asyncio.sleep(2**attempt)
        raise RuntimeError(f"DeepSeek JSON call failed after retries: {last_error}") from last_error

    def _cache_path(self, prompt: str, model: str, temperature: float) -> Path:
        descriptor = json.dumps(
            {
                "base_url": self.config.model.base_url,
                "model": model,
                "temperature": temperature,
                "thinking_mode": self.config.model.thinking_mode,
                "prompt": prompt,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        key = hashlib.sha256(descriptor.encode("utf-8")).hexdigest()
        return self.cache_dir / model / f"{key}.json"

    @staticmethod
    def _write_cache(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)

    async def scan(self, document: ParsedDocument) -> ScanResult:
        output = await self._json(
            prompt=scan_prompt(document),
            model=self.config.model.flash_model,
            temperature=self.config.model.scan_temperature,
        )
        concepts = []
        for index, concept in enumerate(output.get("concepts", [])):
            try:
                concepts.append(Concept.model_validate(concept))
            except ValidationError as error:
                self._record_issue("scan", f"concepts[{index}]", error)
        payload = {
            **output,
            "pre_scan_summary": str(output.get("pre_scan_summary", "")),
            "concepts": concepts,
        }
        return ScanResult.model_validate(payload)

    async def atomize(self, document: ParsedDocument, scan: ScanResult) -> list[KnowledgeAtom]:
        output = await self._json(
            prompt=atomize_prompt(
                document,
                scan,
                min_length=self.config.atomization.min_atom_length,
                max_length=self.config.atomization.max_atom_length,
                max_atoms=self.config.atomization.max_atoms_per_chunk,
            ),
            model=self.config.model.pro_model,
            temperature=self.config.model.atomization_temperature,
        )
        atoms = []
        for index, atom in enumerate(output.get("atoms", [])):
            try:
                atoms.append(KnowledgeAtom.model_validate(atom))
            except ValidationError as error:
                self._record_issue("atomize", f"atoms[{index}]", error)
        return atoms

    async def generate_cards(
        self, atoms: list[KnowledgeAtom], *, high_value: bool
    ) -> list[CandidateCard]:
        model = self.config.model.pro_model if high_value else self.config.model.flash_model
        output = await self._json(
            prompt=generate_prompt(atoms, high_value=high_value),
            model=model,
            temperature=self.config.model.generation_temperature,
        )
        cards = []
        for index, card in enumerate(output.get("cards", [])):
            try:
                cards.append(CandidateCard.model_validate(card))
            except ValidationError as error:
                self._record_issue("generate_cards", f"cards[{index}]", error)
        return cards

    async def verify(
        self, cards: list[CandidateCard], atoms: list[KnowledgeAtom]
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        output = await self._json(
            prompt=verify_prompt(cards, atoms),
            model=self.config.model.flash_model,
            temperature=self.config.model.verification_temperature,
        )
        return output.get("validation_results", []), output.get("conflict_pairs", [])

    def _record_issue(self, stage: str, location: str, error: ValidationError) -> None:
        first = error.errors(include_url=False)[0]
        self.response_issues.append(
            {
                "stage": stage,
                "location": location,
                "message": str(first.get("msg", "Invalid model response item")),
            }
        )


class OfflineGateway:
    """Deterministic local substitute for development and end-to-end verification."""

    def __init__(self):
        self.usage: list[dict[str, int | str]] = []
        self.local_cache_hits = 0
        self.response_issues: list[dict[str, str]] = []

    async def scan(self, document: ParsedDocument) -> ScanResult:
        concepts = []
        for span in document.spans:
            if span.kind == "heading":
                concepts.append(
                    Concept(concept=span.text.lstrip("# ").strip(), span_ids=[span.span_id], importance="core")
                )
        if not concepts:
            first = document.spans[0]
            concepts.append(Concept(concept=document.title, span_ids=[first.span_id], importance="core"))
        return ScanResult(
            pre_scan_summary=f"离线模式扫描了《{document.title}》的 {len(document.spans)} 个可溯源文本块。",
            concepts=concepts,
            estimated_total_atoms=max(1, len(document.spans) - len(concepts)),
            estimated_total_cards=max(1, len(document.spans) - len(concepts)),
        )

    async def atomize(self, document: ParsedDocument, scan: ScanResult) -> list[KnowledgeAtom]:
        atoms = []
        for span in document.spans:
            if span.kind == "heading" or not span.text.strip():
                continue
            sentence = re.split(r"(?<=[。！？.!?])\s*", span.text.strip())[0].strip()
            if not sentence:
                continue
            content = sentence[:60]
            if "因为" in sentence or "因此" in sentence:
                kind = KnowledgeType.CAUSAL
            elif sentence.startswith(("若", "如果")) or "只发生" in sentence:
                kind = KnowledgeType.BOUNDARY
            else:
                kind = KnowledgeType.CONCEPT
            atoms.append(
                KnowledgeAtom(
                    id=f"atom_{len(atoms) + 1:04d}",
                    content=content,
                    type=kind,
                    bloom_level=BloomLevel.UNDERSTAND,
                    context_label=span.chapter or document.title,
                    source_quote=sentence,
                    claimed_span_id=span.span_id,
                    apt_self_check=APTCheck(),
                    confidence=0.9,
                    extraction_method=ExtractionMethod.DIRECT_QUOTE,
                )
            )
        return atoms

    async def generate_cards(
        self, atoms: list[KnowledgeAtom], *, high_value: bool
    ) -> list[CandidateCard]:
        cards = []
        for atom in atoms:
            template = "T2" if atom.type == KnowledgeType.CAUSAL else "T1"
            context = atom.context_label or "当前主题"
            if atom.type == KnowledgeType.CAUSAL and "因为" in atom.content:
                outcome = atom.content.split("因为", 1)[0].rstrip("，,。")
                front = f"为什么{outcome}？"
            elif atom.content.startswith("若仅有两次握手"):
                front = f"在{context}中，两次握手有何风险？"
            elif "只发生" in atom.content:
                front = f"在{context}中，握手的阶段边界是什么？"
            else:
                front = f"在{context}中，关键结论是什么？"
            cards.append(
                CandidateCard(
                    card_id=atom.id.replace("atom_", "card_"),
                    atom_id=atom.id,
                    template=template,
                    front=front[:25],
                    back=CardBack(
                        core_answer=atom.content,
                        analogy="教学辅助：把结论当作地图上的一个定位点。",
                        boundary="源文未说明额外边界。",
                    ),
                    tags=[atom.type.value, atom.bloom_level.value, "offline-preview"],
                    bloom_level=atom.bloom_level,
                    distractors=["该结论总是在相反条件下成立。", "该结论与原文所述机制无关。", "源文明确否定了该结论。"],
                    source_span_ids=atom.source_span_ids,
                )
            )
        return cards

    async def verify(
        self, cards: list[CandidateCard], atoms: list[KnowledgeAtom]
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        return (
            [
                {
                    "card_id": card.card_id,
                    "v1_atomicity": "pass",
                    "v2_discrimination": 0.9,
                    "v3_consistency": "pass",
                    "issues": [],
                }
                for card in cards
            ],
            [],
        )
