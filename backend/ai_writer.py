"""
AI 写作模块 — 封装文章生成逻辑
================================
架构：provider 模式，支持多种 AI 模型切换
当前默认使用 template（本地模板），配置 API Key 后自动切换到真实模型

配置方式（环境变量）：
  AI_WRITER_PROVIDER   — template | deepseek | openai | hunyuan
  AI_WRITER_API_KEY    — 对应模型的 API Key
  AI_WRITER_MODEL      — 模型名（可选，各 provider 有默认值）
  AI_WRITER_BASE_URL   — 自定义 API 地址（可选）

也可在下方 CONFIG 区直接修改默认值
"""

import os
import json
import urllib.request
import urllib.error

# ============================================================
# CONFIG — API Key 和模型配置
# ============================================================
# 修改这里的值，或通过环境变量设置

CONFIG = {
    "provider": os.environ.get("AI_WRITER_PROVIDER", "template"),
    "api_key": os.environ.get("AI_WRITER_API_KEY", ""),
    "model": os.environ.get("AI_WRITER_MODEL", ""),
    "base_url": os.environ.get("AI_WRITER_BASE_URL", ""),
}

# 各 provider 默认配置
PROVIDER_DEFAULTS = {
    "deepseek": {
        "model": "deepseek-chat",
        "base_url": "https://api.deepseek.com/v1/chat/completions",
    },
    "openai": {
        "model": "gpt-4o-mini",
        "base_url": "https://api.openai.com/v1/chat/completions",
    },
    "hunyuan": {
        "model": "hunyuan-pro",
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1/chat/completions",
    },
}


def get_provider():
    """获取当前 provider（有 Key 才用真实模型，否则 fallback 到 template）"""
    provider = CONFIG["provider"]
    if provider == "template":
        return "template"
    # 检查是否有 API Key
    if not CONFIG["api_key"]:
        print(f"[ai_writer] provider={provider} 但未配置 API_KEY，fallback 到 template")
        return "template"
    return provider


def get_model():
    """获取模型名"""
    if CONFIG["model"]:
        return CONFIG["model"]
    provider = get_provider()
    if provider in PROVIDER_DEFAULTS:
        return PROVIDER_DEFAULTS[provider]["model"]
    return ""


def get_base_url():
    """获取 API 地址"""
    if CONFIG["base_url"]:
        return CONFIG["base_url"]
    provider = get_provider()
    if provider in PROVIDER_DEFAULTS:
        return PROVIDER_DEFAULTS[provider]["base_url"]
    return ""


# ============================================================
# 主入口
# ============================================================

def generate_article(title, topic_info, kb_context, custom_prompt=""):
    """
    生成文章内容 — 根据配置自动选择 template 或真实 AI 模型

    Args:
        title: 文章标题
        topic_info: 选题背景信息（Markdown 字符串）
        kb_context: 知识库上下文
        custom_prompt: 写手自定义写作指令

    Returns:
        生成的文章内容（Markdown 字符串）
    """
    provider = get_provider()

    if provider == "template":
        return _template_generate(title, topic_info, kb_context, custom_prompt)

    # 真实 AI 模型调用
    system_prompt = _build_system_prompt(kb_context)
    user_prompt = _build_user_prompt(title, topic_info, custom_prompt)

    if provider == "deepseek":
        return _call_deepseek(system_prompt, user_prompt)
    elif provider == "openai":
        return _call_openai(system_prompt, user_prompt)
    elif provider == "hunyuan":
        return _call_hunyuan(system_prompt, user_prompt)
    else:
        print(f"[ai_writer] 未知 provider: {provider}，fallback 到 template")
        return _template_generate(title, topic_info, kb_context, custom_prompt)


# ============================================================
# Prompt 构建
# ============================================================

def _build_system_prompt(kb_context):
    """构建系统提示词"""
    prompt = (
        "你是一位资深的内容运营编辑，擅长撰写 GEO（生成式引擎优化）和 AI 营销领域的深度文章。"
        "请根据用户提供的选题和写作要求，生成一篇结构清晰、观点鲜明、可读性强的文章。\n\n"
        "要求：\n"
        "1. 文章使用 Markdown 格式\n"
        "2. 包含标题、引言、核心观点、深度分析、落地建议、总结等部分\n"
        "3. 语言风格：专业但不晦涩，适合从业者阅读\n"
        "4. 字数：1500-3000 字\n"
        "5. 结合选题背景和行业洞察，不要泛泛而谈\n"
    )
    if kb_context:
        prompt += f"\n\n以下是公司知识库信息，请在文章中自然融入相关内容：\n{kb_context}\n"
    return prompt


def _build_user_prompt(title, topic_info, custom_prompt):
    """构建用户提示词"""
    prompt = f"请围绕以下选题撰写一篇文章：\n\n标题：{title}\n"
    if topic_info:
        prompt += f"\n选题背景：\n{topic_info}\n"
    if custom_prompt:
        prompt += f"\n写作要求：\n{custom_prompt}\n"
    prompt += "\n请直接输出文章正文（Markdown 格式），不要附加说明。"
    return prompt


