# 1content-ops-system 迁移评估与架构记录

更新时间：2026-07-05

## 一、背景

`1content-ops-system/` 是从 WorkBuddy 空间迁入当前仓库的 GEO 内容运营协作系统原型。它已经形成了一个基本可用的闭环：

```text
热点采集 -> 选题入库 -> 人工选择 -> AI 写作 -> 人工编辑/排版/发布 -> 数据导入 -> 账号分析/运营建议
```

它当前仍然带有明显 WorkBuddy 寄生痕迹，例如 `.workbuddy/memory/`、WorkBuddy 自动化记录、WorkBuddy 本地 Python 路径和对话式 AI 工作流假设。但从产品效果看，它比当前 `scripts/run_hotspot_radar.py` 更接近最终想要的“内容运营工作台”，应作为第二阶段和第三阶段的重要参考原型，而不是简单丢弃。

## 二、它效果更好的原因

### 2.1 从报告脚本变成了工作台

当前主仓库的热点雷达主要输出 Markdown / 飞书文档，核心是“今天有什么选题”。`1content-ops-system` 已经把后续人机协作流程做出来：

- Web 登录和用户角色。
- 热点选题列表、分页、分类筛选。
- 选题被谁选择、何时选择。
- 文章状态流转。
- 账号管理和账号画像。
- CSV / 手动导入发布数据。
- 按账号生成运营建议。

这正好对应当前计划里的第二阶段“选题库和编辑台”、第三阶段“账号矩阵和批量选题”、第四阶段“反馈闭环”。

### 2.2 选题从资讯驱动升级为痛点驱动

WorkBuddy 记忆中已经明确：选题不应停在“行业发生了什么”，而要转译为“GEO 服务商在服务客户时遇到什么问题，如何解决”。它将选题规则升级为：

```text
痛点驱动 > 实操驱动 > 资讯驱动
```

并沉淀了五大痛点：

1. 效果归因黑洞。
2. 效果不稳定与算法波动。
3. 315 合规红线。
4. 千亿市场普遍亏损。
5. GEO 1.0 到 2.0 转型压力。

这解释了为什么它的选题观感更好：它不是只找“新消息”，而是要求每个选题映射到服务商客户场景、服务商痛点、可交付成果和产品承接。

### 2.3 账号画像贯穿写作和分析

`1content-ops-system` 的账号管理已经不是静态字段，而是进入了写作和分析链路：

- 选题开始写作前选择目标账号。
- 文章绑定 `account_id`。
- AI 写作时注入账号定位、赛道、受众、风格。
- 指标导入可按账号和标题匹配。
- AI 运营建议基于账号画像和近 30 天表现。

这比当前计划里的“适合读者/适合账号类型”更进一步，是账号矩阵阶段的可复用雏形。

### 2.4 数据反馈层已形成最小闭环

它没有承诺自动接入微信公众号后台，而是采用更现实的方式：

- 手动录入文章。
- CSV 导入指标。
- 按账号和标题匹配。
- 基于 `articles + article_metrics + accounts` 做分析。

这个边界和当前项目计划一致：先做手动导入，不急于接微信 API 或 RPA。

## 三、可复用模块

### 3.1 数据模型

可参考 `1content-ops-system/scripts/init_db.py` 和 `backend/db_manager.py`，抽象出下一阶段数据库模型：

- `users`
- `hot_topics`
- `topic_selections`
- `articles`
- `article_edits`
- `article_metrics`
- `knowledge_base`
- `analysis_reports`
- `ai_tasks`
- `accounts`
- `account_reports`

需要注意：当前 `PROJECT.md` 写 9 张表，但实际 `init_db.py` 已是 11 张表，说明文档和代码存在轻微漂移。

### 3.2 Web 工作台

可复用的产品结构：

- 热点趋势页。
- 写作工作台。
- 文章管理。
- 账号管理。
- 账号分析。
- 数据分析。
- 管理员总览。

但前端目前是单文件 SPA（`frontend/js/app.js` 很大），后续进入主仓库时应拆成模块，不要继续扩大单文件。

### 3.3 账号与反馈闭环

值得优先吸收：

- 账号 CRUD。
- 发布时绑定账号。
- CSV 按账号 + 标题匹配导入。
- 账号维度运营报告。
- 账号画像注入 AI 写作上下文。

