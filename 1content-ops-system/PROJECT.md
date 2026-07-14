# 内容运营协作系统 — 项目全景文档

> **使用说明**：在新 WorkBuddy 工作空间中打开此项目时，先读取本文档和 `.workbuddy/memory/` 下的文件，即可了解全部上下文。

---

## 一、项目是什么

基于 WorkBuddy 的 GEO 内容运营全流程协作系统。**人机协作**模式，覆盖：

```
每日自动采热点 → 人在Web选选题 → AI写初稿 → 人编辑修改 → 人提交排版 → AI排版 → 人审核 → 人手动发布
                                                                              ↓
                                                                     数据分析反馈优化
```

**产品定位**：一站式 GEO 智能监测与优化平台（品牌AI可见度追踪+竞品分析+舆情监控）
**目标客户**：GEO 服务商（通过微信公众号获客，企业微信转线索）
**团队规模**：2-5 人协作

---

## 二、项目目录结构

```
content-ops-system/
├── backend/                   # Flask 后端
│   ├── app.py                # 主应用，所有REST API
│   ├── auth.py               # 认证（Flask-Login + werkzeug哈希）
│   ├── db_manager.py         # 数据库操作层
│   └── requirements.txt      # Python依赖
├── frontend/                 # Web前端（纯HTML/CSS/JS SPA）
│   ├── login.html            # 登录页
│   ├── index.html            # 主SPA框架
│   ├── css/style.css         # 样式（含分页控件）
│   └── js/app.js             # 全部前端逻辑
├── scripts/                  # 工具脚本
│   ├── init_db.py            # 初始化建表
│   ├── migrate_topics.py     # 添加score_detail/angles字段
│   ├── save_topics.py        # 热点JSON入库（URL去重）
│   ├── generate_topics.py    # Python生成热点JSON
│   ├── fix_json.py           # JSON转义修复
│   └── import_knowledge.py   # 知识库MD导入
├── knowledge-base/           # 知识库模板
│   ├── product/positioning.md
│   ├── updates/changelog.md
│   ├── company/data.md
│   └── writing/style-guide.md
├── data/
│   ├── content_ops.db        # SQLite 数据库（9张表）
│   └── topics_today.json     # 当日热点临时文件
├── .workbuddy/memory/        # 项目空间记忆
│   ├── MEMORY.md             # 长期项目记忆
│   └── 2026-06-30.md         # 完整开发日志
├── 热点选题专家_增强版V2_四大分类.md  # 自动化提示词文档
├── 专家提示词审核文档.md              # 4个专家提示词（待审核）
└── PROJECT.md                # 本文档
```

---

## 三、数据库结构（9张表）

| 表名 | 用途 | 关键字段 |
|------|------|----------|
| `users` | 用户管理 | username, password_hash, display_name, role(admin/member) |
| `hot_topics` | 热点选题 | title, heat_score, level(S/A/B), category, topic_reason, angles(JSON), score_detail(JSON), source_url, published_at |
| `topic_selections` | 选题标记 | topic_id, user_id, selected_at |
| `articles` | 文章管理 | topic_id, title, content, status(draft/editing/submitted/formatted/approved/published), author_id |
| `article_edits` | 编辑审计 | article_id, user_id, old_content, new_content, edited_at |
| `article_metrics` | 数据指标 | article_id, views, likes, shares, comments, collected_at |
| `knowledge_base` | 知识库 | category, title, content, file_path |
| `analysis_reports` | 分析报告 | title, content, period_start, period_end |
| `ai_tasks` | AI任务队列 | task_type, status(pending/processing/completed/failed), params(JSON), result(JSON) |

---

## 四、运行方式

### 启动后端
```bash
cd C:/Users/86188/WorkBuddy/2026-06-30-11-29-37/content-ops-system
C:/Users/86188/.workbuddy/binaries/python/envs/content_ops/Scripts/python.exe backend/app.py
```

### 访问
- URL: `http://localhost:5000`
- 默认管理员: `admin` / `admin123`

### 依赖
- Python 3.13.12 (managed): `C:/Users/86188/.workbuddy/binaries/python/versions/3.13.12/python.exe`
- venv: `C:/Users/86188/.workbuddy/binaries/python/envs/content_ops`
- Flask + Flask-Login + werkzeug（已安装）

---

## 五、自动化任务

