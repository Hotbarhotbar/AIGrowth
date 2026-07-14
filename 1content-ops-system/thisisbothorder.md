# 双系统协作规范

> 两个独立的搜索系统，一套统一的评分入库标准。

---

## 一、架构原则

```
┌─────────────────────────────────────────────────────────┐
│                    双系统并列架构                        │
│                                                         │
│   System A                    System B                  │
│   WorkBuddy                   本机管线                   │
│   (腾讯软件)                  (run_full_pipeline.py)     │
│                                                         │
│   搜索: DDGS + Sogou          搜索: Brave + Tavily      │
│         (内部方式)                  + DDGS + Sogou       │
│              │                 + 36kr + 虎嗅 + 百度热搜  │
│              │                       │                  │
│   LLM: WorkBuddy 自身          LLM: DeepSeek API        │
│              │                       │                  │
│              └───────────┬───────────┘                  │
│                          ▼                              │
│          同一套 8 维评分规则（各自 LLM 执行）             │
│                          │                              │
│                          ▼                              │
│               save_topics.py（URL 去重）                 │
│                          │                              │
│                          ▼                              │
│                   hot_topics 表                          │
│                          │                              │
│                          ▼                              │
│                   前端 热点趋势页                         │
└─────────────────────────────────────────────────────────┘
```

**核心原则：**
- 搜索各自独立，互不依赖
- 评分规则同一套，不做两套标准
- 入库走同一个 `save_topics.py`，URL 去重
- 两个系统是**平等对等**的关系，都是搜索新闻的角色

---

## 二、统一评分规则 → [`prompts/evaluation.md`](prompts/evaluation.md)

**8 维评分、等级阈值、四大分类、五大痛点、选题依据格式、写作角度格式、入库字段——全部在这个文件里。**

两个系统的 LLM 都读同一个文件执行评分，改规则只改这一个地方。

---

## 三、System A — WorkBuddy

| 属性 | 说明 |
|------|------|
| 触发方式 | 自动化：9:20 早班 / 21:00 晚班 |
| 搜索引擎 | DDGS + Sogou 微信 |
| 评分引擎 | **WorkBuddy 自身 LLM**（执行同一套 8 维规则，不调 DeepSeek API） |
| 搜索策略 | 多轮关键词搜索（早班 12 轮 / 晚班 10 轮） |
| 调度位置 | WorkBuddy 内部自动化任务 |
| 搜索脚本 | `scripts/hot_topic_search.py` |

---

## 四、System B — 本机管线

| 属性 | 说明 |
|------|------|
| 脚本路径 | `D:\click\molikeji\agent\scripts\run_full_pipeline.py`（项目根目录） |
| 触发方式 | 手动（效果评估阶段，暂不 automation） |
| 搜索引擎 | Brave + Tavily + DDGS + Sogou + 36kr + 虎嗅 + 百度热搜 |
| 评分引擎 | **DeepSeek API**（执行同一套 8 维规则） |
| 依赖 API Key | `BRAVE_SEARCH_API_KEY`、`TAVILY_API_KEY`、`DEEPSEEK_API_KEY` |
| 用法 | `cd D:\click\molikeji\agent && python scripts/run_full_pipeline.py` |

---

## 五、互相独立、统一入库

- 两个系统**不感知对方状态**，各自独立完成搜索→评分→入库
- 入库汇聚到同一个 `save_topics.py`，通过 URL 去重避免重复
- 前端从同一张 `hot_topics` 表读取，不区分数据来源
- 两套信源叠加，为新闻提供更丰富的素材

---

*最后更新：2026-07-07*
