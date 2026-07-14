# 模力指数 GEO 选题工厂

GEO（Generative Engine Optimization）热点雷达 + 内容运营工作台。

当前主线以 [projectplan/07-current-project-plan.md](projectplan/07-current-project-plan.md) 为准：先做内部可审核选题池，不做全网实时监控系统，也不做自动发布系统。

## 项目架构

采用**双轨融合**架构：

| 轨道 | 入口 | 用途 |
|------|------|------|
| **热点雷达 CLI** | `scripts/run_hotspot_radar.py` | 按需采集 → 8 维度评分 → Markdown/飞书云文档输出 |
| **Web 工作台** | `1content-ops-system/backend/app.py` | Flask + SQLite → 选题管理、文章撰写、AI 辅助 |
| **轻量采集 CLI** | `scripts/run_topic_scout.py` | 6 分类简易采集 → JSON 输出（兼容旧管线） |

所有核心逻辑位于 `1content-ops-system/backend/`，按功能分层：

```
1content-ops-system/backend/
├── shared/          # 基础层：数据模型、工具函数、LLM 客户端、YAML 加载
├── search/          # 搜索层：检索词规划、多 Provider 客户端（Tavily/Serper/Baidu/头条）
├── policy/          # 策略层：来源分级(A/B/C/D)、证据准入、关键词初筛、Source Health Gate
├── content/         # 内容层：信号识别、8 维度评分、去重、原文抓取
├── providers/       # 装配层：管线编排、Provider 运行时、旧版采集兼容
├── outputs/         # 输出层：Markdown 渲染、飞书发布、文件写出
├── collectors/      # [遗留] 旧版 Bing+DeepSeek 采集（scheduler 仍在使用）
├── app.py           # Flask Web 工作台主应用
├── scheduler.py     # APScheduler 定时采集（早班 8:30 / 晚班 21:00）
└── db_manager.py    # SQLite 数据管理（11 张表）
```

## 快速开始

### 热点雷达 CLI

```powershell
# 示例数据
python scripts\run_hotspot_radar.py --fixture example --overwrite --no-publish-feishu-doc

# 真实采集（需要配置 API Key）
python scripts\run_hotspot_radar.py --fixture live --overwrite --report-style both
```

### Web 工作台

```powershell
cd 1content-ops-system
pip install -r backend/requirements.txt
python backend/app.py
# 访问 http://localhost:5000
# 默认账号: admin / admin123
```

### 轻量采集

```powershell
# 示例数据 → JSON
python scripts\run_topic_scout.py --fixture example
```

## 完整流程（推荐）

有 Tavily 搜索 API 和 OpenAI-compatible LLM API 时：

```powershell
$env:TAVILY_API_KEY = "你的 Tavily API Key"
$env:LLM_PROVIDER = "deepseek"
$env:LLM_API_KEY = "你的 LLM API Key"
$env:LLM_MODEL = "deepseek-chat"

python scripts\run_hotspot_radar.py --fixture live --overwrite --report-style both --write-json-summary --use-tavily --use-llm --no-publish-feishu-doc
```

## 核心模块速查

| 模块 | 位置 | 职责 |
|------|------|------|
| 数据模型 | `backend/shared/models.py` | Candidate, EnrichedCandidate, ScoreBreakdown, SearchProvider 协议 |
| LLM 客户端 | `backend/shared/llm_client.py` | OpenAI/DeepSeek/DashScope/Moonshot 多 Provider |
| 信源分级 | `backend/policy/source_profile.py` | A/B/C/D 四级信源 + 证据角色标注 |
| 8 维评分 | `backend/providers/pipeline.py` | evaluate_candidate() — 行业影响/商业价值/传播力/时效性/大厂/热度/独家/实操 |
| 搜索 Provider | `backend/providers/runtime.py` | Tavily/Serper/Baidu/头条/搜狗/RSS 等统一 SearchProvider 接口 |
| 管线编排 | `backend/providers/pipeline.py` | run() — 采集→清洗→评分→聚类→精选→合成→输出 |
| Markdown 输出 | `backend/outputs/markdown.py` | 日报/市场研究报告两种视图 |
| 飞书发布 | `backend/outputs/feishu.py` | 飞书云文档创建 |
| 旧版采集 | `backend/providers/legacy.py` | RSS/百度热搜/搜狗微信等采集原语 |

## 配置

- `1content-ops-system/configs/chinese_sources.yml` — 中文信源等级和证据角色
- `1content-ops-system/configs/hotspot_keywords.yml` — 核心词/扩展词/查询规划/评分策略
- `1content-ops-system/prompts/` — LLM Prompt 模板

## 飞书云文档配置

```powershell
$env:FEISHU_APP_ID = "你的 App ID"
$env:FEISHU_APP_SECRET = "你的 App Secret"
$env:FEISHU_DOC_BASE_URL = "https://你的企业域名.feishu.cn/docx"
```

## 测试

```powershell
cd 1content-ops-system
python -m pytest tests/ -v
# 77 个测试，覆盖评分、信号识别、搜索客户端、管线等
```

## 报告样式

- `--report-style daily`：热点雷达和选题工厂日报
- `--report-style market`：豆包式 GEO 市场热点研究报告
- `--report-style both`：同时输出两种视图（默认）

## 输出原则

- 主选题必须有可核验来源
- 搜索摘要、无日期、无法打开正文的内容只进入"待人工核验线索"
- 不默认写 JSON
- 不默认生成 HTML
- 不默认发送飞书 webhook 文本消息
- 不把社交平台线索当作唯一事实来源
