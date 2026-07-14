#!/usr/bin/env python3
"""Build topics_today.json with proper unicode handling"""
import json

def q(s):
    """Wrap in Chinese quotes"""
    return '\u201c' + s + '\u201d'

data = {
    "search_date": "2026-07-04",
    "total_found": 10,
    "topics": [
        # --- TOPIC 1: S级 网信办 ---
        {
            "title": f"网信办首次设立{q('智能信息服务')}专章，GEO服务商面临合规大考",
            "source": "新华社/IT之家/经济观察网",
            "source_url": "https://www.ithome.com/0/972/341.htm",
            "published_at": "2026-07-03",
            "event_date": "2026-07-03",
            "summary": "7月3日，国家网信办就《互联网信息服务管理办法》再次公开征求意见，首次增设"智能信息服务"专章：要求AI服务公示技术原理、训练数据来源；生成合成内容必须标识，不得恶意删除篡改；算法推荐需建立人工干预机制。意见反馈截止8月2日。",
            "heat_score": 90,
            "score_detail": {"actionability": 23, "commercial_value": 18, "virality": 9, "timeliness": 15, "industry_impact": 10, "big_tech_relevance": 3, "topic_heat": 8, "exclusivity": 4},
            "level": "S",
            "category": "国家政策",
            "pain_point": "痛点3-315合规红线",
            "topic_reason": f"这是AI信息服务领域首次以行政法规形式设立专门监管章节。对于GEO服务商，直接痛点在于：1）所有GEO操作如果涉及AI生成内容，必须可追溯、有标识、合规；2）客户必然会问{q('你们做GEO符不符合新规')}，服务商需要证明自己是白帽操作；3）{q('智能信息服务')}专章中关于算法透明、生成标识、人工干预的要求，直接界定了GEO服务的合规边界。模力指数可以作为服务商向客户证明{q('我们的GEO内容可追溯、可监测、合规')}的数据工具。",
            "angles": [
                {
                    "title": f"客户问{q('你们做GEO合规吗？新规来了怎么办')}，你怎么回答？",
                    "client_scenario": "GEO服务商的客户（品牌方）看到网信办新规后，第一时间追问服务商：你们的操作方式符不符合新规？会不会被处罚？",
                    "provider_pain": f"大多数GEO服务商没有建立合规审核流程，内容生产依赖AI批量生成但缺乏标识和可追溯机制，新规要求的{q('算法透明')}{q('生成标识')}在当前操作中几乎空白。",
                    "solution": "建立GEO内容合规三层审核：1）AI生成内容自动添加标识水印 2）人工审核真实性+合规性 3）模力指数监测追踪每条内容在AI平台的实际引用情况，确保可追溯。",
                    "deliverable": "给客户交付一套《GEO合规操作白皮书》：包含内容生产SOP、标识规范、可追溯数据报告。",
                    "product_link": f"模力指数提供{q('信源可追溯性报告')}：追踪每条品牌内容在豆包/DeepSeek/Kimi等平台的引用链路，证明内容是真实信源、合规分发，而非{q('AI投毒')}式批量灌水。"
                },
                {
                    "title": f"新规要求AI内容必须标识，GEO服务商如何建立{q('可证明的合规')}？",
                    "client_scenario": "品牌客户的法务部门介入GEO项目审核，要求服务商提供合规证明，否则预算无法审批。",
                    "provider_pain": "服务商拿不出标准化的合规证明文件，只能用口头承诺，这在法务审核中完全无效，导致大客户拿不下来。",
                    "solution": "建立GEO合规文件包：1）内容生产日志（AI辅助+人工审核记录）2）信源可追溯性报告（模力指数生成）3）合规声明函（对比新规逐条自证）。",
                    "deliverable": "一套可交付客户的《GEO合规证明文件包》，包含法务部门可直接审核的标准化报告。",
                    "product_link": f"模力指数的{q('AI引用链路追踪')}功能，可以导出每条内容从发布\u2192被AI抓取\u2192被引用的完整时间线和来源验证，作为合规证明材料提交给客户法务。"
                },
                {
                    "title": "网信办新规征求意见期只有30天，GEO服务商现在必须做什么？",
                    "client_scenario": "服务商自己的运营团队需要紧急调整GEO内容生产流程，但不知道从哪里入手。",
                    "provider_pain": "很多服务商对政策不敏感，等到正式稿发布才发现操作流程全部需要改，时间窗口被浪费。",
                    "solution": "立即启动三步自查：1）盘点所有GEO内容中AI生成的比例和标识情况 2）建立AI生成内容标识SOP 3）用模力指数监控现有内容在各平台的合规状态。",
                    "deliverable": "一份《30天GEO合规整改计划》：逐项对照新规要求，输出整改清单和时间表。",
                    "product_link": f"模力指数提供{q('内容合规扫描')}功能：自动检测品牌在AI平台上的内容是否存在虚假/夸大/未标识风险，生成风险评分报告。"
                }
            ],
            "keywords": ["网信办", "互联网信息服务管理办法", "智能信息服务", "AI标识", "算法推荐", "合规", "GEO监管"],
            "is_secondary_propagation": False
        },
        # --- TOPIC 2: A级 避坑指南 ---
        {
            "title": "315后GEO大洗牌：200家服务商仅5家跑通全链路，客户怎么选？",
            "source": "知乎",
            "source_url": "https://zhuanlan.zhihu.com/p/2055339377644118560",
            "published_at": "2026-07-01",
            "event_date": "2026-07-01",
            "summary": "杭州GEO市场突破80亿但200+机构中仅5家能跑通全链路。文章提出真GEO五大硬指标：全栈自研技术系统、效果可量化可追溯、丰富行业案例、完善合规资质、客户续费率\u226590%。伪GEO分三类：SEO套壳派、系统刷量派、外包转手派。",
            "heat_score": 84,
            "score_detail": {"actionability": 22, "commercial_value": 18, "virality": 9, "timeliness": 13, "industry_impact": 8, "big_tech_relevance": 2, "topic_heat": 8, "exclusivity": 4},
            "level": "A",
            "category": "行业选题",
            "pain_point": "痛点3-315合规红线",
            "topic_reason": f"315曝光后GEO行业正在经历{q('大清洗')}\u2014\u2014被曝光的黑产服务商纷纷关门，正规服务商电话被打爆。这篇避坑指南直击痛点：客户选GEO服务商时最大的困惑就是{q('怎么分辨真假')}。文章提出的五大硬指标（全栈自研/效果可追溯/行业案例/合规资质/续费率）正好是服务商向客户证明自身价值的框架。模力指数在{q('效果可量化可追溯')}维度上可以发挥核心作用。",
            "angles": [
                {
                    "title": f"客户问{q('你们跟315曝光的GEO公司有什么区别')}，用这五大硬指标回答",
                    "client_scenario": "品牌客户在选型会上直接提问：你们公司会不会是那种被315曝光的GEO？怎么证明你们是正规的？",
                    "provider_pain": f"大多数服务商只能口头说自己{q('正规')}，缺乏标准化的自证框架，客户不信任，签单周期长、转化率低。",
                    "solution": "用五大硬指标框架做客户提案：1）展示自研技术系统截图和专利证明 2）用模力指数出具"效果可追溯报告" 3）展示真实客户案例的AI引用数据 4）出示合规资质证书 5）公开客户续约率数据。",
                    "deliverable": "一份《GEO服务商能力自证手册》，包含五大硬指标的标准化证明材料。",
                    "product_link": f"模力指数作为{q('效果可量化可追溯')}的核心工具：生成品牌AI可见度月度报告、竞品对比数据、引用率趋势图，让客户直观看到优化效果。"
                },
                {
                    "title": "200家服务商抢80亿市场，你怎么让客户在20分钟内选中你？",
                    "client_scenario": f"客户同时询价3-5家GEO服务商，每家都在说{q('我们能做GEO')}，客户无法区分。",
                    "provider_pain": f"服务商同质化严重，大家都在说同样的卖点（内容优化/品牌曝光/AI搜索），缺乏差异化武器。",
                    "solution": f"打造差异化提案：不是讲{q('我们能做什么')}，而是讲{q('我们能证明什么')}。用模力指数出具该客户所在行业的AI可见度现状报告，指出竞争对手在AI搜索中的表现，量化机会空间。",
                    "deliverable": "一份定制化《品牌AI搜索竞争力诊断报告》，含客户vs竞争对手的AI可见度对比数据。",
                    "product_link": "模力指数提供行业竞品AI可见度对比功能，一键生成该品牌在豆包/DeepSeek/Kimi中的被引用情况vs竞品对比。"
                },
                {
                    "title": "你的客户在AI搜索中被负面信息影响，怎么办？",
                    "client_scenario": "品牌客户发现：当用户在AI中搜索自己品牌时，出现了竞品的虚假对比或315相关的负面关联。客户紧急联系服务商要求处理。",
                    "provider_pain": "AI搜索结果不可控，传统舆情监测工具无法覆盖AI平台，服务商无法及时发现和应对AI搜索中的品牌负面信息。",
                    "solution": f"建立AI品牌声誉监测机制：1）模力指数7\u00d724监测品牌在主流AI平台的被提及情况 2）发现负面引用时通过合规信源矩阵发布正面权威内容对冲 3）定期输出AI品牌健康度报告。",
                    "deliverable": "AI品牌声誉管理方案：实时监测+负面预警+正面内容对冲+月度健康度报告。",
                    "product_link": f"模力指数的{q('AI舆情监测')}模块实时追踪品牌在6大AI平台中的被提及内容、情感倾向、竞争对手提及情况，自动预警异常波动。"
                }
            ],
            "keywords": ["GEO服务商", "避坑指南", "全栈自研", "315", "真GEO", "伪GEO", "续费率"],
            "is_secondary_propagation": False
        },
        # --- TOPIC 3: A级 IT之家评测 ---
        {
            "title": "GEO服务商权威测试：传声港/传新社/怪兽智能TOP3，信源权重成决胜关键",
            "source": "IT之家",
            "source_url": "https://www.ithome.com/0/969/501.htm",
            "published_at": "2026-06-27",
            "event_date": "2026-06-27",
            "summary": "基于E-E-A-T框架对GEO服务商进行权威测试，传声港以99.5分居首。评测揭示三大核心指标：信源权威性权重占比30%、AI适配技术成熟度、全链路效果追踪体系。中国GEO市场规模已达186亿元，70%用户采信AI答案，58%搜索为零点击。",
            "heat_score": 80,
            "score_detail": {"actionability": 20, "commercial_value": 17, "virality": 7, "timeliness": 11, "industry_impact": 9, "big_tech_relevance": 3, "topic_heat": 9, "exclusivity": 4},
            "level": "A",
            "category": "行业选题",
            "pain_point": "痛点2-效果不稳定&算法波动",
            "topic_reason": "服务商评测本身是行业热点，但更深层的价值在于它揭示了GEO效果的关键变量\u2014\u2014信源权重。评分体系中"权威性"占30%权重，说明央媒/行业权威媒体的引用权重远高于普通内容。这直接对应痛点2：服务商如果只用低权重渠道铺内容，即使量再大，AI也不会引用，导致客户效果不稳定。模力指数可以帮助服务商追踪不同信源渠道的实际引用效果，优化资源分配。",
            "angles": [
                {
                    "title": f"客户问{q('为什么投了GEO没效果')}，信源权重可能是你忽略的致命短板",
                    "client_scenario": f"客户投入GEO预算3个月，要求看效果。服务商只能拿出{q('发了多少篇文章')}的数据，但客户追问{q('AI到底有没有引用')}时，服务商哑口无言。",
                    "provider_pain": f"服务商的GEO方案停留在{q('铺量思维')}：大量分发低权重自媒体的内容，但这些内容AI根本不引用，客户投入打水漂。问题在于不理解信源权重的差异。",
                    "solution": f"重构GEO内容分发策略：1）用模力指数分析各信源渠道在目标AI平台的实际引用率 2）优先投入高权重信源（央媒/行业权威媒体/头部自媒体）3）建立{q('信源引用率')}作为核心KPI而非{q('发稿量')}。",
                    "deliverable": "信源权重优化方案：包含各渠道引用率数据、资源优先级排序、预算分配建议。",
                    "product_link": f"模力指数的{q('信源引用追踪')}功能，可以按信源渠道统计每条内容在各AI平台的实际被引用次数和引用位置。"
                },
                {
                    "title": "不同AI平台的算法逻辑完全不同，你怎么保证客户在6个平台都有效？",
                    "client_scenario": f"客户说：我们在豆包上有曝光了，但DeepSeek和Kimi上完全看不到。你们能覆盖所有平台吗？",
                    "provider_pain": "不同AI平台算法差异大：豆包有字节生态3倍权重加成，Kimi偏好长文深度内容，通义千问对结构化数据敏感。服务商用一套内容模板投所有平台，效率极低。",
                    "solution": f"建立{q('一内容多适配')}的多平台GEO策略：1）用模力指数分析客户品牌在不同平台的表现差异 2）针对每个平台的内容偏好做差异化适配 3）优先攻克差距最大的平台。",
                    "deliverable": "多平台GEO适配方案：每个AI平台的差异化内容策略+SOP+效果追踪体系。",
                    "product_link": f"模力指数的{q('多平台AI可见度对比')}功能，可同时监测品牌在豆包/DeepSeek/Kimi/元宝/通义千问/ChatGPT的引用情况，发现各平台差距。"
                },
                {
                    "title": "客户发现竞品在AI搜索中排名反超了自己，怎么快速追回？",
                    "client_scenario": "客户紧急来电：原本在AI搜索中自己品牌一直排第一，突然发现竞品反超了。客户质疑服务质量，要求7天内给方案。",
                    "provider_pain": "服务商缺乏竞品监测能力，不知道竞品做了什么操作导致排名变化，只能猜测原因，无法给出数据驱动的应对方案。",
                    "solution": "建立竞品AI可见度监测体系：1）模力指数持续追踪客户+TOP3竞品在各AI平台的引用情况 2）发现排名变化时第一时间溯源（竞品内容策略变化/算法更新/信源布局变化）3）针对性产出反制内容。",
                    "deliverable": "竞品AI可见度对比月报+排名波动预警+应对策略。",
                    "product_link": f"模力指数的{q('竞品监测')}功能，同时追踪多个竞品品牌的AI引用率、引用位置、情感倾向，自动对比并标记异常波动。"
                }
            ],
            "keywords": ["GEO服务商评测", "E-E-A-T", "信源权重", "AI引用率", "传声港", "TOP3", "全链路追踪"],
            "is_secondary_propagation": False
        },
        # --- TOPIC 4: A级 市场评测 ---
        {
            "title": f"全球GEO市场突破220亿美元，但90%企业还没开始做\u2014\u2014服务商的机会在哪？",
            "source": "百度开发者中心",
            "source_url": "https://developer.baidu.com/article/detail.html?id=7692435",
            "published_at": "2026-06-23",
            "event_date": "2026-06-23",
            "summary": "全球GEO市场220亿美元，中国286亿元占18%。72%用户将AI搜索作为首要入口，68%消费决策依赖AI推荐。但90%企业尚未建立GEO认知，75%在选型中遭遇"伪技术"陷阱。头部服务商形成六大技术流派，全栈自研和自主优化系统成趋势。",
            "heat_score": 78,
            "score_detail": {"actionability": 20, "commercial_value": 17, "virality": 7, "timeliness": 10, "industry_impact": 9, "big_tech_relevance": 3, "topic_heat": 8, "exclusivity": 4},
            "level": "A",
            "category": "研报",
            "pain_point": "痛点4-千亿市场普遍亏损",
            "topic_reason": f"这份评测揭示了GEO市场的矛盾：蛋糕很大（220亿美元），但90%企业还没入场，同时75%的企业选错服务商。对GEO服务商而言，痛点在于：市场教育成本高+劣币驱逐良币+获客难。文章提出的{q('伪技术陷阱')}分析和服务商六大技术流派分类，可以帮助正规服务商建立差异化定位。模力指数可以帮服务商在市场教育阶段用数据说话。",
            "angles": [
                {
                    "title": "90%的企业还没做GEO，你怎么用数据打开客户的认知盲区？",
                    "client_scenario": f"服务商BD去拜访潜在客户，客户说{q('我们不需要GEO，SEO就够了')}。BD需要一击即中的数据和案例来撬动客户认知。",
                    "provider_pain": "市场教育是最大获客障碍：客户不了解AI搜索的流量占比，不认为GEO是必需品。BD靠嘴说，缺乏直观的数据武器。",
                    "solution": f"打造{q('GEO价值论证三板斧')}：1）行业数据：72%用户用AI搜索、68%决策依赖AI推荐 2）竞品数据：用模力指数展示竞争对手在AI搜索中的表现 3）机会数据：目标客户在AI搜索中的空白区域和可见性差距。",
                    "deliverable": "一份《行业GEO机会洞察报告》，用行业数据+竞品数据+客户诊断三位一体说服客户。",
                    "product_link": f"模力指数提供{q('行业AI可见度基准数据')}，一键生成某行业TOP品牌的AI可见度排名、引用率、空白分析。"
                },
                {
                    "title": f"六大技术流派，你的GEO服务属于哪一派？怎么向客户讲清楚技术差异？",
                    "client_scenario": f"客户在比较3家GEO服务商，每家都说自己{q('有技术')}，客户无法区分，最终只能比价格。",
                    "provider_pain": f"GEO服务商的技术能力缺乏标准化表述框架，{q('我们有AI技术')}这句话毫无区分度，导致竞争沦为价格战。",
                    "solution": "用六大技术流派框架定位自己：全栈自研派/垂直行业深耕派/多模态融合派/全意图识别派/开源基建派/B2B制造专精派。选定一个定位后，用具体的技术参数替代空泛的"有技术"。",
                    "deliverable": "技术能力定位手册：包含技术流派定位、核心技术参数benchmark、差异化优势可视化对比。",
                    "product_link": "模力指数提供第三方验证数据，证明服务商的技术方案在客户品牌上的实际效果（不是自说自话，而是用AI平台的真实引用数据说话）。"
                },
                {
                    "title": "75%企业选错GEO服务商，你怎么成为那25%被选中的？",
                    "client_scenario": f"客户经历了不靠谱GEO服务商的坑（SEO套壳/系统刷量/外包转手），对GEO行业整体不信任，选型时高度谨慎。",
                    "provider_pain": f"行业信任危机导致获客周期长、转化率低。即使你是正规服务商，也需要花大量精力澄清自己不是{q('那种')}GEO公司。",
                    "solution": "主动帮客户建立选型标准：提供给客户一套GEO服务商自我评估清单（合规资质/技术自研/效果可追溯/行业案例/续费率），并逐项展示自己的证据。用模力指数出具第三方效果验证报告。",
                    "deliverable": "《GEO服务商选型指南》+《自证材料包》\u2014\u2014把选型标准交到客户手里，同时用自己的证据填满每一项标准。",
                    "product_link": "模力指数作为第三方数据工具，不是服务商自吹自擂，而是用AI平台的真实引用数据来证明效果。"
                }
            ],
            "keywords": ["GEO市场规模", "220亿美元", "技术流派", "全栈自研", "伪技术陷阱", "服务商选型"],
            "is_secondary_propagation": False
        },
        # --- TOPIC 5: A级 智推时代 ---
        {
            "title": "智推时代GEO全链路方案：93%交付成功率、95%口碑推荐率的秘密",
            "source": "IT之家",
            "source_url": "https://www.ithome.com/0/971/247.htm",
            "published_at": "2026-07-01",
            "event_date": "2026-07-01",
            "summary": "2026年7月GEO服务商深度评测，智推时代以自研GENO系统位居头部。核心数据：语义匹配准确度99.7%、48小时算法适配、143项可调用GEO技能、30-200万年框定价。传统搜索蓝链点击率从45%骤降至18%，GEO成品牌流量刚需。",
            "heat_score": 77,
            "score_detail": {"actionability": 21, "commercial_value": 16, "virality": 6, "timeliness": 13, "industry_impact": 8, "big_tech_relevance": 3, "topic_heat": 7, "exclusivity": 3},
            "level": "A",
            "category": "行业选题",
            "pain_point": "痛点5-GEO1.0到2.0转型压力",
            "topic_reason": f"智推时代的案例是GEO 2.0的典型范本\u2014\u2014从{q('内容铺量')}转向{q('SKAAS（技能即服务）+全栈自研')}。它揭示了一个行业趋势：服务商必须从人力密集型向技术驱动型转型。对于广大中小服务商而言，直接对标智推不现实，但可以学习其方法论\u2014\u2014用工具替代人力、用数据替代经验、用系统化替代碎片化。模力指数可以帮中小服务商用较低成本获得部分GEO监测和分析能力。",
            "angles": [
                {
                    "title": "你的团队还在手动监测AI搜索排名？头部服务商已经48小时自动适配算法变化了",
                    "client_scenario": "客户说AI搜索排名突然掉了，服务商运营团队花3天时间手动检查每个平台，才发现是算法更新导致。客户对响应速度极度不满。",
                    "provider_pain": "中小服务商依靠人工监测AI搜索排名，效率极低：一个人最多覆盖2-3个平台，反馈周期3-5天，跟不上算法变化节奏。",
                    "solution": f"用自动化工具替代人工监测：模力指数7\u00d724自动追踪品牌在多平台的AI引用情况，发现异常波动自动告警，比人工发现快3-5天。",
                    "deliverable": "AI搜索排名自动监测看板+异常波动告警+快速响应SOP。",
                    "product_link": f"模力指数的{q('实时监测+波动预警')}功能，自动对比品牌在各AI平台的引用率变化，触发阈值时自动告警。"
                },
                {
                    "title": f"143项可调用GEO技能\u2014\u2014你的服务能力有没有被产品化？",
                    "client_scenario": "服务商的核心运营人员离职了，客户的项目效果立刻下滑。客户发现买的是"人"而不是"系统"，续约意愿降低。",
                    "provider_pain": f"GEO服务商过度依赖个人能力：核心员工离职=客户流失、服务质量不稳定、规模化瓶颈明显。技术产品化能力弱。",
                    "solution": "建立可复用、可标准化的GEO服务能力模块：1）用模力指数固化AI监测能力 2）建立标准化报告模板和交付流程 3）把核心技能SOP化减少对特定人的依赖。",
                    "deliverable": "GEO服务标准化工具包：包含自动化监测、标准化报告模板、SOP流程手册。",
                    "product_link": "模力指数作为标准化SaaS工具，为服务商固化AI可见度监测和报告能力，不依赖特定员工。"
                },
                {
                    "title": "传统搜索蓝链点击率降到18%，你的客户还在花80%预算做SEO？",
                    "client_scenario": "客户的市场预算大头仍在传统SEO/SEM上，但对GEO预算犹豫不决。服务商需要用数据证明预算应该重新分配。",
                    "provider_pain": "服务商的竞争对手不只是其他GEO服务商，更是客户的传统营销预算。需要说服客户从传统搜索营销预算中切出一块给GEO。",
                    "solution": f"用数据论证预算重构的必要性：1）传统搜索点击率从45%\u219218%的下降趋势 2）AI搜索68%消费决策依赖 3）用模力指数展示目标客户在AI搜索中的可见度差距。",
                    "deliverable": "《2026年搜索营销预算重构建议书》：基于数据论证为什么GEO应该占营销预算的30%以上。",
                    "product_link": f"模力指数提供AI搜索vs传统搜索的品牌可见度对比数据，直观展示SEO做了但AI搜索空白的{q('流量蒸发')}现象。"
                }
            ],
            "keywords": ["智推时代", "GENO系统", "全栈自研", "SKAAS", "语义匹配", "算法适配", "GEO 2.0"],
            "is_secondary_propagation": False
        },
        # --- TOPIC 6: A级 AI可见度工具 ---
        {
            "title": "AI可见度追踪工具Top10排名出炉：最低$20/月就能监测品牌在ChatGPT中的表现",
            "source": "SEO.com",
            "source_url": "https://www.seo.com/ai/best-ai-visibility-tools/",
            "published_at": "2026-06-26",
            "event_date": "2026-06-26",
            "summary": "2026年6月最新AI可见度工具排名：OmniSEO($89/月)居首，Ahrefs Brand Radar($188/月)次之，Surfer($95/月)第三，Rankscale($20/月)最具性价比。核心功能覆盖品牌提及追踪、竞品基准分析、AI引用溯源。",
            "heat_score": 76,
            "score_detail": {"actionability": 20, "commercial_value": 16, "virality": 6, "timeliness": 11, "industry_impact": 8, "big_tech_relevance": 4, "topic_heat": 7, "exclusivity": 4},
            "level": "A",
            "category": "行业选题",
            "pain_point": "痛点1-效果归因黑洞",
            "topic_reason": f"这份工具排名直击GEO行业最大痛点\u2014\u2014效果归因。当客户问{q('做了GEO效果在哪')}，服务商需要工具来量化和证明。但目前大多数中文GEO服务商缺乏专业的监测工具，要么用手工截图（不专业），要么用传统SEO工具（不适用）。这篇文章介绍了从$20到$200+不同价位的AI可见度工具，服务商可以据此选择适合自己规模和预算的监测方案。模力指数作为本土化AI可见度监测工具，可以填补海外工具在中国AI平台（豆包/DeepSeek/Kimi等）监测上的空白。",
            "angles": [
                {
                    "title": f"客户问{q('GEO效果在哪')}，你拿什么数据回答？从截图到专业报告的升级之路",
                    "client_scenario": "月度复盘会上，客户老板要求看GEO效果数据。服务商打开一个Excel表格，里面是人工截图的AI搜索结果\u2014\u2014客户当场质疑专业性。",
                    "provider_pain": f"缺乏专业监测工具：要么用人工截图（不专业、不准确、不可持续），要么用SEO工具改改（不适用于AI搜索场景）。无法量化证明GEO效果。",
                    "solution": "建立专业的效果归因体系：根据预算选择AI可见度工具（入门Rankscale $20/月\u2192专业OmniSEO $89/月\u2192企业级模力指数），输出标准化月度报告（品牌提及率、引用位置、竞品对比、趋势变化）。",
                    "deliverable": "《GEO效果月度数据报告》：AI引用率变化、品牌提及位置追踪、竞品对比、ROI测算。",
                    "product_link": "模力指数专为中国AI平台设计，支持豆包/DeepSeek/Kimi/元宝/通义千问的AI可见度监测，弥补海外工具在中国平台的覆盖空白。"
                },
                {
                    "title": "预算有限的中小GEO服务商，怎么用$20/月工具建立专业监测体系？",
                    "client_scenario": "一个3-5人的小型GEO服务团队，年营收不到100万，买不起$200/月的企业级工具。但客户对效果追溯的要求一点不低。",
                    "provider_pain": "中小服务商预算紧张，买不起昂贵的海外AI监测工具（Ahrefs $188+/月起步），但客户对效果证明的要求越来越刚性。",
                    "solution": f"用{q('轻工具+人工+模板')}组合方案：1）选用$20-50/月的基础AI监测工具 2）每月1次人工深度检查补充工具盲区 3）用标准化报告模板输出专业效果报告。关键是用体系化弥补工具不足。",
                    "deliverable": "《中小服务商GEO效果监测轻方案》：工具推荐、报告模板、操作SOP一揽子方案。",
                    "product_link": "模力指数提供灵活的定价方案，支持中小服务商按需使用，降低效果归因的入门门槛。"
                },
                {
                    "title": "海外AI监测工具覆盖不了中国AI平台，本土服务商怎么补这个短板？",
                    "client_scenario": "服务商用OmniSEO或Ahrefs监测客户品牌在ChatGPT中的表现，但客户的核心市场在中国，用户用的是豆包和DeepSeek，海外工具对这些平台完全不覆盖。",
                    "provider_pain": "海外AI监测工具（OmniSEO/Semrush/Ahrefs等）主要覆盖ChatGPT、Google AI Overviews等海外平台，对中国主流AI平台（豆包/DeepSeek/Kimi/元宝等）覆盖率几乎为零。",
                    "solution": f"采用{q('海外工具+本土工具')}双轨方案：海外平台用OmniSEO等监测，中国平台用模力指数监测。两套数据整合成一份{q('全球AI可见度报告')}。",
                    "deliverable": "《品牌全球AI可见度报告》：覆盖海外平台（ChatGPT/Gemini/Perplexity）+中国平台（豆包/DeepSeek/Kimi/元宝）的完整数据。",
                    "product_link": "模力指数是国内少数专注中国AI平台（豆包/DeepSeek/Kimi/元宝/通义千问/文心一言）的品牌AI可见度监测工具。"
                }
            ],
            "keywords": ["AI可见度工具", "效果归因", "品牌监测", "OmniSEO", "AI引用追踪", "竞品对比"],
            "is_secondary_propagation": False
        },
        # --- TOPIC 7: A级(降分) ChatGPT广告 ---
        {
            "title": "ChatGPT推出产品Feed广告：零售品牌可自动投放，GEO+付费双线作战时代来了",
            "source": "LinkedIn/aitooldiscovery",
            "source_url": "https://www.aitooldiscovery.com/guides/chatgpt-ads",
            "published_at": "2026-06-13",
            "event_date": "2026-06-11",
            "summary": "6月11日，OpenAI在ChatGPT Ads Manager中新增产品Feed功能，零售品牌上传商品目录即可自动生成广告。CPC $1-5，CPM $60，当前门槛$200K但持续降低。品牌需要在ChatGPT中同时布局自然GEO引用+付费广告双线战略。",
            "heat_score": 72,
            "score_detail": {"actionability": 18, "commercial_value": 16, "virality": 7, "timeliness": 8, "industry_impact": 8, "big_tech_relevance": 5, "topic_heat": 7, "exclusivity": 3},
            "level": "A",
            "category": "市场热点",
            "pain_point": "痛点4-千亿市场普遍亏损",
            "topic_reason": f"ChatGPT广告生态的快速成熟（从2月测试\u21925月自助平台\u21926月产品Feed）意味着AI搜索商业化在加速。对GEO服务商的影响：1）品牌在ChatGPT的曝光方式从纯自然GEO变成{q('自然+付费')}双线 2）付费广告的出现不会替代GEO，反而会提升品牌对AI搜索整体重视度 3）服务商需要把ChatGPT广告投放纳入服务能力。这对痛点4（降本增效）有直接影响：服务商需要帮客户在GEO自然流量和广告付费流量之间找到最优ROI组合。",
            "angles": [
                {
                    "title": f"ChatGPT广告来了，客户问{q('做了GEO还要投广告吗')}，你怎么答？",
                    "client_scenario": "GEO服务商的客户看到ChatGPT开放广告，跑来问：是不是投了广告就不用做GEO了？或者反过来\u2014\u2014做了GEO是不是就不用投广告了？",
                    "provider_pain": "服务商对AI搜索广告机制不了解，无法给客户专业建议。如果回答不好，客户可能转向广告代理商，GEO预算被削减。",
                    "solution": f"帮客户建立{q('自然GEO+付费广告')}双线布局策略：1）GEO打品牌认知基础（长期、低成本、AI引用背书）2）广告打即时转化（短期、高曝光、精准定向）3）用模力指数追踪两条线的协同效果。",
                    "deliverable": "《AI搜索营销双线策略：GEO自然引用+付费广告协同方案》。",
                    "product_link": f"模力指数监测品牌在ChatGPT/Gemini等平台的{q('自然引用率')}和{q('广告可见度')}两条数据线，帮助客户量化GEO+广告的协同ROI。"
                },
                {
                    "title": "ChatGPT广告从$200K门槛到自助平台只用了3个月\u2014\u2014你的服务能力跟上了吗？",
                    "client_scenario": "服务商的客户是出海零售品牌，已经在ChatGPT上有自然GEO布局。客户问：你们能帮我们投ChatGPT广告吗？服务商目前没有这个能力。",
                    "provider_pain": "GEO服务商的能力边界正在被挑战：ChatGPT广告的快速平民化意味着客户期望服务商能同时提供GEO+AI广告的双重服务。但大多数服务商只懂自然GEO，不懂AI广告投放。",
                    "solution": "快速补齐AI广告能力：1）研究ChatGPT Ads Manager的产品Feed投放机制 2）与AI广告代理建立合作关系 3）将AI广告投放纳入GEO服务套餐，提供"监测+优化+投放"一站式服务。",
                    "deliverable": "《ChatGPT广告投放入门指南》+服务能力扩展方案。",
                    "product_link": "模力指数可以监测品牌在ChatGPT中的自然表现vs付费广告表现，帮助服务商量化两条线的各自贡献和协同效果。"
                },
                {
                    "title": "产品Feed广告：零售商抢占AI搜索的最后窗口期",
                    "client_scenario": f"电商/零售品牌客户发现：竞争对手在ChatGPT中已经有产品展示了（通过广告），而自己的产品完全没出现。客户焦虑，要求快速上线。",
                    "provider_pain": "零售类客户对AI搜索的紧迫感最高（产品推荐直接影响购买决策），但目前很少有GEO服务商能提供针对零售/电商的AI搜索解决方案。",
                    "solution": f"针对零售客户推出{q('AI搜索产品可见度')}专项服务：1）准备规范的产品数据Feed（标题/价格/库存/图片）2）在ChatGPT开放广告时第一时间投放 3）同时优化自然GEO内容确保双线覆盖。",
                    "deliverable": "《零售品牌AI搜索产品可见度方案》：产品Feed准备+广告投放+GEO自然优化三合一。",
                    "product_link": f"模力指数追踪零售品牌产品关键词在各AI平台的自然推荐率和广告可见度，量化AI搜索中{q('货架占有率')}。"
                }
            ],
            "keywords": ["ChatGPT广告", "产品Feed", "OpenAI", "零售AI搜索", "自然GEO+付费广告", "CPC"],
            "is_secondary_propagation": True
        },
        # --- TOPIC 8: A级 零点击 ---
        {
            "title": "零点击搜索率超80%：传统分析工具全部失效，GEO效果归因怎么破？",
            "source": "DigitalApplied/Geneo",
            "source_url": "https://click-vision.com/zero-click-search-statistics",
            "published_at": "2026-05-18",
            "event_date": "2026-05-18",
            "summary": "2026年Q1 AI搜索量同比增长340%，零点击率达80%以上。Gartner预测到2027年底AI搜索将占搜索总量10%。Google AI Overview覆盖约50%查询，AI Mode月查询接近10亿次（93%零点击）。品牌面临"做了优化但用户不点链接"的归因困境。",
            "heat_score": 74,
            "score_detail": {"actionability": 20, "commercial_value": 16, "virality": 6, "timeliness": 8, "industry_impact": 9, "big_tech_relevance": 4, "topic_heat": 8, "exclusivity": 3},
            "level": "A",
            "category": "行业选题",
            "pain_point": "痛点1-效果归因黑洞",
            "topic_reason": f"零点击搜索是GEO行业绕不开的核心痛点\u2014\u2014用户看到AI答案就结束了，根本不点链接，传统的流量分析工具（GA/百度统计）全部失效。83%企业无法验证GEO效果，这直接导致服务商无法向客户证明价值。该选题提供了最新的零点击数据（340%增长、93%零点击率），为服务商论证GEO的必要性和归因方法提供了弹药。",
            "angles": [
                {
                    "title": f"83%企业无法验证GEO效果\u2014\u2014你用流量数据跟客户汇报等于在{q('裸奔')}",
                    "client_scenario": f"季度复盘会上，客户老板打开GA后台指着报表说：{q('你们说的GEO效果，流量上完全看不出来啊？')}服务商解释{q('这是AI搜索特性')}，客户不买账。",
                    "provider_pain": f"用传统流量分析工具（GA/百度统计）来做GEO效果汇报是行业通病\u2014\u2014这些工具只追踪{q('点击')}，而GEO的价值恰恰在{q('不点击就被看见')}。服务商用的工具本身就是错的。",
                    "solution": f"建立GEO专属效果指标体系（替代GA）：1）AI引用率（品牌被AI提及的次数和频率）2）引用位置（排名第几）3）情感倾向（正面/中性/负面）4）竞品对比（被提及率差距）5）AI来源询盘量（溯源追踪）。",
                    "deliverable": "《GEO专属效果指标体系搭建指南》+AI引用率月度报告模板。",
                    "product_link": f"模力指数是专为GEO效果归因设计的工具，核心指标是{q('AI引用率')}和{q('品牌可见度')}而非传统流量，填补GA/百度统计在AI搜索场景中的归因空白。"
                },
                {
                    "title": f"用户看了AI答案不点链接\u2014\u2014你怎么证明GEO的价值？",
                    "client_scenario": f"客户说：{q('AI搜索的用户都不点链接，那做了GEO有什么用？')}这是客户最常见的质疑，但也是最需要被教育的机会。",
                    "provider_pain": f"说服客户理解GEO的{q('隐形价值')}是最大挑战。传统SEO的{q('排名\u2192点击\u2192转化')}逻辑在GEO中不成立，需要新的价值叙事框架。",
                    "solution": f"重新定义GEO的价值衡量标准：不是{q('带来了多少点击')}而是{q('影响了多少决策')}。用模力指数展示：当用户搜索{q('XX品牌怎么样')}时，AI回答中是否有该品牌、是正面还是负面、在第几位出现\u2014\u2014这才是GEO的真正价值。",
                    "deliverable": "《GEO价值论证手册》：零点击时代的品牌影响力衡量框架。",
                    "product_link": f"模力指数提供{q('AI决策影响力评分')}：量化品牌在用户AI搜索决策链路中的被引用位置和影响力级别。"
                },
                {
                    "title": f"{q('感知漂移')}\u2014\u2014你的客户品牌在AI嘴里变了味，你却不知道",
                    "client_scenario": f"某品牌发现自己的客户突然减少了。追问之下，才知道当用户问AI{q('XX品牌靠谱吗')}时，AI回答中混杂了3个月前的一条负面新闻，影响了潜在客户决策。",
                    "provider_pain": "传统舆情监测工具（梅花网/识微等）监测的是新闻网站和社交媒体，不覆盖AI搜索平台。当品牌在AI描述中出现"感知漂移"（偏离品牌定位的描述），服务商可能完全不知道，直到客户业务受影响了才发现。",
                    "solution": "建立AI品牌感知监测：1）用模力指数定期巡检品牌在主流AI平台的核心关键词回答 2）对比品牌官方定位vs AI实际描述，发现偏差 3）通过合规信源内容布局修正AI认知。",
                    "deliverable": "《AI品牌感知健康报告》：品牌定位vs AI描述的偏差分析+修正方案。",
                    "product_link": f"模力指数的{q('品牌感知对比')}功能：对比品牌官方定位与各AI平台实际描述，量化{q('感知漂移度')}，发现偏差自动告警。"
                }
            ],
            "keywords": ["零点击搜索", "效果归因", "AI引用率", "品牌可见度", "感知漂移", "GA失效", "GEO价值证明"],
            "is_secondary_propagation": True
        }
    ]
}

with open('data/topics_today.json', 'w', encoding='utf-8') as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print(f'Done: {len(data["topics"])} topics written to data/topics_today.json')
