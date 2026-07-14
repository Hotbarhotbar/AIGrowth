# Codex Collaboration Memory

更新时间：2026-07-08

本文档是 Codex 在本项目中的协作记忆锚点。用户会让另一个 agent 负责实际改代码，Codex 主要负责记录项目状态、审阅改动反馈、给出修改意见和下一步建议。每次另一个 agent 改完后，用户会把结果反馈给 Codex，Codex 应更新本文件中的事实、风险和建议。

---

## 一、协作模式

```text
用户提出目标
  -> 另一个 agent 负责代码改写/实现
  -> 用户把改动或结果反馈给 Codex
  -> Codex 读取/核对当前代码
  -> Codex 更新项目记忆、指出问题、给出下一轮修改意见
  -> 用户再交给另一个 agent 执行
```

Codex 的职责：

- 维护项目架构和关键决策的连续记忆。
- 对另一个 agent 的改动做架构级、代码级、产品级复核。
- 明确哪些是当前代码事实，哪些只是计划或建议。
- 避免让 A/B 两套系统重新分叉出重复规则。
- 给用户可直接转交给另一个 agent 的修改意见。

除非用户明确要求，Codex 不主动大改业务代码。

---

## 二、当前项目一句话

这是一个 GEO 热点采集与内容运营系统：

```text
双采集系统 -> 统一评分规则 -> 统一 SQLite 入库 -> Flask Web 工作台 -> 文章生产/数据反馈/账号分析
```

核心价值不是单个采集脚本，而是形成：

```text
热点雷达 + 可审核选题库 + 人工编辑台 + 账号矩阵 + 发布数据反馈闭环
```

---

## 三、当前真实架构

### 3.1 System A

位置：`1content-ops-system/scripts/`

入口：

```text
run_pipeline.py
  -> hot_topic_search.py
  -> generate_topics.py
  -> hot_topics 表
```

当前事实：

- 搜索源：DDGS、搜狗微信 node+cheerio、Google News RSS、HackerNews API、36kr RSS、腾讯元宝 WSA 等。
- 没有 Brave Search。
- 没有 Tavily。
- 早班约 19 轮，晚班约 15 轮。
- 评分/生成引擎是 DeepSeek API，不是 WorkBuddy LLM。
- `generate_topics.py` 已读取 `prompts/evaluation.md` 的 `## SYSTEM_PROMPT`，失败时才回退内置 `FALLBACK_SYSTEM_PROMPT`。
- 调用方式是单次调用，把筛选后的候选整体发给 DeepSeek，`max_tokens=8000`。
- 当前主要用于定时运行，可由 Windows 任务计划程序或服务器 cron/systemd timer 调度。

重要结论：

```text
System A 可能使用 WorkBuddy 的 Python venv 或历史目录，
但评分引擎不是 WorkBuddy，而是 DeepSeek API。
```

### 3.2 System B

位置：`scripts/run_full_pipeline.py`

入口：

```text
run_full_pipeline.py
  -> 多源搜索
  -> prefilter_candidates
  -> DeepSeek Batch-Shard-Merge
  -> save_topics.py
  -> hot_topics 表
  -> Markdown/JSON 输出
```

当前事实：

- 搜索源：DDGS、搜狗微信 bs4、Brave、Tavily、36kr RSS、虎嗅 RSS、IT之家 RSS、国内综合媒体补充。
- 没有 Google News RSS。
- 没有 HackerNews API。
- 没有腾讯元宝 WSA。
- 评分/生成引擎是 DeepSeek API。
- 读取 `1content-ops-system/prompts/evaluation.md`。
- 调用架构是 Batch-Shard-Merge：多批候选并行调用，然后合并。
- 当前主要是手动运行，但具备服务器定时化条件。

### 3.3 统一规则源

位置：`1content-ops-system/prompts/evaluation.md`

当前共识：

- A/B 两个系统都应该读取这个文件作为评分规则事实源。
- 评分规则、双轨道、反伪造、时效硬约束、研报真实性门槛、自家账号排除等，不应再在 A/B 两边分别维护。
- 如脚本需要自己的输出字段约束，可以在读取 `evaluation.md` 后追加本系统的 `OUTPUT_CONTRACT`，但不得复制并改写主评分规则。

