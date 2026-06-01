from __future__ import annotations

import json

from .models import CandidateCard, KnowledgeAtom, ParsedDocument, ScanResult


COMMON_RULES = """
<critical_constraints>
- 只输出合法 JSON，不要输出 JSON 之外的文字。
- source_quote 必须是 source_document 中逐字存在的最短充分引用。
- 不得把常识、推断或类比伪装成源文事实。
- 提供简短可审计的决策摘要，不输出隐含推理过程。
</critical_constraints>
""".strip()


def scan_prompt(document: ParsedDocument) -> str:
    return f"""
<system_role>你是知识结构分析员，为溯源卡片流水线构建全文概念索引。</system_role>
<source_document filename="{document.filename}" sha256="{document.sha256}">
{document.anchored_text}
</source_document>
<task>
扫描全文，输出 pre_scan_summary、concepts、cross_chapter_relations、
estimated_total_atoms、estimated_total_cards。concepts 每项包含 concept、span_ids、
importance(core|supporting|peripheral) 与 knowledge_type。
knowledge_type 只能是：概念定义、因果关系、程序步骤、条件适用、比较对比、
误解纠正、边界条件、决策规则、调试知识；不要另造分类名称。
cross_chapter_relations 必须是对象数组；每项至少包含 description 字段，
例如 {{"description":"第一章概念是第二章方法的基础"}}，不能输出纯字符串。
</task>
<json_shape>
{{"pre_scan_summary":"", "concepts":[{{"concept":"","span_ids":[],
"importance":"supporting","knowledge_type":"概念定义"}}],
"cross_chapter_relations":[{{"description":""}}], "estimated_total_atoms":0,
"estimated_total_cards":0}}
</json_shape>
{COMMON_RULES}
""".strip()


def atomize_prompt(
    document: ParsedDocument,
    scan: ScanResult,
    *,
    min_length: int = 8,
    max_length: int = 60,
    max_atoms: int = 24,
) -> str:
    index = scan.model_dump_json(exclude_none=True)
    return f"""
<system_role>你是认知科学与知识工程专家，负责将材料拆为可溯源知识原子。</system_role>
<concept_index>{index}</concept_index>
<source_document filename="{document.filename}" sha256="{document.sha256}">
{document.anchored_text}
</source_document>
<task>
输出 atoms 数组。每个原子只表达一个可测试命题，并包含 id、content、type、
bloom_level、context_label（所在章节或主题）、source_quote、claimed_span_id、prerequisites、apt_self_check、
confidence、extraction_method、requires_reconciliation。
这是一个教材分块，不是摘要任务。逐段覆盖有学习价值的定义、机制、因果关系、
比较、步骤、适用条件和易混边界；不要因为主题相近而只保留一个概括性原子。
对能够独立出题且有明确 source_quote 的命题分别输出原子，并避免把多个断言合并。
每个 content 控制在 {min_length}-{max_length} 字，超过上限的复合命题必须拆开。
本分块最多输出 {max_atoms} 个原子；如可提取命题更多，优先保留关键、可逐字溯源、
适合复习的命题，避免响应过长而截断。
type 只能是：概念定义、因果关系、程序步骤、条件适用、比较对比、误解纠正、
边界条件、决策规则、调试知识。
bloom_level 只能是：记忆、理解、应用、分析、评估、创造。
apt_self_check 必须是包含 apt1_single_assertion、apt2_independently_testable、
apt3_minimal_context、apt4_source_traceable、apt5_cognitive_value 的布尔对象，
不能输出文字或问题。extraction_method 只能是 direct_quote、paraphrase、
synthesis、inference。
</task>
<json_shape>
{{"atoms":[{{"id":"","content":"","type":"概念定义","bloom_level":"理解",
"context_label":"","source_quote":"","claimed_span_id":"","prerequisites":[],
"apt_self_check":{{"apt1_single_assertion":true,"apt2_independently_testable":true,
"apt3_minimal_context":true,"apt4_source_traceable":false,"apt5_cognitive_value":true}},
"confidence":0.8,"extraction_method":"direct_quote","requires_reconciliation":false}}],
"strategy_summary":"简短说明覆盖与不确定项"}}
</json_shape>
{COMMON_RULES}
""".strip()


def generate_prompt(atoms: list[KnowledgeAtom], *, high_value: bool) -> str:
    serialized = json.dumps([a.model_dump(mode="json") for a in atoms], ensure_ascii=False)
    model_role = "高价值因果、边界与误解纠正卡片" if high_value else "标准知识卡片"
    return f"""
<system_role>你是 Anki 卡片设计专家，生成{model_role}。</system_role>
<atoms_batch>{serialized}</atoms_batch>
<task>
为每个可用原子输出一张问答式卡片。front 不超过25字且不能泄露核心答案；
core_answer 不超过100字，只陈述原子可支持的结论；analogy 必须明确为教学类比，
不能作为事实依据；boundary 只能引用原子支持的边界，若没有证据则写“源文未说明”。
为每张卡生成三个表面相近但关键处错误的 distractors。
bloom_level 只能是：记忆、理解、应用、分析、评估、创造。
</task>
<json_shape>{{"cards":[{{"card_id":"","atom_id":"","template":"T1","front":"",
"back":{{"core_answer":"","analogy":"","boundary":"","extended":""}},
"tags":[],"difficulty":3,"bloom_level":"理解","distractors":[],"source_span_ids":[]}}]}}</json_shape>
{COMMON_RULES}
""".strip()


def verify_prompt(cards: list[CandidateCard], atoms: list[KnowledgeAtom]) -> str:
    serialized_cards = json.dumps([c.model_dump(mode="json") for c in cards], ensure_ascii=False)
    serialized_atoms = json.dumps([a.model_dump(mode="json") for a in atoms], ensure_ascii=False)
    return f"""
<system_role>你是知识卡片质量审查员，执行原子性、区分度和内部一致性复核。</system_role>
<atoms>{serialized_atoms}</atoms>
<cards_batch>{serialized_cards}</cards_batch>
<task>
逐卡输出 v1_atomicity(pass|fail)、v2_discrimination(0-1)、v3_consistency(pass|conflict)
与 issues；列出 conflict_pairs。groundedness 与最终 tier 将由程序根据源文重新计算。
</task>
<json_shape>{{"validation_results":[{{"card_id":"","v1_atomicity":"pass",
"v2_discrimination":0.0,"v3_consistency":"pass","issues":[]}}],"conflict_pairs":[]}}</json_shape>
{COMMON_RULES}
""".strip()
