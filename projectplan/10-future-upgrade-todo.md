# Future Upgrade TODO

更新时间：2026-07-08

本文档只记录暂不进入当前实现范围、但未来应保留演进空间的能力。当前优先做 P1「入库前事件级去重」和 P2「人工复核队列」。P3/P4 暂不实现，只作为后续路线。

---

## P3：语义匹配增强

目标：在规则型事件指纹无法判断时，用语义相似度辅助发现“标题差异大但实质同一事件”的候选。

### 使用边界

- 只作为 fallback，不替代 `event_key`。
- 只处理疑似重复区间，例如规则相似度中等、主体相同但标题差异较大。
- 不直接自动合并高风险样本，应进入人工复核队列。

### 可选方案

1. **LLM pairwise 判断**
   - 输入两条候选的 title、summary、source、event_date。
   - 输出 `same_event: true/false`、`confidence`、`reason`。
   - 适合早期低数据量阶段，简单但有调用成本。

2. **Embedding 相似度**
   - 对 `canonical_title + summary + event_delta` 生成 embedding。
   - 在 SQLite 中先存 JSON 向量或本地文件索引。
   - 后续数据量变大再迁到 Qdrant / Milvus。

3. **混合判断**
   - 规则特征先筛候选对。
   - 语义模型只判断候选对，不全量两两比较。

### 待设计字段

- `embedding_text`
- `embedding_model`
- `embedding_vector`
- `semantic_similarity`
- `semantic_dedup_reason`

### 验收标准

- 能发现标题不相似但语义相同的重复事件。
- 误合并率可控。
- 所有语义合并都有可解释 reason。
- 人工可审阅和回滚。

---

## P4：正式事件表拆分

目标：从 `hot_topics` 单表过渡到事件中心模型，让一个新闻事件只存一次，多来源挂在事件下，多个选题角度挂在事件下。

### 目标模型

```text
events
  id
  event_key
  actor
  object
  action
  delta
  event_stage
  event_date
  canonical_title
  summary
  confidence
  created_at
  updated_at

event_sources
  id
  event_id
  source
  source_url
  original_title
  published_at
  source_tier
  evidence_role
  created_at

hot_topics
  id
  event_id
  title
  heat_score
  level
  category
  topic_reason
  angles
  keywords
  created_at
```

### 迁移原则

- 不直接破坏现有 Web 工作台。
- 先增加字段和兼容视图，再迁移读写路径。
- 保留 `hot_topics` 作为 UI 展示层，逐步让其引用 `events.id`。
- 历史数据先只做弱迁移，避免错误自动合并旧数据。

### 分阶段路线

1. 在 `hot_topics` 增加 `event_id`，但不强制使用。
2. 新增 `events` 和 `event_sources` 表。
3. 入库时先 upsert `events`，再写 `event_sources` 和 `hot_topics`。
4. Web 端热点列表继续读 `hot_topics`，详情页可显示多来源证据。
5. 日报导出从事件维度输出，减少重复选题。

### 验收标准

- 同一事件多来源只形成一个 `events` 记录。
- 来源证据可追溯。
- Web 工作台兼容旧数据。
- 日报不会因多批次评分产生重复条目。

---

## 暂不做事项

- 暂不上生产级向量数据库。
- 暂不重构全部 Web 后端 schema。
- 暂不删除历史重复数据。
- 暂不让语义模型直接自动合并高风险样本。