### 3.4 统一入库口

位置：`1content-ops-system/scripts/save_topics.py`

职责：

- 写入 `1content-ops-system/data/content_ops.db` 的 `hot_topics` 表。
- URL 去重。
- 自家账号黑名单。
- 转载/聚合平台兜底拦截。
- 分类时效和内容类型超龄检查。

当前修正：

- System B (`scripts/run_full_pipeline.py`) 会通过 `save_topics.py` 入库。
- System A (`1content-ops-system/scripts/generate_topics.py`) 当前不是走 `save_topics.py`，而是直接 `INSERT INTO hot_topics`，并且只按完整 `title` 去重。
- 这意味着所谓“统一入库口”目前只是目标架构，不是完全实现事实。
- 后续应优先把 System A 改为复用 `save_topics.py` 或抽出共享入库/去重模块，避免 A/B 入库兜底规则不一致。

### 3.5 Web 工作台

位置：`1content-ops-system/`

后端：

- `backend/app.py`：Flask 单体应用，所有 REST API 和静态文件服务。
- `backend/db_manager.py`：SQLite CRUD。
- `backend/auth.py`：JWT 登录鉴权。
- `backend/ai_writer.py`：文章生成，默认 template，配置 API 后可调真实模型。
- `backend/ai_helper.py`：账号维度运营建议。

前端：

- `frontend/index.html`
- `frontend/login.html`
- `frontend/js/app.js`：纯 JS 单页应用。
- `frontend/css/style.css`

核心页面：

- 热点趋势。
- 写作工作台。
- 文章管理。
- 账号管理。
- 数据分析。
- 管理面板。
- 账号详情/账号分析。

数据库：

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

---

## 四、部署判断

当前两个系统都具备部署到服务器自动化运行的条件：

- System A 已经是定时化形态。
- System B 是完整 CLI，增加调度即可定时化。
- 两者都写入同一个 SQLite 数据库，再由 Web 工作台读取。

上线前必须补齐：

- 统一 Python 环境或 Docker 镜像。
- API Key 走环境变量或服务器 secret，不硬编码。
- A/B 调度错峰，避免 SQLite 写锁冲突。
- 日志落盘和失败告警。
- SQLite 定期备份。
- Flask 生产部署禁用 `debug=True`。
- 替换默认 secret 和默认管理员密码。

---

## 五、当前关键风险

1. A/B 两套搜索源互补，但运行结果会汇入同一张 `hot_topics` 表，调度必须错峰。
2. 规则已经统一到 `evaluation.md`，后续不能再复制一份评分 prompt 到脚本里独立演化。
3. SQLite 适合当前内部工具，但并发写入能力有限；服务器自动化后要注意锁冲突和备份。
4. 搜狗微信、DDGS、Google News RSS、Brave、腾讯 WSA 等在服务器网络环境下表现可能和本机不同。
5. `1content-ops-system` 仍带有 WorkBuddy 历史痕迹，但不应继续作为生产依赖。
6. 前端 `app.js`、后端 `app.py`、根管线 `run_full_pipeline.py` 都是大文件，后续功能继续增长会增加维护成本。

---

## 六、后续审阅检查清单

每次另一个 agent 改完代码后，Codex 应优先检查：

1. 是否破坏 A/B 共同读取 `evaluation.md` 的规则。
2. 是否新增了另一套评分 prompt 或硬编码规则。
3. 是否改变 `save_topics.py` 的入库字段、去重和兜底逻辑。
4. 是否影响 `content_ops.db` schema 或需要迁移脚本。
5. 是否会导致 A/B 同时写库或重复入库。
6. 是否引入了新的 API Key 或环境变量，但没有文档化。
7. 是否让 Web 工作台的 API 与前端调用不一致。
8. 是否把临时输出、数据库、密钥、node_modules 等运行态内容继续混入仓库。

---

## 七、给另一个 agent 的通用约束

可直接转述给负责改代码的 agent：

