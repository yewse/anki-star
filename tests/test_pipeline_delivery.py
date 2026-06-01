from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from anki_star.api import create_app
from anki_star.config import AppConfig
from anki_star.export import export_apkg
from anki_star.gui import DesktopController, summarize_cards
from anki_star.llm import DeepSeekGateway, OfflineGateway
from anki_star.models import (
    APTCheck,
    BloomLevel,
    CandidateCard,
    CardBack,
    ExtractionMethod,
    KnowledgeAtom,
    KnowledgeType,
    ScanResult,
)
from anki_star.pipeline import GenerationPipeline
from anki_star.quality import QualityEngine
from anki_star.recheck import recheck_run
from anki_star.grounding import SourceBinder
from anki_star.parser import DocumentParser


async def test_offline_pipeline_requires_review_before_export(tmp_path: Path) -> None:
    source = tmp_path / "tcp.md"
    source.write_text(
        "# TCP\n\nTCP 使用三次握手，因为通信双方都需要确认收发能力。\n\n"
        "握手只发生在连接建立阶段。\n",
        encoding="utf-8",
    )
    config = AppConfig()
    config.output.runs_dir = tmp_path / "runs"

    result = await GenerationPipeline(config, OfflineGateway()).run(source)

    assert result.audit.cards_generated == 2
    assert result.audit.tiers == {"tier_b": 2}
    assert (result.run_dir / "audit.jsonl").read_text(encoding="utf-8").count("\n") == 4
    before = tmp_path / "before.apkg"
    assert export_apkg(result.run_dir, before, "Test") == 0

    client = TestClient(create_app(config.output.runs_dir))
    response = client.get(f"/api/runs/{result.audit.run_id}/cards")
    assert response.status_code == 200
    assert response.json()[0]["source_quotes"]

    card_id = result.cards[0].card_id
    accepted = client.post(
        f"/api/runs/{result.audit.run_id}/cards/{card_id}/decision",
        json={"decision": "accepted"},
    )
    assert accepted.status_code == 200
    after = tmp_path / "after.apkg"
    assert export_apkg(result.run_dir, after, "Test") == 1
    assert after.exists()


async def test_long_document_is_chunked_with_unique_atom_and_card_ids(tmp_path: Path) -> None:
    source = tmp_path / "book.md"
    paragraphs = [f"第{i}节介绍可验证的知识内容，因为需要形成学习卡片。" for i in range(1, 9)]
    source.write_text("# 教材\n\n" + "\n\n".join(paragraphs), encoding="utf-8")
    config = AppConfig()
    config.source.analysis_chunk_input_limit = 80
    config.output.runs_dir = tmp_path / "runs"

    result = await GenerationPipeline(config, OfflineGateway()).run(source)

    assert result.audit.analysis_mode == "analysis_volumes"
    assert result.audit.analysis_volumes > 1
    assert result.audit.cards_generated == 8
    assert len({atom.id for atom in result.atoms}) == len(result.atoms)
    assert len({card.card_id for card in result.cards}) == len(result.cards)
    assert all(card.atom_id in {atom.id for atom in result.atoms} for card in result.cards)


class UnsupportedAtomGateway(OfflineGateway):
    async def atomize(self, document, scan):
        return [
            KnowledgeAtom(
                id="ungrounded",
                content="该结论没有直接证据。",
                type=KnowledgeType.CONCEPT,
                source_quote="源文并不存在的逐字引用。",
            ),
            KnowledgeAtom(
                id="long",
                content="可定位但过长的原子命题" * 8,
                type=KnowledgeType.CONCEPT,
                source_quote=document.spans[-1].text,
            ),
        ]


class InvalidItemGateway(DeepSeekGateway):
    def __init__(self):
        self.config = AppConfig()
        self.usage = []
        self.response_issues = []

    async def _json(self, **_kwargs):
        return {
            "atoms": [
                {
                    "id": "valid",
                    "content": "能够保留的原子内容。",
                    "type": "概念定义",
                    "source_quote": "能够保留的原子内容。",
                },
                {
                    "id": "invalid",
                    "content": "过长" * 101,
                    "type": "概念定义",
                    "source_quote": "过长",
                },
            ]
        }


class SaturatingGateway(OfflineGateway):
    def __init__(self, cap: int):
        super().__init__()
        self.cap = cap

    async def atomize(self, document, scan):
        count = self.cap if len(document.spans) > 1 else 1
        return [
            KnowledgeAtom(
                id=f"duplicate_{index}",
                content=document.spans[-1].text,
                type=KnowledgeType.CONCEPT,
                source_quote=document.spans[-1].text,
            )
            for index in range(count)
        ]


