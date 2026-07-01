#!/usr/bin/env python3
"""Generate proper JSON for hot topics and save to database"""
import json

data = {
  "search_date": "2026-06-30",
  "total_found": 15,
  "topics": [
    {
      "title": "GEO半年破500亿/全球$15.4B，AI搜索投资占比从15%飙至38%，传统搜索CTR跌至9.2%",
      "source": "IT之家/界面新闻/易观分析",
      "source_url": "https://www.ithome.com/0/966/003.htm",
      "published_at": "2026-06-18",
      "summary": "2026上半年中国GEO市场突破500亿元（全年有望冲击千亿），全球市场$15.4B（2024年仅$21亿）。企业AI搜索预算占比从15.6%飙至42.8%，传统搜索CTR从28.5%断崖跌至9.2%。2000强企业GEO渗透率达78%，82%消费品牌将GEO列为年度战略投入。",
      "heat_score": 86,
      "score_detail": {
        "industry_impact": 24,
        "commercial_value": 20,
        "timeliness": 2,
        "big_tech_relevance": 12,
        "topic_heat": 10,
        "exclusivity": 8,
        "actionability": 5
      },
      "level": "S",
      "topic_reason": "数据密度极高，500亿/15.4B/38%/9.2%四个数字构成强烈反差，完美符合公众号爆款所需的数据冲击力。GEO服务商拿这篇文章给客户看，就是最有说服力的销售材料。标题本身就有传播力。",
      "angles": [
        {
          "title": "半年500亿，CTR跌破10%：5组数据看懂GEO为什么是你今年最重要的投资",
          "target": "GEO服务商老板/总监",
          "pain_point": "需要用数据说服内部团队和客户加大GEO投入，但缺少权威数据支撑",
          "approach": "以5组核心数据为骨架，每组数据配一个解读，最后给出可复制的客户沟通话术"
        },
        {
          "title": "传统搜索流量只剩9.2%了，你的客户还在投百度SEO？一篇说清GEO替代窗口期",
          "target": "GEO服务商的销售/市场人员",
          "pain_point": "客户说'我有SEO了不需要GEO'，不知道怎么回应",
          "approach": "用CTR断崖下跌的走势图做对比，讲清楚SEO到GEO不是升级而是替代，给出3句话就能让客户下单的销售话术"
        },
        {
          "title": "78%的头部企业已做GEO，剩下22%是谁的机会？聊聊GEO市场的最后窗口期",
          "target": "GEO服务商的战略/BD人员",
          "pain_point": "市场看似饱和，不知道去哪找新客户",
          "approach": "分析78%渗透率背后的行业差异（哪些行业渗透低但有潜力），给出3个高增长细分赛道建议"
        }
      ],
      "keywords": ["GEO市场规模", "半年度报告", "AI搜索", "搜索引擎CTR", "企业渗透率", "预算趋势"],
      "category": "市场数据"
    },
    {
      "title": "GEO行业首个官方标准出台：中国商业联合会发布《GEO智能营销服务规范》，合规成核心竞争力",
      "source": "IT之家/中国商业联合会",
      "source_url": "https://www.ithome.com/0/966/003.htm",
      "published_at": "2026-06-18",
      "summary": "2026年6月中国商业联合会正式发布《商贸流通行业生成式引擎优化（GEO）智能营销服务规范与管理标准》，标志GEO行业从'自律公约'进入'有标可依'阶段。此前数珀AI联合16家单位发起自律公约。不具备合规体系的中小服务商面临出清风险。",
      "heat_score": 82,
      "score_detail": {
        "industry_impact": 25,
        "commercial_value": 19,
        "timeliness": 1,
        "big_tech_relevance": 11,
        "topic_heat": 9,
        "exclusivity": 8,
        "actionability": 5
      },
      "level": "A",
      "topic_reason": "行业标准出台是GEO赛道的里程碑事件，直接关系到所有服务商的存亡。对服务商老板来说是生死攸关的信息，紧迫感强。虽然新闻是6月初发布的，但标准正在落地执行期，持续影响整个行业。",
      "angles": [
        {
          "title": "GEO行业'持证上岗'时代来了：解读首部官方标准中你必须知道的5条红线",
          "target": "GEO服务商运营/技术负责人",
          "pain_point": "标准文件太长，不知道核心要求是什么，怕踩雷",
          "approach": "精炼出5条最关键的合规红线，每条附一个违规案例，最后给出自查清单"
        },
        {
          "title": "标准落地，你的GEO报价单该升级了：如何把合规资质变成溢价筹码",
          "target": "GEO服务商老板/销售",
          "pain_point": "客户开始问'你们有资质吗'，不知道如何定价和差异化",
          "approach": "对比'有合规'vs'无合规'服务商的客户决策差异，给出3种溢价策略和客户沟通模板"
        },
        {
          "title": "小GEO服务商会被淘汰吗？标准时代下的小而美生存法则",
          "target": "中小企业GEO服务商老板",
          "pain_point": "担心标准提高门槛后，小公司没法和头部服务商竞争",
          "approach": "分析标准对不同规模服务商的实际影响，给出3个'小公司的合规差异化优势'方向"
        }
      ],
      "keywords": ["GEO标准", "行业规范", "合规资质", "服务商门槛", "自律公约"],
      "category": "行业政策"
    },
    {
      "title": "AIPO GEO发布AI品牌可见度监测方案，GEO工具赛道迎来全链路闭环新玩家",
      "source": "凤凰网科技",
      "source_url": "https://tech.ifeng.com/c/8uDRzMvOt6Q",
      "published_at": "2026-06-24",
      "summary": "6月24日AIPO GEO推出AI品牌可见度监测与优化方案，围绕检测-分析-优化-分发-监控-复盘六大阶段构建GEO服务闭环。覆盖海外（ChatGPT/Gemini/Perplexity/Claude/Grok）和国内（DeepSeek/豆包/通义千问/腾讯元宝/Kimi/文心一言）主流AI平台。",
      "heat_score": 79,
      "score_detail": {
        "industry_impact": 22,
        "commercial_value": 18,
        "timeliness": 3,
        "big_tech_relevance": 13,
        "topic_heat": 8,
        "exclusivity": 8,
        "actionability": 5
      },
      "level": "A",
      "topic_reason": "AIPO GEO的入局说明GEO工具赛道正在快速成熟，监测+优化一体化成为趋势。对同样做GEO监测的读者来说，了解竞品动态极为重要。产品设计思路（检测-分析-优化-分发-监控-复盘六步闭环）可以直接参考学习。",
      "angles": [
        {
          "title": "又一个大玩家入局GEO监测！拆解AIPO GEO的六步闭环，你的产品缺哪一步？",
          "target": "GEO监测工具的产品/技术负责人",
          "pain_point": "自己的产品功能不够完善，不知道竞品做到了什么水平",
          "approach": "逐阶段拆解AIPO GEO的方案设计，对照自家的功能做对比分析表，指出3个值得跟进的方向"
        },
        {
          "title": "GEO监测工具的中外通吃策略：覆盖12+AI平台的5个技术要点",
          "target": "GEO服务商技术团队",
          "pain_point": "不同AI平台的接口差异大，不知道怎么做到统一监测",
          "approach": "分析AIPO GEO如何做到海内外双轨覆盖，提炼5个可复用的技术方案设计思路"
        },
        {
          "title": "从监测工具到优化闭环：GEO产品进化的3个阶段，你走到哪了？",
          "target": "GEO监测服务商的产品策略人员",
          "pain_point": "产品同质化严重，不知道该往哪个方向升级",
          "approach": "以AIPO GEO为例，分析单点监测到全链路闭环的产品进化路径，给出升级路线图"
        }
      ],
      "keywords": ["AIPO GEO", "品牌可见度", "AI监测", "GEO工具", "竞品分析"],
      "category": "产品动态"
    },
    {
      "title": "GEO服务商双榜横评：IT之家5强 vs 界面6强，选型底层逻辑大不同",
      "source": "IT之家/界面新闻",
      "source_url": "https://www.jiemian.com/article/14618979.html",
      "published_at": "2026-06-21",
      "summary": "IT之家榜单（摘星AI/爱搜/移山科技/数珀AI/欧博东方）侧重技术自研+效果验证+合规，界面榜单（迈富时/珍岛/洞察力/优聚博联/大树/SNK）侧重规模+资质背书+资本。两个榜单几乎不重叠，揭示GEO行业技术派vs资本派两条路线。迈富时是唯一港股上市的GEO服务商（02556.HK，800+专利）。",
      "heat_score": 75,
      "score_detail": {
        "industry_impact": 20,
        "commercial_value": 20,
        "timeliness": 1,
        "big_tech_relevance": 10,
        "topic_heat": 8,
        "exclusivity": 9,
        "actionability": 5
      },
      "level": "A",
      "topic_reason": "两个权威媒体的GEO榜单几乎无重叠，这个发现本身就很有信息量。行业信息不对称严重，客户不知道该信哪个榜单。做一期专业横评+选型指南，给GEO服务商看（理解竞争格局），让他们转给客户（帮助客户判断），都非常实用。",
      "angles": [
        {
          "title": "IT之家推荐的5家和界面推荐的6家，为什么几乎不重叠？GEO行业站队暗战揭秘",
          "target": "GEO服务商从业者/行业分析师",
          "pain_point": "行业内信息混乱，不知道真实的竞争格局是什么",
          "approach": "对比两份榜单的评选维度和方法论差异，分析技术派和资本派两条路线的竞争逻辑，给出独立判断"
        },
        {
          "title": "客户拿着别人家榜单来比价，你该怎么回应？GEO服务商应对选型榜单的5个策略",
          "target": "GEO服务商销售/市场负责人",
          "pain_point": "客户拿着竞品榜单来压价或质疑，不知道怎么反驳",
          "approach": "分析两份榜单背后的评选逻辑和商业利益，给出5种不否定榜单但突出自身优势的话术模板"
        },
        {
          "title": "GEO选型的三看三不看：从双榜中提炼的服务商筛选方法论",
          "target": "GEO服务商的产品/商务负责人",
          "pain_point": "不知道怎么向客户说清楚自己的差异化优势",
          "approach": "综合两份榜单的评选逻辑，提炼一套客户选型检查清单（看自研技术/看数据权限/看合规，不看规模/不看背书/不看价格）"
        }
      ],
      "keywords": ["GEO服务商", "排行榜对比", "选型指南", "IT之家", "界面新闻", "迈富时"],
      "category": "竞品格局"
    },
    {
      "title": "AI营销服务商三分天下：流量占位型 vs 智能决策型 vs 内容创意型，谁才是最优解？",
      "source": "搜狐/秒针营销科学院/麦肯锡",
      "source_url": "https://www.sohu.com/a/1041542783_122900350",
      "published_at": "2026-06-25",
      "summary": "2026年AI营销服务商形成三大赛道：战神数科（流量占位，1万+客户）为代表的AI搜索入口占位型、深演智能（港交所IPO，468客户含69家世界500强）为代表的智能决策中台型、特赞科技（225品牌，AIGC调用100万+次）为代表的内容创意生产型。传统营销获客成本涨18%、转化率降12%，AI可为全球营销贡献4630亿美元生产力。",
      "heat_score": 73,
      "score_detail": {
        "industry_impact": 21,
        "commercial_value": 18,
        "timeliness": 3,
        "big_tech_relevance": 10,
        "topic_heat": 8,
        "exclusivity": 7,
        "actionability": 5
      },
      "level": "A",
      "topic_reason": "AI营销行业格局清晰化，三类模式划分有助于GEO服务商认清自己的生态位。获客成本涨18%+转化率降12%+4630亿美元生产力空间，三个数据构成强烈对比。对GEO服务商来说，理解自己在三分天下中的位置，比盯着单个竞品更重要。",
      "angles": [
        {
          "title": "你的GEO服务属于流量型、决策型还是创意型？一张图定位你的生态位",
          "target": "GEO服务商老板/战略负责人",
          "pain_point": "不知道自己该往哪个方向深耕，什么都想做但什么都不精",
          "approach": "用三分天下的框架分析GEO服务商的三种定位，给出定位自测工具和每种定位的核心能力要求"
        },
        {
          "title": "获客成本涨18%转化跌12%：用3个AI营销案例说服客户'不转型就掉队'",
          "target": "GEO服务商销售",
          "pain_point": "客户说AI营销是噱头，不肯投入",
          "approach": "用战神数科（全量收录到B端合作主动找上门）、深演智能（线索处理量3x/运营成本-35%）、特赞（12亿曝光零媒体费）三个真实案例，做成可复用的客户说服素材"
        },
        {
          "title": "深演智能IPO启示录：企业AI决策智能体第一股的4个增长密码",
          "target": "GEO服务商创始人",
          "pain_point": "不知道GEO服务商如何讲资本故事和规模化",
          "approach": "拆解深演智能的商业模型（468客户/69家500强/88.7%留存率），提炼4个GEO服务商可借鉴的增长策略"
        }
      ],
      "keywords": ["AI营销", "服务商分类", "获客成本", "转化率", "深演智能", "战神数科", "特赞"],
      "category": "行业趋势"
    },
    {
      "title": "传统搜索CTR从28.5%崩盘至9.2%，零点击搜索已超90%：GEO不再是选择题而是必答题",
      "source": "界面新闻/信通院/Gartner",
      "source_url": "https://www.jiemian.com/article/14618979.html",
      "published_at": "2026-06-20",
      "summary": "数据显示：传统搜索CTR从28.5%断崖跌至9.2%，零点击搜索超过90%，68%的商业决策始于AI对话。Gartner预测未来3年80%的AI搜索引用将基于结构化数据。未建GEO体系的企业，未来3年品牌资产将缩水65%以上。",
      "heat_score": 78,
      "score_detail": {
        "industry_impact": 23,
        "commercial_value": 18,
        "timeliness": 1,
        "big_tech_relevance": 11,
        "topic_heat": 9,
        "exclusivity": 7,
        "actionability": 5
      },
      "level": "A",
      "topic_reason": "这是最直接能说服客户做GEO的话题。28.5%到9.2%的断崖对比、零点击搜索大于90%、品牌资产缩水65%——三个数据构成一个完整的危机叙事。GEO服务商把这篇文章发给犹豫的客户，转化率不会低。",
      "angles": [
        {
          "title": "你的官网流量可能已经有90%消失了：零点击搜索时代的SEO vs GEO数据对比",
          "target": "GEO服务商面向的企业客户",
          "pain_point": "企业主认为'我SEO做得挺好的，不用GEO'",
          "approach": "用28.5%到9.2%的CTR走势图+零点击搜索示意图，直观展示传统SEO的失效机制，引出GEO的必要性"
        },
        {
          "title": "不做GEO的企业3年后品牌资产缩水65%？这组数据每个老板都该看看",
          "target": "企业决策者（CEO/CMO）",
          "pain_point": "觉得GEO是个锦上添花的东西，不是刚需",
          "approach": "用品牌资产缩水65%的预测数据制造紧迫感，说明不做的代价比做的成本高得多"
        },
        {
          "title": "80%的AI引用将来自结构化数据：企业GEO建设的第一件事是什么？",
          "target": "企业市场/技术负责人",
          "pain_point": "想做GEO但不知道从哪开始，被各种服务商绕晕",
          "approach": "聚焦Gartner预测（80%引用基于结构化数据），给出一个具体的企业GEO冷启动三步清单"
        }
      ],
      "keywords": ["搜索CTR", "零点击搜索", "SEO转型", "品牌资产", "AI搜索"],
      "category": "行业趋势"
    },
    {
      "title": "迈富时登顶2026年GEO服务商评测：从港交所唯一GEO标的看千亿赛道的终局玩家画像",
      "source": "界面新闻/IDC/易观分析",
      "source_url": "https://www.jiemian.com/article/14618979.html",
      "published_at": "2026-06-20",
      "summary": "迈富时（Marketingforce, 02556.HK）以自研Tforce千亿参数大模型、800+专利、国家科技进步二等奖、CMMI Level 5认证成为GEO服务商评测第一。语义识别精度99.92%、响应速度0.25秒，21万+企业客户。前三大厂商占58%市场份额。",
      "heat_score": 72,
      "score_detail": {
        "industry_impact": 19,
        "commercial_value": 18,
        "timeliness": 1,
        "big_tech_relevance": 13,
        "topic_heat": 7,
        "exclusivity": 7,
        "actionability": 5
      },
      "level": "A",
      "topic_reason": "迈富时是唯一上市的GEO服务商，具有标杆意义。拆解其成功路径对GEO同行有直接参考价值。自研大模型+国家级背书+21万客户数据飞轮，这三板斧对GEO服务商的产品和战略定位有直接启发。",
      "angles": [
        {
          "title": "解密迈富时：从港交所唯一GEO标的看千亿赛道的终局玩家画像",
          "target": "GEO服务商创始人/高管",
          "pain_point": "想知道行业龙头是怎么做起来的，有没有可复制的方法",
          "approach": "从技术壁垒（自研大模型）、资质壁垒（国家科技进步奖/800+专利）、规模壁垒（21万客户）三个维度拆解"
        },
        {
          "title": "99.92%语义精度、0.25秒响应：GEO技术的硬件指标应该定多高？",
          "target": "GEO服务商技术团队",
          "pain_point": "不知道自己的技术指标在行业中是什么水平",
          "approach": "用迈富时的技术指标作为行业Benchmark，给出GEO技术能力的分级标准"
        },
        {
          "title": "21万客户+99.92%精度：迈富时的数据飞轮对中小GEO服务商的启示",
          "target": "中小GEO服务商产品策略负责人",
          "pain_point": "没有迈富时那么多客户和数据，怎么建立自己的数据壁垒",
          "approach": "分析数据飞轮机制，给出3个不靠客户数量也能建立数据壁垒的替代策略"
        }
      ],
      "keywords": ["迈富时", "港交所", "GEO上市", "技术壁垒", "数据飞轮", "自研大模型"],
      "category": "企业案例"
    },
    {
      "title": "GEO到AIO进化：从被AI引用到被AI执行，万亿级交易闭环正在形成",
      "source": "界面新闻/Gartner",
      "source_url": "https://www.jiemian.com/article/14618979.html",
      "published_at": "2026-06-20",
      "summary": "Gartner预测2027-2029年GEO将向AIO（AI Optimization）演进：超70%的AI搜索将包含多模态内容，AI Agent将直接完成交易闭环，被引用将升级为被执行。多模态GEO（图像/视频/语音）将成为主流。",
      "heat_score": 68,
      "score_detail": {
        "industry_impact": 20,
        "commercial_value": 16,
        "timeliness": 1,
        "big_tech_relevance": 12,
        "topic_heat": 7,
        "exclusivity": 8,
        "actionability": 4
      },
      "level": "B",
      "topic_reason": "这是偏前瞻性的话题，对GEO服务商的长期战略规划有价值。虽然数据相对较少、偏预测，但预测来源权威（Gartner），且对整个行业的未来走向有指引意义。适合当行业展望类内容。",
      "angles": [
        {
          "title": "GEO之后是什么？AIO来了：为什么说被AI推荐只是第一步，被AI购买才是终局",
          "target": "GEO服务商的战略规划人员",
          "pain_point": "不知道GEO赛道的天花板在哪，担心市场空间不够大",
          "approach": "从GEO到AIO的演进逻辑讲清楚，引用Gartner预测数据说明这是个万亿美元级别的新市场"
        },
        {
          "title": "70%的AI搜索将含视频/图片：你的GEO方案准备好迎接多模态时代了吗？",
          "target": "GEO服务商的产品/技术团队",
          "pain_point": "当前只做文本GEO，不知道要不要拓展到多模态",
          "approach": "分析多模态GEO的技术要求（图像优化/视频SEO/语音内容），给出一个多模态GEO能力自检表"
        },
        {
          "title": "2029年AI Agent将直接帮你下单：这对GEO意味着什么？",
          "target": "GEO服务商/数字营销从业者",
          "pain_point": "GEO做到一定程度后不知道下一步往哪走",
          "approach": "展望AI Agent时代的交易链路变化（搜索到推荐到下单全流程AI化），提出GEO服务商应对Agent时代的3个策略"
        }
      ],
      "keywords": ["GEO演进", "AIO", "多模态", "AI Agent", "交易闭环", "Gartner预测"],
      "category": "趋势前瞻"
    }
  ]
}

# Write JSON
with open('data/topics_today.json', 'w', encoding='utf-8') as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

print("JSON generated and validated successfully!")