```text
不要复制 evaluation.md 的评分规则到脚本里再改一份。
A/B 两套系统都必须读取同一个 evaluation.md。
搜索源可以不同，候选组织方式可以不同，输出契约可以追加，
但评分原则、双轨道、时效硬约束和反伪造规则必须统一。

所有入库继续走 save_topics.py。
不要绕过 save_topics.py 直接批量写 hot_topics，除非同时复刻其兜底校验。

如果改数据库 schema，必须提供幂等迁移脚本，并说明旧数据怎么兼容。
如果改 API，必须同步检查 frontend/js/app.js 的调用。
```

---

## 八、更新日志

### 2026-07-08

- 建立 Codex 协作记忆文件。
- 记录当前 A/B 双系统架构。
- 确认 System A 评分引擎为 DeepSeek API，不是 WorkBuddy LLM。
- 确认 System A 已改为读取 `prompts/evaluation.md`。
- 确认 System B 读取同一 `evaluation.md`，并采用 Batch-Shard-Merge 调用 DeepSeek。
- 确认两个系统都具备未来服务器自动化运行条件。
- 修正入库认知：System B 走 `save_topics.py`，System A 当前直接写 `hot_topics`，不是完全统一入库口。

### 2026-07-08 问题记录：ChatGPT Ads 重复与标题夸大

案例：

- 同一事件族“ChatGPT Ads / OpenAI 广告能力”在数据库出现多条重叠记录：`id=40, 427, 428, 480, 482`。
- 其中 2026-07-06 到 2026-07-08 的真正新事件是“ChatGPT Ads 新增 AI 自动生成广告/素材能力”，不是“ChatGPT Ads 平台正式上线”。
- LLM 生成标题出现“正式上线”“从0到1”等夸大表达，把渐进式 rollout / 功能迭代包装成 breaking launch。

代码层原因：

- `save_topics.py` 当前主要按 `source_url` 去重，不识别“同一事件多来源”。
- System A `generate_topics.py` 直接按完整 `title` 去重，连 URL 去重和入库兜底都没有复用 `save_topics.py`。
- System B 的 `_merge_batch_results()` 只按 URL 和标题相似度去重；同一事件被不同媒体用不同标题报道时容易漏过。
- System B 分批评估后再合并，如果同一事件的不同来源落在不同 batch，LLM 可能各自生成一个高分选题。
- `evaluation.md` 目前有时效和日期反伪造规则，但缺少“事件增量/生命周期阶段”规则，未明确禁止把“新增功能/扩展/测试/文档更新”写成“正式上线/首次发布”。

建议方向：

- 在 `evaluation.md` 增加“事件增量识别”和“标题反夸大”规则。
- A/B 输出都增加 `event_key`、`event_delta`、`event_stage`、`supporting_sources` 等字段，至少先内部使用 `event_key` 去重。
- 在入库前增加跨来源事件去重：同一主体 + 产品 + 功能/动作 + 近似日期，应合并成一条选题。
- 先做只读重复清单，不直接删除历史 DB；确认后再提供迁移/清理脚本。

### 2026-07-08 问题记录：人工日报去重流程

用户反馈了当前人工整理 2026-07-08 日报的实际流程：

1. 从 `hot_topics` 按当天 `fetched_at` 捞出全部记录，约 70+ 条，分散在多个批次。
2. 人工按新闻事件主体聚类，比如 DeepSeek 自研 AI 芯片多批次重复入库，应合并为一组。
3. 同一事件组内通常保留 `heat_score` 最高的一条；如果最高分条目的 `summary/angles` 不完整，则人工取次高分或混合字段。
4. 最后按 `level`、`heat_score` 排序，截断为约 25 条日报规模。

当前问题：

- “同一事件”判断依赖人工主观理解。
- 不可复现。
- 容易漏合并标题差异大但实质相同的事件。
- 只取最高分可能丢失低分版本中更好的 `summary/angles`。

工程化方向：