这些能力可以直接作为第二阶段编辑台的核心验收项。

### 3.4 透明日志思想

`backend/collectors/pipeline.py` 会写 `search_log_YYYYMMDD.json`，记录搜索轮次、候选、入选结果。这一点应保留，并和当前 `--write-json-summary` 合并成统一的运行快照。

## 四、不能直接照搬的部分

### 4.1 证据准入不如当前主仓库严格

`1content-ops-system/backend/collectors/evaluator.py` 主要依赖 LLM 对搜索结果做 JSON 评分。它强调评分和选题角度，但缺少当前主仓库已经做出的信源等级、证据角色、搜索摘要降级、待核验线索分层。

迁移原则：

```text
吸收它的工作台和痛点框架；
保留当前 hotspot_radar 的证据准入和 Source Health Gate。
```

不能为了更好看的选题，把 D 级搜索摘要或无法核验正文的内容直接推成主选题。

### 4.2 运行环境仍绑定 WorkBuddy

原型文档里仍保留：

- WorkBuddy 本地 Python venv 路径。
- `.workbuddy/memory/`。
- WorkBuddy 自动化 ID。
- “人来 WorkBuddy 说写选题 X”的流程假设。

迁移时应把 WorkBuddy 视为历史开发环境，不作为生产运行依赖。

### 4.3 后端依赖和入口不完整

已发现的问题：

- `backend/scheduler.py` 已实现采集调度和 API，但 `backend/app.py` 没有调用 `scheduler.init_app(app)`。
- `backend/requirements.txt` 只列了 Flask 相关依赖，没有列出 `requests`、`PyJWT`、`APScheduler` 等实际依赖。
- `auth.py` 和 `app.py` 存在默认 secret，不适合生产。
- 默认管理员 `admin/admin123` 只能作为本地初始化，不能作为正式部署默认值。

### 4.4 数据库迁移方式需要正规化

当前有 `init_db.py` 和多个手写迁移脚本。可以用于原型，但后续主仓库应建立明确的 schema version 和幂等迁移策略，避免数据库结构漂移。

## 五、推荐融合路径

### 第一步：记录为参考原型，不立即替换主线

短期内不要让 `1content-ops-system` 直接替代 `scripts/run_hotspot_radar.py`。当前主线仍应先修复：

- 主选题证据准入门槛。
- `search_policy` / `scoring_policy` 配置落地。
- 采集健康度和待核验线索分层。
- 搜索 Provider 统一。

### 第二步：抽出独立数据模型

在主仓库新增正式数据库层时，参考 `1content-ops-system` 的表结构，但字段要向当前证据模型靠齐：

- `raw_items`：保留原始采集项。
- `evidence_links`：保留多证据链。
- `events`：事件聚合。
- `topic_candidates`：选题候选。
- `topic_reviews`：人工审核。
- `accounts`：账号画像。
- `articles`：内容生产记录。
- `publish_metrics`：发布数据。

`hot_topics` 可以作为 UI 展示视图，但不应吞掉证据链和审核状态。

### 第三步：把痛点框架写进评分和选题生成

当前 `configs/hotspot_keywords.yml` 应增加 pain point 配置：

- 痛点名称。
- 典型客户场景。
- 服务商痛点。
- 可交付成果。
- 产品承接方式。
- 相关关键词。

主选题行和批量选题生成都应新增：

- `pain_point`
- `client_scenario`
- `provider_pain`
- `deliverable`
- `product_link`

### 第四步：建设 Web 编辑台

可以用 `1content-ops-system/frontend` 作为交互参考，但建议重新整理目录和 API 边界：

```text
backend/
  api/
  services/
  repositories/
  collectors/
  policies/
frontend/
  pages/
  components/
  services/
```

优先上线：

1. 选题库列表。
2. 待核验 / 储备 / 待审核 / 已确认状态流转。
3. 账号管理。
4. 文章状态流转。
5. CSV 指标导入。

### 第五步：替换 WorkBuddy AI 依赖

AI 能力统一走主仓库现有 `scripts/llm_client.py` 或后续正式 LLM service，不再依赖 WorkBuddy 专家或自动化。

## 六、2026-07-05 第一轮落地记录