| ID | 名称 | 时间 | 状态 |
|----|------|------|------|
| automation-1782799918979 | GEO热点选题采集 | 每天 8:00 | ACTIVE |
| automation-1782787999317 | GEO爆款选题 | 每天 10:55 | ACTIVE |

### 热点采集执行流程
```
第1轮: WebSearch 国内大厂（百度/字节/腾讯/阿里/DeepSeek/Kimi）
第2轮: WebSearch 国际大厂（OpenAI/Google/Microsoft/Meta/Apple/Anthropic）
第3轮: WebSearch 行业选题+GEO核心
第4轮: WebSearch 国家政策（gov.cn/工信部/网信办，放宽到30天）
第5轮: WebSearch 研报+白皮书（Gartner/IDC/艾瑞/信通院）
    ↓
WebFetch 逐条验证时效性和信源
    ↓
7维度评分（行业影响力25/商业价值20/时效性15/大厂15/热度10/独家10/可操作5）
    ↓
生成3个选题角度（面向谁/痛点/切入思路）
    ↓
JSON → save_topics.py → SQLite
```

### 评分等级
- S级 85+: 必做
- A级 70-84: 重点
- B级 55-69: 一般
- 55分以下: 不做

---

## 六、四大选题分类规则

| 分类 | 时间范围 | 典型信源 | 前端色系 |
|------|---------|----------|----------|
| 市场热点 | 近3天 | 科技媒体、大厂官方 | 红色 #dc2626 |
| 行业选题 | 近7天 | 公众号、36氪、虎嗅 | 紫色 #4f46e5 |
| 国家政策 | 近30天（长期保存） | gov.cn、新华社、工信部 | 橙色 #d97706 |
| 研报 | 近30天 | Gartner/IDC/艾瑞/信通院 | 绿色 #059669 |

### 分页规则
- 每页10条，按 `fetched_at DESC` 排序
- 今天不够10条自动往前补（昨天/前天...）
- 国家政策分类无时间限制（long_term_preserve）
- 列表中标注「今天」「昨天」日期分隔线

---

## 七、人机协作流程（用户操作）

### 热点趋势页
1. 查看4分类筛选的选题列表（分页瀑布流）
2. 点击"选此选题写文章"→弹窗确认
3. 选题卡片显示「用户名 已选题·时间」徽章，他人仍可选

### 写作工作台
1. 选题确认后自动跳转写作工作台
2. AI 生成初稿（目前手动触发，待接 WorkBuddy）
3. 在富文本编辑区修改内容
4. 点击"提交排版"→进入排版状态

### 文章管理
1. 查看所有文章，按状态筛选
2. 点击文章编辑，支持修改后保存
3. 确认排版后手动发布到公众号

### 数据分析
1. 查看阅读量/互动量趋势图
2. CSV 导入（从公众号后台导出）
3. 查看 AI 分析报告（含优化建议）

### 管理面板
- 用户管理：添加用户、切换角色（管理员/成员）
- 知识库管理：上传文件、查看现有条目

---

## 八、待完成任务

| 优先级 | 任务 | 状态 |
|--------|------|------|
| 🔴 高 | 其他4个专家提示词审核+创建（攥写/排版/数据分析/运营总监） | ⏳ |
| 🔴 高 | 创建 Team Expert "内容运营团队" | ⏳ |
| 🟡 中 | 将写作工作台的AI生成接入 WorkBuddy 专家 | ⏳ |
| 🟡 中 | 真正的内容知识库填充（产品定位、公司数据等） | ⏳ |
| 🟡 中 | CSV 导入功能完善 | ⏳ |
| 🟢 低 | 测试自动化真正跑通（等明天8:00验证） | ⏳ |
| 🟢 低 | 部署到 CloudStudio 让团队远程访问 | ⏳ |
| 🟢 低 | 添加新用户测试多人协作流程 | ⏳ |

---

## 九、关键架构决策记录

1. **非全自动**：人始终在环，Web是操作台，WorkBuddy是AI引擎
2. **共享SQLite**：Web和WorkBuddy之间的桥梁，不是分布式系统
3. **Flask-Login**：轻量认证，管理员可添加用户，角色分admin/member
4. **选题不互斥**：多人可选同一选题（GEO内容可多角度覆盖），显示标记即可
5. **国家政策长期保存**：政策类不随时间过期，不过滤天数
6. **分页瀑布流**：时间优先的排序，保证每页都有内容
7. **URL去重**：save_topics.py入库时检查source_url，避免重复
