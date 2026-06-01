# 设计审阅与实现决策

## 项目本质

这不是“文档摘要转闪卡”工具，而是一个受证据约束的知识编译器：

1. 文档解析形成具有稳定位置的证据层。
2. 原子化形成只能引用证据的命题层。
3. 卡片形成面向检索练习的学习层。
4. 验证与人工审核形成发布门禁。

因此最重要的数据结构不是卡片，而是 `source_hash -> span -> atom -> card -> verification/review` 的不可断裂追踪链。

## 对 v3.0 的核验

在 2026-05-27 核验官方文档后，本实现采用以下已公开能力：

- DeepSeek V4 于 2026-04-24 发布，提供 `deepseek-v4-pro` 与 `deepseek-v4-flash`，上下文长度为 1M token。
- 两个 V4 模型通过 `https://api.deepseek.com` 的 OpenAI 兼容接口提供，支持 JSON Output。
- 上下文缓存在 API 侧默认启用；相同输入前缀可命中缓存，响应用量提供 cache hit/miss token 信息。

来源：

- [DeepSeek-V4 Release](https://api-docs.deepseek.com/news/news260424)
- [Models & Pricing](https://api-docs.deepseek.com/quick_start/pricing)
- [JSON Output](https://api-docs.deepseek.com/guides/json_mode)
- [Context Caching](https://api-docs.deepseek.com/guides/kv_cache)

## 必须修正的假设

| 设计书表达 | 实施结论 |
| --- | --- |
| 通过 `cache_control` 标记全文文档 | 官方说明为自动前缀缓存。本项目保持 Prompt 前缀稳定并记录命中量，不发送未文档化参数。 |
| 全文可见即可天然确保一致性 | 长上下文降低割裂风险，但不构成一致性证明。仍保留 V3 与程序门禁。 |
| 背面必须含类比，同时每一个字均可溯源 | 两者逻辑冲突。类比单独标记为 `pedagogical_aid_not_source_claim`，仅核心答案计算溯源。 |
| LLM 产出的精确 `SpanID` 可直接使用 | 不可信。模型仅提交逐字引用，程序重新定位并覆盖其 span 声明。 |
| 要求保存 Chain-of-Thought 供审核 | 实现只请求可审计摘要和结构化判据，审核依赖证据、评分和问题列表。 |

## 已落地流水线

```mermaid
flowchart TD
    A["源文: PDF / MD / EPUB / HTML / TXT"] --> B["解析 + SHA-256 + SpanID"]
    B --> C{"分析块预算"}
    C -->|"短材料"| D["全文模式"]
    C -->|"长材料"| E["约 6K token 分析块"]
    D --> F["Flash: 概念扫描"]
    E --> F
    F --> G["Pro: 原子化"]
    G --> H["程序重新绑定逐字引用"]
    H --> I["Pro/Flash: 卡片生成"]
    I --> J["Flash: V1/V2/V3 建议"]
    J --> K["程序质量评分与强制降级"]
    K --> L["审核台"]
    L --> M["Anki .apkg"]
```

## 发布规则

`Tier A` 的核心答案必须可重新定位、质量分数达到阈值、三重验证通过，并且提取方式不能是推断或综合。`Tier B/C` 留给人工确认和重写；`Tier D` 保留在审计日志中但不允许导出。此处程序门禁优先于模型自评分。

长材料即使能放入模型上下文，也不能一次请求完成知识抽取，否则模型会倾向于输出少量章节摘要。本实现将教材按约 `6K` token 分析块原子化，对每块限制结构化输出规模以防 JSON 截断；若块输出达到上限则自动继续拆分并重试，审计中记录剩余饱和块；程序也会为跨 PDF 文本块的逐字引用重新绑定连续 `SpanID`。

## 后续工程重点

- 双 PDF 引擎交叉验证与扫描版 OCR。
- 向量检索去重以及全库冲突比对，目前仅提供本次运行的验证接口。
- 编辑后重新验证的审核工作流，以及 Anki 依赖挂起/解除同步。
- 使用真实教材构建金标评估集，验证覆盖率、接受率和记忆收益，而不是依赖模型自评。