本轮先按“修证据准入和配置策略，再拆主流程”的顺序落地，避免直接替换主流程。

- 新增 `scripts/hotspot_policy.py`，把 `configs/hotspot_keywords.yml` 的 `scoring_policy.gates` 和 `configs/chinese_sources.yml` 的 `search_policy` 合成运行时 `HotspotPolicy`。
- 主选题、储备素材、待人工核验线索的准入判断已改为走 `ACTIVE_HOTSPOT_POLICY`。
- 主选题准入新增 URL 和发布时间要求；D 级 / lead_only / search_result 不再能作为主选题证据。
- 新增 `scripts/topic_scout_common.py`，把 `TopicCategory`、`BranchResult`、`compact_text`、`contains_any`、`http_get_text`、`strip_html` 等公共工具从旧 `run_topic_scout_mvp.py` 迁出。
- `hotspot_models`、`hotspot_candidate_filter`、`hotspot_evidence`、`hotspot_fetching`、`hotspot_signals`、`hotspot_search_clients` 已改为依赖公共模块，不再为基础工具加载旧 MVP。
- 搜索时效词从硬编码 `2026 / 6月` 改为运行日期和 `query_planning.recency_modifiers` 驱动。
- `configs/hotspot_keywords.yml` 已吸收 WorkBuddy 原型里的服务商痛点、客户场景、可交付物关键词。
- `configs/chinese_sources.yml` 已新增 `enabled_providers` / `advanced_providers`，`run_hotspot_radar.py` 支持 `--search-providers tavily,serper` 和 `--search-mode advanced`。
- 宽口径雷达的搜索词已从固定样例词改为主题词，避免为了命中特定答案写死搜索词。

后续继续拆主流程时，应优先把 Provider 装配、评分、渲染、运行快照分别迁入独立模块，让 `run_hotspot_radar.py` 只保留 CLI 和编排入口。

## 七、2026-07-05 第二轮落地记录

本轮开始拆主流程，并补齐 WorkBuddy 原型兼容输出。

- 新增 `scripts/hotspot_providers.py`，承接搜索 Provider 选择、时效查询、站内搜索、Provider 类和 `collect_provider_branches`。
- `run_hotspot_radar.py` 的 `collect_provider_branches()` 已变为薄 wrapper，主流程不再直接维护 Provider 装配细节。
- 新增 `scripts/hotspot_content_ops_output.py`，输出 `1content-ops-system/scripts/save_topics.py` 可消费的 `topics` schema。
- `run()` 现在会生成 `content_ops` payload，并默认写出 `*-content-ops.json`。
- 新增 CLI：
  - `--write-content-ops-json / --no-write-content-ops-json`
  - `--content-ops-json-output`
  - `--content-ops-topic-count`
- `summary` 中新增 `content_ops` 和 `content_ops_json_output_path`。
- 新增集成测试，直接调用 `run()` 验证 content ops JSON 文件真实写出。

下一轮拆分建议：

- 把 `evaluate_candidate`、`score_breakdown_for`、`is_strong_single`、`is_reserve_candidate` 迁入 `hotspot_scoring.py`。
- 把 Markdown 渲染函数迁入 `hotspot_markdown.py`。
- 把 `summary` / JSON 快照 / content ops 文件写出迁入 `hotspot_outputs.py`。

## 八、2026-07-06 第三轮落地记录

本轮继续拆 Provider 边界，目标是让 `run_hotspot_radar.py` 不再维护搜索工具选择和查询策略的真实实现。

- `build_provider_runtime()` 已改为基于 `build_default_provider_runtime()` 构造统一 runtime，Provider 运行态只维护一份。
- `recall_queries_for_category()`、`selected_search_provider_names()`、`load_site_search_sources()`、`site_search_sources_for_category()`、`site_search_queries_for_category()` 已变为兼容 wrapper，实际逻辑走 `scripts/hotspot_providers.py`。
- `ensure_recency_query()`、`site_search_query()` 等时效查询函数已接入 `ACTIVE_KEYWORD_CONFIG` 驱动的新模块实现。
- 旧 Provider 类名已显式 re-export 到 `hotspot_providers.py` 的实现，外部即使继续从 `run_hotspot_radar.py` 取 `RssSearchProvider` / `SerperSearchProvider` 等类，也不会再命中主文件里的旧实现。
- 保留 `parse_toutiao_search_items`、`tavily_results_to_items` 等解析 helper 的兼容导出，避免破坏现有测试和外部脚本。
- 全量测试通过：`77 passed`。

