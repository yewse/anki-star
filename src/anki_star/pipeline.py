from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable, Iterable, TypeVar

from .config import AppConfig
from .coverage import measure_coverage
from .grounding import SourceBinder
from .llm import LLMGateway, OfflineGateway
from .models import (
    CandidateCard,
    Concept,
    KnowledgeAtom,
    ParsedDocument,
    PipelineResult,
    RunAudit,
    ScanResult,
    Tier,
)
from .parser import DocumentParser
from .quality import QualityEngine
from .storage import persist_result
from .token_budget import DocumentRouter


T = TypeVar("T")


def _batches(items: list[T], size: int) -> Iterable[list[T]]:
    for index in range(0, len(items), size):
        yield items[index : index + size]


class GenerationPipeline:
    def __init__(
        self, config: AppConfig, gateway: LLMGateway, progress: Callable[[str], None] | None = None
    ):
        self.config = config
        self.gateway = gateway
        self.parser = DocumentParser()
        self.progress = progress

    async def run(self, source_path: Path) -> PipelineResult:
        document = self.parser.parse(source_path)
        mode, token_estimate, volumes = DocumentRouter(self.config.source).route(document)
        self._notify(f"文档解析完成，准备分析 {len(volumes)} 个内容块。")
        run_id = f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        audit = RunAudit(
            run_id=run_id,
            source_file=document.filename,
            source_hash=f"sha256:{document.sha256}",
            analysis_mode=mode,
            token_estimate=token_estimate,
            total_spans=len(document.spans),
            analysis_volumes=len(volumes),
        )

        volumes, scans, extracted, refined_volumes, saturated_volumes = await self._extract_atoms(
            volumes
        )
        audit.analysis_volumes = len(volumes)
        audit.refined_volumes = refined_volumes
        audit.saturated_volumes = saturated_volumes
        scan = self._merge_scans(scans)
        binder = SourceBinder(document)
        atoms = self._deduplicate(
            self._namespace_atoms(
                [[binder.bind_atom(atom) for atom in group] for group in extracted]
            )
        )
        audit.atoms_extracted = len(atoms)
        audit.atoms_grounded = sum(bool(atom.source_span_ids) for atom in atoms)

        eligible = [
            atom
            for atom in atoms
            if atom.source_span_ids
            and atom.apt_self_check.score >= self.config.atomization.apt_min_pass
            and self.config.atomization.min_atom_length
            <= len(atom.content)
            <= self.config.atomization.max_atom_length
        ]
        audit.atoms_eligible = len(eligible)
        self._notify(
            f"知识抽取完成：{len(atoms)} 个原子，{len(eligible)} 个可生成卡片，正在制卡。"
        )
        high = [atom for atom in eligible if atom.type.value in self.config.card_generation.pro_types]
        standard = [atom for atom in eligible if atom not in high]
        generation_tasks = [
            lambda batch=batch: self.gateway.generate_cards(batch, high_value=True)
            for batch in _batches(high, self.config.card_generation.pro_batch_size)
        ] + [
            lambda batch=batch: self.gateway.generate_cards(batch, high_value=False)
            for batch in _batches(standard, self.config.card_generation.flash_batch_size)
        ]
        generated = await self._gather_limited(generation_tasks) if generation_tasks else []
        cards = [card for group in generated for card in group]
        atom_by_id = {atom.id: atom for atom in atoms}
        cards = [
            self._force_source_binding(card, atom_by_id, f"card_{index:05d}")
            for index, card in enumerate(cards, 1)
            if card.atom_id in atom_by_id
        ]
        audit.cards_generated = len(cards)

        self._notify(f"已生成 {len(cards)} 张候选卡片，正在执行质量验证。")
        verification = (
            await self._gather_limited(
                [
                    lambda batch=batch: self.gateway.verify(
                        batch, [atom_by_id[card.atom_id] for card in batch]
                    )
                    for batch in _batches(cards, self.config.card_generation.flash_batch_size)
                ]
            )
            if cards
            else []
        )
        model_checks = [check for result, _conflicts in verification for check in result]
        conflicts = [
            conflict for _result, batch_conflicts in verification for conflict in batch_conflicts
        ]
        checks_by_id = {str(item.get("card_id")): item for item in model_checks}
        engine = QualityEngine(
            self.config, binder, trusted_verifier=not isinstance(self.gateway, OfflineGateway)
        )
        validation = [
            engine.assess(card, atom_by_id[card.atom_id], checks_by_id.get(card.card_id))
            for card in cards
        ]
        audit.tiers = dict(Counter(result.overall.value for result in validation))
        audit.coverage = measure_coverage(
            document, scan.concepts, [atom_by_id[card.atom_id] for card in cards]
        )
        audit.model_usage = self.gateway.usage
        audit.model_cache_hits = self.gateway.local_cache_hits
        audit.response_issues = self.gateway.response_issues
        audit.conflict_log = conflicts
        audit.rejection_log = [
            {
                "card_id": result.card_id,
                "rejection_reason": "; ".join(result.issues) or "质量阈值未通过",
            }
            for result in validation
            if result.overall == Tier.D
        ]
        result = PipelineResult(
            audit=audit,
            document=document,
            scan=scan,
            atoms=atoms,
            cards=cards,
            validation=validation,
        )
        result.run_dir = persist_result(result, self.config.output.runs_dir.resolve())
        self._notify(f"处理完成：{len(cards)} 张候选卡片已保存。")
        return result

    async def _extract_atoms(
        self, initial_volumes: list[ParsedDocument]
    ) -> tuple[list[ParsedDocument], list[ScanResult], list[list[KnowledgeAtom]], int, int]:
        completed: list[tuple[ParsedDocument, ScanResult, list[KnowledgeAtom]]] = []
        pending = initial_volumes
        refined_volumes = 0
        rounds = 0
        while pending:
            self._notify(f"正在执行第 {rounds + 1} 轮扫描与原子化：{len(pending)} 个内容块。")
            scans = await self._gather_limited(
                [lambda volume=volume: self.gateway.scan(volume) for volume in pending]
            )
            extracted = await self._gather_limited(
                [
                    lambda volume=volume, partial_scan=partial_scan: self.gateway.atomize(
                        volume, partial_scan
                    )
                    for volume, partial_scan in zip(pending, scans)
                ]
            )
            next_pending = []
            for volume, scan, atoms in zip(pending, scans, extracted):
                saturated = len(atoms) >= self.config.atomization.max_atoms_per_chunk
                can_refine = (
                    saturated
                    and rounds < self.config.atomization.max_refinement_rounds
                    and len(volume.spans) > 1
                )
                if can_refine:
                    next_pending.extend(self._split_volume(volume))
                    refined_volumes += 1
                else:
                    completed.append((volume, scan, atoms))
            pending = next_pending
            rounds += 1
        final_volumes = [volume for volume, _scan, _atoms in completed]
        final_scans = [scan for _volume, scan, _atoms in completed]
        final_atoms = [atoms for _volume, _scan, atoms in completed]
        saturated_volumes = sum(
            len(atoms) >= self.config.atomization.max_atoms_per_chunk for atoms in final_atoms
        )
        return final_volumes, final_scans, final_atoms, refined_volumes, saturated_volumes

    def _notify(self, message: str) -> None:
        if self.progress:
            self.progress(message)

    @staticmethod
    def _split_volume(volume: ParsedDocument) -> list[ParsedDocument]:
        midpoint = max(1, len(volume.spans) // 2)
        first = volume.model_copy(
            update={
                "title": f"{volume.title} / part 1",
                "spans": volume.spans[:midpoint],
                "metadata": {**volume.metadata, "refined": "1"},
            }
        )
        second = volume.model_copy(
            update={
                "title": f"{volume.title} / part 2",
                "spans": volume.spans[midpoint:],
                "metadata": {**volume.metadata, "refined": "1"},
            }
        )
        return [first, second]

    async def _gather_limited(self, calls: list[Callable[[], Awaitable[T]]]) -> list[T]:
        semaphore = asyncio.Semaphore(max(1, self.config.model.max_concurrency))

        async def run(call: Callable[[], Awaitable[T]]) -> T:
            async with semaphore:
                return await call()

        return await asyncio.gather(*(run(call) for call in calls))

    @staticmethod
    def _merge_scans(scans: list[ScanResult]) -> ScanResult:
        concepts: dict[str, Concept] = {}
        for scan in scans:
            for concept in scan.concepts:
                key = concept.concept.casefold()
                if key not in concepts:
                    concepts[key] = concept.model_copy(deep=True)
                else:
                    concepts[key].span_ids = list(
                        dict.fromkeys(concepts[key].span_ids + concept.span_ids)
                    )
        return ScanResult(
            pre_scan_summary="\n".join(scan.pre_scan_summary for scan in scans),
            concepts=list(concepts.values()),
            cross_chapter_relations=[
                relation for scan in scans for relation in scan.cross_chapter_relations
            ],
            estimated_total_atoms=sum(scan.estimated_total_atoms for scan in scans),
            estimated_total_cards=sum(scan.estimated_total_cards for scan in scans),
        )

    @staticmethod
    def _deduplicate(atoms: list[KnowledgeAtom]) -> list[KnowledgeAtom]:
        unique: dict[str, KnowledgeAtom] = {}
        for atom in atoms:
            key = "".join(atom.content.split()).casefold()
            if key not in unique:
                unique[key] = atom
            else:
                unique[key].source_span_ids = list(
                    dict.fromkeys(unique[key].source_span_ids + atom.source_span_ids)
                )
        return list(unique.values())

    @staticmethod
    def _namespace_atoms(groups: list[list[KnowledgeAtom]]) -> list[KnowledgeAtom]:
        atoms = []
        for volume, group in enumerate(groups, 1):
            for position, atom in enumerate(group, 1):
                atom.id = f"atom_v{volume:03d}_{position:04d}"
                atoms.append(atom)
        return atoms

    @staticmethod
    def _force_source_binding(
        card: CandidateCard, atom_by_id: dict[str, KnowledgeAtom], card_id: str
    ) -> CandidateCard:
        atom = atom_by_id[card.atom_id]
        card.card_id = card_id
        card.source_span_ids = atom.source_span_ids
        card.bloom_level = atom.bloom_level
        return card