async def test_pipeline_does_not_generate_untraceable_or_overlong_atoms(tmp_path: Path) -> None:
    source = tmp_path / "lesson.md"
    source.write_text("# 主题\n\n该段文字提供直接证据。\n", encoding="utf-8")
    config = AppConfig()
    config.output.runs_dir = tmp_path / "runs"

    result = await GenerationPipeline(config, UnsupportedAtomGateway()).run(source)

    assert result.audit.atoms_extracted == 2
    assert result.audit.atoms_eligible == 0
    assert result.audit.cards_generated == 0


async def test_invalid_model_item_is_recorded_without_aborting_batch() -> None:
    gateway = InvalidItemGateway()
    document = DocumentParser().parse(Path("examples/tcp_handshake.md"))

    atoms = await gateway.atomize(document, ScanResult(pre_scan_summary=""))

    assert [atom.id for atom in atoms] == ["valid"]
    assert gateway.response_issues[0]["stage"] == "atomize"
    assert gateway.response_issues[0]["location"] == "atoms[1]"


async def test_deepseek_json_responses_are_reused_from_local_cache(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    config = AppConfig()
    config.output.runs_dir = tmp_path / "runs"
    gateway = DeepSeekGateway(config)

    class FakeCompletions:
        def __init__(self):
            self.calls = 0

        async def create(self, **_kwargs):
            self.calls += 1
            message = SimpleNamespace(content='{"atoms": []}')
            return SimpleNamespace(usage=None, choices=[SimpleNamespace(message=message)])

    completions = FakeCompletions()
    gateway.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

    first = await gateway._json(prompt="same", model="test-model", temperature=0.0)
    second = await gateway._json(prompt="same", model="test-model", temperature=0.0)

    assert first == second == {"atoms": []}
    assert completions.calls == 1
    assert gateway.local_cache_hits == 1


async def test_saturated_extraction_chunks_are_refined_before_card_generation(tmp_path: Path) -> None:
    source = tmp_path / "dense.md"
    source.write_text("\n\n".join(f"知识点 {index} 可以独立复习。" for index in range(4)), encoding="utf-8")
    config = AppConfig()
    config.source.analysis_chunk_input_limit = 1000
    config.atomization.max_atoms_per_chunk = 2
    config.atomization.max_refinement_rounds = 3
    config.output.runs_dir = tmp_path / "runs"

    result = await GenerationPipeline(config, SaturatingGateway(2)).run(source)

    assert result.audit.refined_volumes == 3
    assert result.audit.saturated_volumes == 0
    assert result.audit.analysis_volumes == 4
    assert result.audit.cards_generated == 4


def test_desktop_controller_generates_reviews_and_exports_in_one_flow(tmp_path: Path) -> None:
    source = tmp_path / "lesson.md"
    source.write_text("# 概念\n\n知识卡片需要保留来源证据。\n", encoding="utf-8")
    config_path = tmp_path / "config.yaml"
    config_path.write_text("output:\n  runs_dir: ./desktop_runs\n  deck_name: Desktop Test\n", encoding="utf-8")
    controller = DesktopController()

    run_id, run_dir = controller.generate(source, "offline", config_path)
    cards = controller.cards(run_id)

    assert controller.runs()[0]["run_id"] == run_id
    assert run_dir.parent == (tmp_path / "desktop_runs").resolve()
    assert len(cards) == 1
    controller.decide(run_id, cards[0]["card_id"], "accepted", "适合作为测试卡")
    output = tmp_path / "desktop.apkg"
    assert controller.export(run_id, output, "Desktop Test") == 1
    assert output.exists()


async def test_recheck_preserves_reviews_without_model_calls(tmp_path: Path) -> None:
    source = tmp_path / "lesson.md"
    source.write_text("# 概念\n\n知识卡片需要保留来源证据。\n", encoding="utf-8")
    config = AppConfig()
    config.output.runs_dir = tmp_path / "runs"
    original = await GenerationPipeline(config, OfflineGateway()).run(source)
    store = DesktopController(config.output.runs_dir)
    card_id = original.cards[0].card_id
    store.decide(original.audit.run_id, card_id, "accepted", "保留")

    checked = recheck_run(original.run_dir, config)
    checked_store = DesktopController(config.output.runs_dir)
    checked_cards = checked_store.cards(checked.audit.run_id)

    assert checked.audit.model_usage == []
    assert checked_cards[0]["review"]["decision"] == "accepted"
    assert checked_cards[0]["review"]["note"] == "保留"


def test_desktop_summary_only_marks_approved_cards_as_exportable() -> None:
    cards = [
        {"validation": {"overall": "tier_a"}, "review": None},
        {"validation": {"overall": "tier_b"}, "review": {"decision": "accepted"}},
        {"validation": {"overall": "tier_a"}, "review": {"decision": "rejected"}},
        {"validation": {"overall": "tier_c"}, "review": None},
    ]

    assert summarize_cards(cards) == {
        "total": 4,
        "accepted": 1,
        "rejected": 1,
        "pending": 2,
        "exportable": 2,
    }


def test_model_knowledge_type_aliases_are_normalized_instead_of_rejecting_run() -> None:
    result = ScanResult.model_validate(
        {
            "pre_scan_summary": "summary",
            "concepts": [
                {"concept": "要求", "knowledge_type": "能力要求"},
                {"concept": "事实", "knowledge_type": "事实性知识"},
                {"concept": "方法", "knowledge_type": "技能方法"},
                {"concept": "新标签", "knowledge_type": "模型自定义标签"},
            ],
            "cross_chapter_relations": [
                "第一章是第二章的基础。",
                {"description": "第三章应用第二章方法。"},
            ],
        }
    )
    atom = KnowledgeAtom(
        id="atom_alias",
        content="按顺序执行操作。",
        type="技能方法",
        source_quote="按顺序执行操作。",
    )

    assert [item.knowledge_type for item in result.concepts] == [
        KnowledgeType.CONCEPT,
        KnowledgeType.CONCEPT,
        KnowledgeType.PROCEDURE,
        KnowledgeType.CONCEPT,
    ]
    assert atom.type == KnowledgeType.PROCEDURE
    assert result.cross_chapter_relations == [
        {"description": "第一章是第二章的基础。"},
        {"description": "第三章应用第二章方法。"},
    ]


def test_atomize_response_variants_are_normalized_for_reviewable_processing() -> None:
    atom = KnowledgeAtom.model_validate(
        {
            "id": "atom_variant",
            "content": "地理科学关注空间关系。",
            "type": "事实性知识",
            "bloom_level": "识记",
            "source_quote": "地理科学关注空间关系。",
            "apt_self_check": "地理科学的特点是什么？",
            "extraction_method": "直接提取",
        }
    )
    fallback = KnowledgeAtom.model_validate(
        {
            "id": "atom_fallback",
            "content": "未知方法仍需审核。",
            "type": "概念定义",
            "source_quote": "未知方法仍需审核。",
            "extraction_method": "模型新增方法",
        }
    )

    assert atom.type == KnowledgeType.CONCEPT
    assert atom.bloom_level == BloomLevel.REMEMBER
    assert atom.apt_self_check.score == 4
    assert atom.extraction_method == ExtractionMethod.DIRECT_QUOTE
    assert fallback.extraction_method == ExtractionMethod.PARAPHRASE

    card = CandidateCard(
        card_id="card_variant",
        atom_id=atom.id,
        template="T1",
        front="如何运用该结论？",
        back=CardBack(core_answer=atom.content),
        bloom_level="运用",
    )
    assert card.bloom_level == BloomLevel.APPLY


def test_overlong_atom_cannot_pass_atomicity(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    quote = "证据" * 40
    source.write_text(quote, encoding="utf-8")
    document = DocumentParser().parse(source)
    atom = KnowledgeAtom(
        id="atom_long",
        content="结论" * 31,
        type=KnowledgeType.CONCEPT,
        bloom_level=BloomLevel.UNDERSTAND,
        source_quote=quote,
        apt_self_check=APTCheck(
            apt1_single_assertion=True,
            apt2_independently_testable=True,
            apt3_minimal_context=True,
            apt4_source_traceable=True,
            apt5_cognitive_value=True,
        ),
        confidence=0.99,
        extraction_method=ExtractionMethod.DIRECT_QUOTE,
    )
    atom = SourceBinder(document).bind_atom(atom)
    card = CandidateCard(
        card_id="card_long",
        atom_id=atom.id,
        template="T1",
        front="这条结论的本质是什么？",
        back=CardBack(core_answer="证据"),
        bloom_level=BloomLevel.UNDERSTAND,
        distractors=["a", "b", "c"],
        source_span_ids=atom.source_span_ids,
    )
    engine = QualityEngine(AppConfig(), SourceBinder(document), trusted_verifier=True)

    result = engine.assess(
        card,
        atom,
        {"v1_atomicity": "pass", "v2_discrimination": 0.99, "v3_consistency": "pass"},
    )

    assert result.v1_atomicity == "fail"
    assert result.overall == "tier_d"