- 不建议第一步就上向量数据库；当前数据量小，先做确定性事件指纹 + 模糊聚类 + 字段合并。
- 在入库前或日报输出前增加事件级聚类：`event_key`、实体归一化、动作归一化、日期窗口、标题/摘要相似度。
- 对同组记录保留 canonical topic，同时合并 supporting sources，并按字段完整度选择最佳 `summary/angles`。
- 向量/embedding 可作为第二阶段 fallback，用于标题差异很大但语义相同的候选，不应替代确定性规则。

当前执行决策：

- 先做 P1：入库前事件级去重。
- 再做 P2：人工复核队列/重复事件报告。
- P3：语义匹配增强，后置，已记录到 `projectplan/10-future-upgrade-todo.md`。
- P4：正式事件表拆分，后置，已记录到 `projectplan/10-future-upgrade-todo.md`。

### 2026-07-08 P1/P2 实现复核

用户反馈另一个 agent 已完成 P1/P2。Codex 本地核对结果：

- `1content-ops-system/scripts/topic_dedup.py` 已存在。
- `1content-ops-system/scripts/report_duplicate_events.py` 已存在。
- `save_topics.py` 已 import `topic_dedup.py`，并在入库前调用 `find_existing_event()` / `merge_topic_fields()`。
- `generate_topics.py` 已 import 同一套 `topic_dedup.py`，System A 也接入了事件级去重。
- `evaluation.md` 已新增“事件增量识别”和“标题反夸大规则”。
- 只读报告可运行：`report_duplicate_events.py --date 2026-07-08 --format json`。

重要风险：

- 当前 `event_key` 仍然偏粗，不能完全信任自动合并。
- P2 报告中已出现明显误合并候选：
  - `id=482` OpenAI ChatGPT Ads 测试广告 与 `id=483` GPT-5.6 限制解除，被同组候选。
  - `id=484` GEO 基准报告 与 `id=441` AI 搜索品牌监控，被同组候选。
  - `id=486` 豆包广告上线 与 `id=504` AI 搜索专家榜，被同组候选。
  - `id=469` 360why GEO 报告 与 Search Engine Land AI 搜索优化指南，被同组候选。
- 误合并根因初判：
  - `event_key` 使用 `actor|object|action|date_window`，当 actor/object/action 抽取为空或过泛时会退化成 `chatgpt|launch|date`、`ai搜索|launch` 等宽 key。
  - `_extract_object()` 对“AI搜索”“ChatGPT”等泛对象命中太容易。
  - `_extract_action()` 将大量不同动作归为 `launch/update`，区分度不够。
  - `should_merge_topics()` 在 `event_key` 精确匹配时给 0.95，高于真实语义校验，导致 P2 报告过度建议 merge。

当前结论：

- P1/P2 架构方向正确，但自动合并规则需要再收紧。
- 在修复前，建议 P2 报告继续作为审计/人工复核工具。
- 不建议完全信任 P1 自动 UPDATE 合并，尤其是宽泛 event_key 命中的 case。

### 2026-07-12 Python 解释器硬规则

- 本项目统一使用 `D:\KDR\anaconda\python.exe`（base 环境）运行搜索、测试、生成和 A/B 管道。
- base 环境已核实安装 `ddgs 9.14.4`。
- 禁止再使用 `D:\KDR\anaconda\envs\zzyl-agent\python.exe`；该环境未安装 `ddgs`，会导致 System A `hot_topic_search.py` 和 System B `run_full_pipeline.py` 的 DDGS 搜索失败。
- 后续给 Codex、ClaudeCode 或其他执行窗口的命令，Python 路径必须写成 base 环境路径。

### 2026-07-12 A+B 实跑与清理后基线

- System A 实际 INSERT 38，System B 实际 INSERT 43，写入后曾达到 485 行、`MAX(id)=841`。
- 底线复核后恢复错误 MERGE `id=484`，修正 `762/799/808/810` 的事件身份，删除明显垃圾 `787/791/796/798/806/828/835`。
- 清理后数据库基线：478 行、`MAX(id)=841`，相对原 404 行基线净新增 74 条。
- 清理前备份：`1content-ops-system/data/backups/content_ops_before_cleanup_20260712_215200.db`。
- 下一轮理想补量目标为 26 条；达到后总净新增 100。A/B 必须顺序写库，不得并发。