# ============================================================
# Provider 实现 — DeepSeek
# ============================================================

def _call_deepseek(system_prompt, user_prompt):
    """
    调用 DeepSeek API
    文档：https://platform.deepseek.com/
    """
    return _call_openai_compatible(
        base_url=get_base_url(),
        api_key=CONFIG["api_key"],
        model=get_model(),
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    )


# ============================================================
# Provider 实现 — OpenAI (GPT)
# ============================================================

def _call_openai(system_prompt, user_prompt):
    """
    调用 OpenAI API
    文档：https://platform.openai.com/docs/api-reference
    """
    return _call_openai_compatible(
        base_url=get_base_url(),
        api_key=CONFIG["api_key"],
        model=get_model(),
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    )


# ============================================================
# Provider 实现 — 腾讯混元
# ============================================================

def _call_hunyuan(system_prompt, user_prompt):
    """
    调用腾讯混元 API
    文档：https://cloud.tencent.com/document/product/1729
    """
    # 混元兼容 OpenAI 格式
    return _call_openai_compatible(
        base_url=get_base_url(),
        api_key=CONFIG["api_key"],
        model=get_model(),
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    )


# ============================================================
# OpenAI 兼容格式调用（DeepSeek/混元/OpenAI 共用）
# ============================================================

def _call_openai_compatible(base_url, api_key, model, system_prompt, user_prompt):
    """
    调用 OpenAI 兼容格式的 Chat Completions API
    DeepSeek、OpenAI、混元都支持此格式
    """
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.7,
        "max_tokens": 4096,
    }

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base_url, data=data, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            content = result["choices"][0]["message"]["content"]
            return content
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"AI API HTTP {e.code}: {error_body}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"AI API 连接失败: {e.reason}")
    except (KeyError, IndexError) as e:
        raise RuntimeError(f"AI API 返回格式异常: {e}")


# ============================================================
# Template 生成（本地模板，无需 API Key）
# ============================================================

def _template_generate(title, topic_info, kb_context, custom_prompt=""):
    """基于模板生成文章初稿"""
    style_notes = ""
    if custom_prompt:
        style_notes = f"\n\n> 📝 写作要求：{custom_prompt}\n"

    sections = [
        f"# {title}",
        "",
        "> 本文由AI辅助生成，请人工审核后发布。",
        style_notes,
        "## 引言",
        "",
        f"在当前的行业背景下，{title}已成为从业者关注的核心话题之一。"
        "本文将围绕这一主题，结合最新动态和行业洞察，为您带来深度解读。",
        "",
    ]

    if topic_info:
        sections.append(topic_info)

    sections.extend([
        "## 核心观点",
        "",
        "1. **行业趋势**：从近期动态来看，该领域正经历快速发展期，新技术、新模式不断涌现。",
        "2. **关键洞察**：从业者需要关注的核心变化，包括但不限于技术演进、政策支持和市场需求等多维度因素。",
        "3. **实践建议**：基于以上分析，建议从业者从以下方面着手，把握发展机遇。",
        "",
        "## 深度分析",
        "",
        f"围绕「{title}」这一主题，我们需要从多个维度进行深入剖析。"
        "首先，从市场层面来看，相关领域的发展呈现出加速态势。"
        "多家头部企业加大了在该方向的投入，行业竞争格局正在重塑。",
        "",
        "其次，从技术层面来看，新技术的应用为行业带来了新的可能性。"
        "通过技术赋能，企业能够更好地满足用户需求，提升运营效率。",
        "",
        "最后，从政策环境来看，监管机构也在不断完善相关法规，为行业健康发展提供了保障。",
        "",
        "## 落地建议",
        "",
        "针对以上分析，我们提出以下可落地的建议：",
        "",
        "1. **关注标杆案例**：学习头部企业的成功经验，结合自身业务特点进行差异化布局。",
        "2. **加强能力建设**：在核心能力上持续投入，建立竞争壁垒。",
        "3. **重视数据驱动**：通过数据分析指导决策，提升运营的科学性和精准度。",
        "4. **保持敏捷迭代**：在快速变化的市场中，快速试错、持续优化是保持竞争力的关键。",
        "",
        "## 总结",
        "",
        f"综上所述，{title}领域正处于重要的发展窗口期。"
        "对于从业者而言，既要把握宏观趋势，又要落实到具体行动中。"
        "希望本文的分析能为您提供有价值的参考。",
        "",
        "---",
        "*本文由内容运营协作系统AI辅助生成，如有疑问请联系编辑部。*",
    ])

    if kb_context:
        kb_summary = kb_context[:500]
        sections.append("")
        sections.append("## 延伸阅读")
        sections.append("")
        sections.append(kb_summary)

    return "\n".join(sections)