下一轮拆分建议：

- 继续扩展 `scripts/hotspot_scoring.py`，再迁出 `evaluate_candidate` 的词表评分段。
- 新增 `scripts/hotspot_outputs.py`，迁出 JSON summary、content ops JSON、Markdown 写出逻辑。
- 新增 `scripts/hotspot_markdown.py`，迁出表格渲染、选题区块、source health 展示。

## 九、2026-07-06 第四轮落地记录

本轮按“没用的东西可以删除掉”的原则，先清理已经不在调用路径上的旧实现，再继续拆评分准入层。

- 已从 `run_hotspot_radar.py` 物理删除旧 Provider 类源码和 `mark_site_search_items()` 死代码。
- 已删除主文件里重复的 `PROVIDER_ALIASES` / `IMPLEMENTED_SEARCH_PROVIDERS` / `split_csv_values()` 本地实现，改用 `hotspot_providers.py` 的导出。
- 清理旧 Provider 删除后遗留的无用 import，包括 `item_to_candidate`、`extract_date_hint` 等。
- 新增 `scripts/hotspot_scoring.py`，承接 `score_breakdown_for()`、`supporting_evidence_count_for_policy()`、`is_strong_single()`、`is_reserve_candidate()` 的实际判断逻辑。
- `run_hotspot_radar.py` 保留同名兼容 wrapper，外部测试和脚本不用改导入路径。
- 全量测试通过：`77 passed`。

下一轮拆分建议：

- 新增 `scripts/hotspot_outputs.py`，把 `run()` 中 summary、JSON 写出、content ops JSON 写出迁出。
- 新增 `scripts/hotspot_markdown.py`，把 Markdown 表格和章节渲染迁出。
- 继续拆 `evaluate_candidate()`，但要先把词表和业务标签整理成 `ScoringContext`，避免直接搬出后形成更隐蔽的全局依赖。

## 十、2026-07-06 第五轮落地记录

本轮按“只保证可运行，不保留过多预防性兼容代码”的原则继续删减。

- 删除 `run_hotspot_radar.py` 中 Provider helper 的兼容 wrapper 和 Provider 类名 re-export。
- 测试改为直接从 `hotspot_providers.py` / `hotspot_search_clients.py` 导入对应函数，不再通过主流程文件间接导入。
- 删除旧 Serper 补充采集分支 `collect_search_api_sources()`；Serper 已由 Provider runtime 统一接管。
- 删除未引用的旧 Markdown 渲染分支：`render_strong_topics()`、`render_editor_summary()`、`render_cluster_judgments()`、`render_material_pool()`、`render_collection_review()`、`render_signal_surface_rows()`、`build_topic_rows()`、`render_topic_rows()`、`topic_rows_from_llm()`。
- 删除未引用的 `score_signal()`、`render_source()`。
- `run_hotspot_radar.py` 从约 4141 行降到 3688 行。
- 全量测试通过：`77 passed`。

下一轮建议继续按删除优先：

- 先删不再使用的 CLI 参数和旧 fixture/extra live 分支，再考虑拆文件。
- 对 Markdown 输出只保留当前 `render_markdown()` 实际调用链，扫描没有引用的历史表格函数继续删除。
- `evaluate_candidate()` 暂时不要硬拆，先删它周边不用的词表和旧评分分支。

## 十一、最终判断

`1content-ops-system` 的价值不在采集代码本身，而在它已经验证了正确的产品形态：

```text
热点雷达只是入口；
真正有价值的是可审核选题库 + 人工工作台 + 账号矩阵 + 发布数据反馈闭环。
```

当前主仓库接下来应走“双轨融合”：

- 采集和证据：沿用并强化 `hotspot_radar` 的严格证据体系。
- 产品和工作流：吸收 `1content-ops-system` 的 Web 工作台、痛点驱动、账号画像和反馈闭环。

这比单纯继续堆大 `run_hotspot_radar.py` 更符合最终架构。
