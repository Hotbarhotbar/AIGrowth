// ============================================================
// 内容运营协作系统 - 前端主应用
// ============================================================

const API = window.location.origin;
let currentUser = null;
let currentPage = "topics";
let currentArticleId = null;
let charts = {};
let pollTimer = null;

// ============================================================
// API 工具
// ============================================================
async function api(path, options = {}) {
  const res = await fetch(`${API}${path}`, {
    headers: { "Content-Type": "application/json", ...options.headers },
    ...options,
  });
  if (res.status === 401) {
    window.location.href = "/login.html";
    return null;
  }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "请求失败");
  return data;
}

async function apiUpload(path, formData) {
  const res = await fetch(`${API}${path}`, { method: "POST", body: formData });
  if (res.status === 401) { window.location.href = "/login.html"; return null; }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "上传失败");
  return data;
}

function toast(msg, duration = 3000) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  el.style.whiteSpace = "pre-line";
  el.style.maxWidth = "480px";
  el.style.lineHeight = "1.5";
  document.body.appendChild(el);
  setTimeout(() => el.remove(), duration);
}

function fmtTime(ts) {
  if (!ts) return "-";
  const d = new Date(ts);
  return `${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")} ${String(d.getHours()).padStart(2,"0")}:${String(d.getMinutes()).padStart(2,"0")}`;
}

function escapeHtml(s) {
  if (!s) return "";
  return s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}

// ============================================================
// 初始化
// ============================================================
async function init() {
  try {
    currentUser = await api("/api/auth/me");
  } catch {
    window.location.href = "/login.html";
    return;
  }
  renderLayout();

  // 监听浏览器前进/后退
  window.addEventListener("popstate", (e) => {
    if (e.state && e.state.page) {
      navigate(e.state.page, e.state.params || {}, true);
    } else {
      // 回到无状态条目（如新标签页），阻止离开，回到首页
      navigate("topics", {}, true);
      history.replaceState({ page: "topics", params: {} }, "", "/#topics");
    }
  });

  // 初始页面：URL 有 hash 则恢复，否则默认 topics
  const hash = window.location.hash.replace("#", "");
  const validPages = ["topics", "editor", "articles", "accounts", "analytics", "admin",
                      "account-detail", "account-analytics"];
  // 解析 hash 中的查询参数（形如 account-detail?id=1）
  let initialPage = "topics";
  let initialParams = {};
  if (hash) {
    const [p, qs] = hash.split("?");
    if (validPages.includes(p)) {
      initialPage = p;
      if (qs) {
        qs.split("&").forEach(kv => {
          const [k, v] = kv.split("=");
          if (k) initialParams[k] = decodeURIComponent(v || "");
        });
      }
    }
  }
  // 给初始历史条目注入状态，否则后退时无状态会导致离开应用
  const initHash = initialParams.accountId
    ? `${initialPage}?accountId=${initialParams.accountId}`
    : initialPage;
  history.replaceState({ page: initialPage, params: initialParams }, "", `/#${initHash}`);
  navigate(initialPage, initialParams, true);
}

function renderLayout() {
  window.renderAppLayout();
}

async function logout() {
  localStorage.removeItem("auth_token");
  await api("/api/auth/logout", { method: "POST" });
  window.location.href = "/login.html";
}

function navigate(page, params = {}, skipHistory = false) {
  currentPage = page;
  currentArticleId = params.articleId || null;
  window._routeParams = params;  // 给详情页等带参路由用
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  document.querySelectorAll(".sidebar-nav a").forEach(a => {
    a.classList.toggle("active", a.dataset.page === page);
  });
  // 更新浏览器历史，解决后退回到登录页的问题
  if (!skipHistory) {
    const newHash = params.accountId
      ? `${page}?accountId=${params.accountId}`
      : (params.articleId ? `${page}?articleId=${params.articleId}` : page);
    if (window.location.hash !== `#${newHash}`) {
      history.pushState({ page, params }, "", `/#${newHash}`);
    }
  }
  const pages = { topics: renderTopics, editor: renderEditor, articles: renderArticles,
                  accounts: renderAccounts, analytics: renderAnalytics, admin: renderAdmin,
                  "account-analytics": renderAccountAnalytics, "account-detail": renderAccountDetail };
  (pages[page] || renderTopics)();
}

// ============================================================
// 热点趋势
// ============================================================
let currentTopicCategory = "";
let currentTopicPage = 1;
let topicPagination = null;  // { total, total_pages, page, per_page }

async function renderTopics() {
  const c = document.getElementById("pageContent");
  currentTopicPage = 1;  // 切换分类时重置页码
  c.innerHTML = `<div class="page-header"><h2>热点趋势</h2><div class="page-desc">每日全网热点选题，按四大分类筛选，点击选择进入写作流程</div></div>
    <div class="filter-tabs" id="categoryFilters"></div>
    <div id="topicsBody"><div class="loading-spinner"><div class="spinner"></div></div></div>`;

  // 分类筛选标签
  const categories = [
    { v: "", l: "全部" },
    { v: "行业选题", l: "行业选题", icon: "&#127970;" },
    { v: "市场热点", l: "市场热点", icon: "&#128293;" },
    { v: "国家政策", l: "国家政策", icon: "&#127963;" },
    { v: "研报", l: "研报", icon: "&#128214;" }
  ];
  const filters = document.getElementById("categoryFilters");
  filters.innerHTML = categories.map(c =>
    `<div class="filter-tab ${c.v===currentTopicCategory?'active':''}" data-cat="${c.v}">
      ${c.icon?`<span>${c.icon}</span>`:""} ${c.l}
    </div>`
  ).join("");
  filters.querySelectorAll(".filter-tab").forEach(t => {
    t.addEventListener("click", () => {
      currentTopicCategory = t.dataset.cat;
      currentTopicPage = 1;
      filters.querySelectorAll(".filter-tab").forEach(x => x.classList.remove("active"));
      t.classList.add("active");
      loadTopics();
    });
  });

  loadTopics();
}

function renderPagination() {
  return window.buildPaginationMarkup(topicPagination, "gotoPage");
}

function gotoPage(page) {
  if (!topicPagination) return;
  if (page < 1 || page > topicPagination.total_pages) return;
  currentTopicPage = page;
  loadTopics();
  // 滚动到顶部
  document.getElementById("pageContent").scrollTop = 0;
}

async function loadTopics() {
  const body = document.getElementById("topicsBody");
  body.innerHTML = `<div class="loading-spinner"><div class="spinner"></div></div>`;
  try {
    const catParam = currentTopicCategory ? `&category=${encodeURIComponent(currentTopicCategory)}` : "";
    const resp = await api(`/api/topics?page=${currentTopicPage}&per_page=10${catParam}`);
    console.log('[DEBUG] API response:', {total: resp.total, page: resp.page, items_count: resp.items?.length, items: resp.items?.map(i => ({id: i.id, title: i.title?.substring(0,30), level: i.level, fetched: i.fetched_at?.substring(0,19)}))});
    const topics = resp.items;
    topicPagination = { total: resp.total, total_pages: resp.total_pages, page: resp.page, per_page: resp.per_page };

    const stats = await api("/api/topics/stats?days=7");
    let html = "";

    // 趋势图（仅全部视图显示）
    if (stats.length > 0 && !currentTopicCategory) {
      html += `<div class="card"><div class="card-title">近7天热点数量趋势</div><div class="chart-container"><canvas id="trendChart"></canvas></div></div>`;
    }

    // 分类色系映射
    const catColors = {
      "行业选题": "#5363dc",
      "市场热点": "#7356df",
      "国家政策": "#3f79c6",
      "研报": "#5e69bf"
    };

    // 日期分组头部
    let lastDate = "";

    // 选题列表
    const catHint = currentTopicCategory === "国家政策" ? " (长期保存，不限时间)" : "";
    html += `<div class="card"><div class="card-title">${currentTopicCategory || "全部"}热点选题 (第${topicPagination.page}页，共${topicPagination.total}条)${catHint}</div>`;
    if (topics.length === 0) {
      html += `<p style="color:var(--gray-400);text-align:center;padding:40px">暂无热点数据，等待每日自动采集...</p>`;
    } else {
      topics.forEach(t => {
        const selections = t.selections || [];
        const badges = selections.map(s =>
          `<span class="badge badge-warning">${escapeHtml(s.display_name)} 已选题 &middot; ${fmtTime(s.selected_at)}</span>`
        ).join("");
        const catColor = catColors[t.category] || "#6b7280";
        const levelLabel = t.level ? `<span class="badge" style="background:${t.level==='S'?'#7056dc':t.level==='A'?'#5363dc':'#7a86b9'};color:#fff">${t.level}级</span>` : "";

        // 日期分隔符
        const thisDate = t.fetched_at ? t.fetched_at.substring(0, 10) : "";
        if (thisDate !== lastDate) {
          const dateLabel = thisDate === new Date().toISOString().substring(0, 10) ? "今天" :
                            thisDate === new Date(Date.now()-86400000).toISOString().substring(0, 10) ? "昨天" :
                            thisDate;
          html += `<div style="padding:8px 0 4px;font-size:13px;font-weight:600;color:var(--gray-500);border-bottom:1px solid var(--gray-100);margin-bottom:8px">${dateLabel} (${thisDate})</div>`;
          lastDate = thisDate;
        }

        html += `
          <div class="topic-card">
            <div class="topic-header">
              <div class="topic-title">${escapeHtml(t.title)}</div>
              <div style="display:flex;gap:12px;align-items:center">
                ${levelLabel}
                <div class="score-bar"><span class="score-value" style="color:var(--danger)">${t.heat_score||0}</span><span class="score-label">热度</span></div>
              </div>
            </div>
            <div class="topic-meta">
              <span>来源: ${escapeHtml(t.source||"-")}</span>
              <span>${fmtTime(t.fetched_at)}</span>
              ${t.category ? `<span class="badge" style="background:${catColor};color:#fff">${escapeHtml(t.category)}</span>` : ""}
            </div>
            ${t.summary ? `<div class="topic-summary" style="font-size:13px;color:var(--gray-600);margin:8px 0;line-height:1.5">${escapeHtml(t.summary)}</div>` : ""}
            ${t.topic_reason ? `<div class="topic-reason">${escapeHtml(t.topic_reason).replace(/\n/g, '<br>')}</div>` : ""}
            ${t.angles ? (() => {
              try {
                const angles = typeof t.angles === 'string' ? JSON.parse(t.angles) : t.angles;
                return `<div class="topic-angles" style="margin-top:12px;display:flex;flex-wrap:wrap;gap:8px">
                  ${angles.map((a,i) => `<span class="badge" style="background:#f3f4f6;color:#374151;font-size:12px;padding:4px 10px">角度${i+1}: ${escapeHtml((typeof a === 'string' ? a : (a.title||'')).substring(0,50))}</span>`).join("")}
                </div>`;
              } catch { return ""; }
            })() : ""}
            <div class="topic-footer">
              <div class="selection-badges">${badges}</div>
              <button class="btn btn-outline btn-sm" onclick="viewTopicDetail(${t.id})">查看详情</button>
            </div>
          </div>`;
      });
    }
    html += renderPagination();
    html += `</div>`;
    body.innerHTML = html;

    // 渲染趋势图
    if (stats.length > 0 && !currentTopicCategory) {
      const ctx = document.getElementById("trendChart");
      if (charts.trend) charts.trend.destroy();
      charts.trend = new Chart(ctx, {
        type: "line",
        data: {
          labels: stats.map(s => s.date),
          datasets: [{ label: "热点数量", data: stats.map(s => s.count),
            borderColor: "#4f46e5", backgroundColor: "rgba(79,70,229,0.1)",
            tension: 0.3, fill: true }]
        },
        options: { responsive: true, maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: { y: { beginAtZero: true } } }
      });
    }
  } catch (e) {
    body.innerHTML = `<div class="card"><p style="color:var(--danger)">加载失败: ${e.message}</p></div>`;
  }
}

// 选题详情弹窗
let currentDetailTopic = null;  // 选题详情弹窗临时存储

async function viewTopicDetail(topicId) {
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay active";
  overlay.innerHTML = `<div class="modal modal-lg"><div class="loading-spinner"><div class="spinner"></div></div></div>`;
  document.body.appendChild(overlay);

  try {
    const topic = await api(`/api/topics/${topicId}`);
    currentDetailTopic = topic;
    const catColors = {
      "行业选题": "#4f46e5", "市场热点": "#dc2626",
      "国家政策": "#d97706", "研报": "#059669"
    };
    const catColor = catColors[topic.category] || "#6b7280";
    const levelLabel = topic.level ? `<span class="badge" style="background:${topic.level==='S'?'#dc2626':topic.level==='A'?'#d97706':'#6b7280'};color:#fff">${topic.level}级</span>` : "";
    
    let anglesHtml = "";
    if (topic.angles) {
      try {
        const angles = typeof topic.angles === 'string' ? JSON.parse(topic.angles) : topic.angles;
        anglesHtml = `<div style="margin-top:12px"><div style="font-size:13px;font-weight:600;margin-bottom:8px">推荐写作角度</div>
          ${angles.map((a,i) => `<div style="background:var(--gray-50);padding:8px 12px;border-radius:6px;margin-bottom:6px;font-size:13px"><strong>角度${i+1}：</strong>${escapeHtml(typeof a==='string'?a:(a.title||''))} ${a.desc?'<br><span style="color:var(--gray-500)">'+escapeHtml(a.desc)+'</span>':''}</div>`).join("")}
        </div>`;
      } catch {}
    }

    overlay.querySelector(".modal").innerHTML = `
      <h3>选题详情</h3>
      <div style="margin-bottom:16px">
        <div style="font-size:18px;font-weight:600;line-height:1.4;margin-bottom:8px">${escapeHtml(topic.title)}</div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          ${levelLabel}
          ${topic.category ? `<span class="badge" style="background:${catColor};color:#fff">${escapeHtml(topic.category)}</span>` : ""}
          <span style="font-size:13px;color:var(--gray-500)">来源: ${escapeHtml(topic.source||"-")}</span>
          <span style="font-size:13px;color:var(--gray-500)">${fmtTime(topic.fetched_at)}</span>
          <span class="score-bar"><span class="score-value" style="color:var(--danger)">${topic.heat_score||0}</span><span class="score-label">热度</span></span>
        </div>
      </div>
      ${topic.summary ? `<div style="font-size:14px;color:var(--gray-700);background:var(--gray-50);padding:12px;border-radius:8px;margin-bottom:12px;line-height:1.6">${escapeHtml(topic.summary)}</div>` : ""}
      ${topic.topic_reason ? `<div style="font-size:13px;color:var(--gray-600);border-left:3px solid var(--primary);padding:8px 12px;margin-bottom:12px;line-height:1.5;white-space:pre-wrap">${escapeHtml(topic.topic_reason)}</div>` : ""}
      ${anglesHtml}
      ${topic.selections && topic.selections.length > 0 ? `
        <div style="margin-top:12px"><div style="font-size:13px;color:var(--gray-500);margin-bottom:6px">已选此题:</div>
        ${topic.selections.map(s => `<span class="badge badge-warning" style="margin-right:6px">${escapeHtml(s.display_name)} · ${fmtTime(s.selected_at)}</span>`).join("")}
        </div>` : ""}
      
      <div style="margin-top:20px;border-top:1px solid var(--gray-200);padding-top:16px">
        <div style="font-size:14px;font-weight:600;margin-bottom:8px">写作指令（可选）</div>
        <p style="font-size:12px;color:var(--gray-500);margin-bottom:8px">给AI写手提供具体的写作要求、角度偏好、风格提示等。留空则使用默认模板生成。</p>
        <textarea id="customPrompt" class="editor-textarea" style="min-height:80px" placeholder="例：从中小企业视角切入，重点突出实用性和可落地性，语气轻松一些，字数1500-2000字"></textarea>
      </div>

      <div class="modal-footer">
        <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">关闭</button>
        <button class="btn btn-primary" onclick="startWritingFromTopic(${topicId})">开始AI创作</button>
      </div>`;
  } catch (e) {
    overlay.querySelector(".modal").innerHTML = `<h3>错误</h3><p style="color:var(--danger)">${e.message}</p>
      <div class="modal-footer"><button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">关闭</button></div>`;
  }
}

async function startWritingFromTopic(topicId) {
  const promptEl = document.getElementById("customPrompt");
  const customPrompt = promptEl ? promptEl.value.trim() : "";
  const topicTitle = currentDetailTopic ? currentDetailTopic.title : "";

  // 关闭弹窗
  document.querySelectorAll(".modal-overlay").forEach(el => el.remove());
  currentDetailTopic = null;

  // 选题前先选账号（多账号让用户选，单账号直接走，无账号跳过）
  let accountId = null;
  try {
    const accounts = await api("/api/accounts");
    if (accounts.length === 1) {
      accountId = accounts[0].id;
    } else if (accounts.length > 1) {
      accountId = await showPickAccountModal(accounts);
      if (accountId === null) {
        // 用户点了取消
        return;
      }
    }
    // accounts.length === 0: 不绑账号，正常走
  } catch (e) {
    // 取账号失败不阻断流程
    console.warn("加载账号列表失败，跳过账号选择:", e);
  }

  try {
    // 1. 标记选题
    await api(`/api/topics/${topicId}/select`, { method: "POST" });
    // 2. 创建文章（带账号）
    const article = await api("/api/articles", {
      method: "POST",
      body: JSON.stringify({
        topic_id: topicId,
        title: topicTitle,
        account_id: accountId  // Phase 9 注入用
      })
    });
    // 3. 人工确认后触发AI写作（带自定义提示词）
    await api("/api/tasks/write", {
      method: "POST",
      body: JSON.stringify({ article_id: article.id, custom_prompt: customPrompt })
    });
    const accountNote = accountId ? "已绑定账号" : "";
    toast(accountNote ? `AI创作已启动（${accountNote}）...` : "AI创作已启动...");
    navigate("editor", { articleId: article.id });
  } catch (e) {
    toast("操作失败: " + e.message);
  }
}

// 选题时选择账号弹窗
// 返回选中的 accountId；用户点取消返回 null
function showPickAccountModal(accounts) {
  return new Promise(resolve => {
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay active";
    overlay.innerHTML = `
      <div class="modal">
        <h3>选择发布账号</h3>
        <p style="color:var(--gray-500);font-size:13px;margin-bottom:16px">AI 写作时会自动读取该账号的定位和风格，使文章更贴合账号调性</p>
        <div class="account-pick-list">
          ${accounts.map(a => `
            <label class="account-pick-item">
              <input type="radio" name="pickAccount" value="${a.id}">
              <div class="account-avatar" style="width:36px;height:36px;font-size:15px;flex-shrink:0">${escapeHtml((a.name||"?")[0])}</div>
              <div style="flex:1;min-width:0">
                <div style="font-weight:600">${escapeHtml(a.name)}</div>
                <div style="font-size:12px;color:var(--gray-500);margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml((a.positioning || a.track || "—"))}</div>
              </div>
            </label>
          `).join("")}
        </div>
        <div class="modal-footer">
          <button class="btn btn-outline" id="pickAccountCancel">取消</button>
          <button class="btn btn-primary" id="pickAccountConfirm">开始创作</button>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);
    // 默认选第一个
    const firstRadio = overlay.querySelector('input[name="pickAccount"]');
    if (firstRadio) firstRadio.checked = true;

    const cleanup = (val) => {
      overlay.remove();
      resolve(val);
    };
    document.getElementById("pickAccountCancel").onclick = () => cleanup(null);
    document.getElementById("pickAccountConfirm").onclick = () => {
      const checked = overlay.querySelector('input[name="pickAccount"]:checked');
      cleanup(checked ? parseInt(checked.value) : null);
    };
    // ESC 取消
    overlay.addEventListener("keydown", e => { if (e.key === "Escape") cleanup(null); });
    // 点遮罩不关闭（避免误关）
  });
}

// ============================================================
// 写作工作台
// ============================================================
async function renderEditor() {
  const c = document.getElementById("pageContent");
  if (!currentArticleId) {
    c.innerHTML = `<div class="page-header"><h2>写作工作台</h2></div>
      <div class="card" style="text-align:center;padding:60px;color:var(--gray-400)">
        请从「文章管理」选择一篇文章进行编辑，或从「热点趋势」选择选题开始创作
      </div>`;
    return;
  }

  c.innerHTML = `<div class="page-header"><h2>写作工作台</h2></div>
    <div class="loading-spinner"><div class="spinner"></div></div>`;

  try {
    const article = await api(`/api/articles/${currentArticleId}`);
    const topic = article.topic_id ? await api(`/api/topics/${article.topic_id}`) : null;
    // Phase 9：查关联账号
    const boundAccount = article.account_id
      ? await api(`/api/accounts/${article.account_id}`).catch(() => null)
      : null;
    const statuses = ["topic_selected","writing","written","editing","formatting","formatted","reviewing","completed","published"];
    const statusLabels = ["选题确认","AI创作中","初稿完成","审核修改中","AI排版中","排版完成","排版审核","已完成","已发布"];
    const currentIdx = statuses.indexOf(article.status);

    let stepsHtml = "";
    statuses.forEach((s, i) => {
      let cls = "";
      if (i < currentIdx) cls = "done";
      else if (i === currentIdx) cls = "active";
      stepsHtml += `<div class="status-step ${cls}"><span class="step-dot"></span>${statusLabels[i]}</div>`;
    });

    let timelineHtml = "";
    if (article.edits && article.edits.length > 0) {
      timelineHtml = article.edits.slice().reverse().map(e =>
        `<div class="edit-timeline-item"><span class="timeline-user">${escapeHtml(e.display_name||"未知")}</span> ${e.action} ${e.field_changed?"&middot; "+e.field_changed:""} &middot; ${fmtTime(e.created_at)}</div>`
      ).join("");
    } else {
      timelineHtml = "<div class='edit-timeline-item'>暂无编辑记录</div>";
    }

    const isWriting = article.status === "writing";
    const canEdit = ["written","editing","formatted","reviewing","topic_selected"].includes(article.status);
    const canSubmitLayout = ["written","editing"].includes(article.status);
    const canComplete = ["formatted","reviewing"].includes(article.status);

    c.innerHTML = `
      <div class="page-header"><h2>写作工作台</h2><div class="page-desc">${escapeHtml(article.title)}</div></div>
      <div class="editor-layout">
        <div class="editor-sidebar">
          <div class="card-title">选题信息</div>
          ${topic ? `
            <p style="font-size:13px;margin-bottom:8px"><strong>${escapeHtml(topic.title)}</strong></p>
            <p style="font-size:12px;color:var(--gray-500);margin-bottom:8px">来源: ${escapeHtml(topic.source||"-")}</p>
            ${topic.topic_reason ? `<div style="font-size:12px;color:var(--gray-600);background:var(--gray-50);padding:8px;border-radius:6px;margin-bottom:12px;white-space:pre-wrap">${escapeHtml(topic.topic_reason)}</div>` : ""}
            ${topic.selections && topic.selections.length > 0 ? `
              <div style="margin-top:12px"><div style="font-size:12px;color:var(--gray-500);margin-bottom:6px">已选此题:</div>
              ${topic.selections.map(s => `<div class="badge badge-warning" style="margin-bottom:4px">${escapeHtml(s.display_name)} &middot; ${fmtTime(s.selected_at)}</div>`).join("<br>")}
              </div>` : ""}
          ` : "<p style='color:var(--gray-400);font-size:13px'>无选题关联</p>"}
          ${boundAccount ? `
            <div style="margin-top:16px;padding-top:12px;border-top:1px dashed var(--gray-200)">
              <div style="font-size:12px;color:var(--gray-500);margin-bottom:6px">发布账号</div>
              <div class="badge badge-info" style="display:inline-block;margin-bottom:4px">${escapeHtml(boundAccount.name)}</div>
              ${boundAccount.positioning ? `<div style="font-size:12px;color:var(--gray-600)">${escapeHtml(boundAccount.positioning)}</div>` : ""}
              ${boundAccount.audience ? `<div style="font-size:12px;color:var(--gray-500);margin-top:4px">受众：${escapeHtml(boundAccount.audience)}</div>` : ""}
            </div>
          ` : ""}
        </div>
        <div class="editor-main">
          <div class="form-group">
            <label>文章标题</label>
            <input type="text" id="editorTitle" value="${escapeHtml(article.title)}" ${canEdit?"":"disabled"}>
          </div>
          ${isWriting ? `
            <div style="text-align:center;padding:60px;color:var(--gray-400)">
              <div class="spinner" style="margin:0 auto 12px"></div>
              <p>AI正在创作中，请稍候...</p>
            </div>
          ` : `
            <div class="form-group">
              <label>文章正文 ${article.formatted_content ? "(排版后)" : "(初稿)"}</label>
              <textarea class="editor-textarea" id="editorContent" ${canEdit?"":"readonly"}>${escapeHtml(article.formatted_content || article.content || "")}</textarea>
            </div>
          `}
          <div style="display:flex;gap:8px;margin-top:12px">
            <button class="btn btn-outline btn-sm" onclick="saveDraft()" ${canEdit?"":"disabled"}>保存草稿</button>
            <button class="btn btn-outline btn-sm" onclick="regenerate()" ${canEdit?"":"disabled"}>重新生成</button>
          </div>
        </div>
        <div class="editor-actions">
          <div class="card-title">操作面板</div>
          <div class="status-stepper" style="margin-bottom:20px">${stepsHtml}</div>
          <div style="display:flex;flex-direction:column;gap:8px">
            <button class="btn btn-primary btn-sm" onclick="saveDraft()" ${canEdit?"":"disabled"}>保存内容</button>
            <button class="btn btn-success btn-sm" onclick="submitLayout()" ${canSubmitLayout?"":"disabled"}>提交排版</button>
            <button class="btn btn-success btn-sm" onclick="completeArticle()" ${canComplete?"":"disabled"}>确认完成</button>
            <button class="btn btn-primary btn-sm" onclick="markPublished()" ${["completed","published"].includes(article.status)?"":"disabled"} style="margin-top:4px">✅ 标记已发布</button>
          </div>
          <div style="margin-top:20px"><div class="card-title" style="font-size:13px">编辑历史</div>
            <div class="edit-timeline">${timelineHtml}</div>
          </div>
        </div>
      </div>`;

    // 如果AI正在写作，轮询状态
    if (isWriting) {
      pollTimer = setInterval(async () => {
        try {
          const updated = await api(`/api/articles/${currentArticleId}`);
          if (updated.status !== "writing") {
            clearInterval(pollTimer);
            pollTimer = null;
            renderEditor();
          }
        } catch {}
      }, 5000);
    }
  } catch (e) {
    c.innerHTML = `<div class="card"><p style="color:var(--danger)">加载失败: ${e.message}</p></div>`;
  }
}

async function saveDraft() {
  const title = document.getElementById("editorTitle")?.value;
  const content = document.getElementById("editorContent")?.value;
  if (!title && !content) return;
  try {
    const body = {};
    if (title) body.title = title;
    if (content) {
      body.content = content;
      body.word_count = content.length;
    }
    await api(`/api/articles/${currentArticleId}`, { method: "PUT", body: JSON.stringify(body) });
    toast("已保存");
  } catch (e) { toast("保存失败: " + e.message); }
}

async function regenerate() {
  if (!confirm("确认重新让AI生成文章？当前内容将被覆盖。")) return;
  try {
    await api("/api/tasks/write", {
      method: "POST",
      body: JSON.stringify({ article_id: currentArticleId })
    });
    toast("AI重新生成中...");
    renderEditor();
  } catch (e) { toast("请求失败: " + e.message); }
}

async function submitLayout() {
  if (!confirm("确认提交排版？AI将对文章进行格式化处理。")) return;
  try {
    await saveDraft();
    await api(`/api/articles/${currentArticleId}/submit-layout`, { method: "POST" });
    toast("已提交排版，AI处理中...");
    renderEditor();
  } catch (e) { toast("请求失败: " + e.message); }
}

async function completeArticle() {
  if (!confirm("确认完成？文章将标记为已完成。")) return;
  try {
    await api(`/api/articles/${currentArticleId}/complete`, { method: "POST" });
    toast("文章已完成");
    renderEditor();
  } catch (e) { toast("请求失败: " + e.message); }
}

async function markPublished() {
  try {
    // Phase 9：发布时弹出账号选择器，让 AI 写作时能注入账号画像
    const article = await api(`/api/articles/${currentArticleId}`);
    const accounts = await api("/api/accounts");

    // 只有一个账号时直接发布
    if (accounts.length === 1) {
      await api(`/api/articles/${currentArticleId}/publish`, {
        method: "POST",
        body: JSON.stringify({ account_id: accounts[0].id }),
      });
      toast("已标记为已发布 · 绑定账号：" + accounts[0].name);
      renderEditor();
      return;
    }

    // 0 个账号或多个账号：弹窗选择
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay active";
    const currentAcct = article.account_id || "";
    const options = accounts.length === 0
      ? '<option value="">（暂无账号，请先在「账号管理」中添加）</option>'
      : accounts.map(a => `<option value="${a.id}" ${a.id == currentAcct ? "selected" : ""}>${escapeHtml(a.name)}${a.track ? " · " + escapeHtml(a.track) : ""}</option>`).join("");
    overlay.innerHTML = `
      <div class="modal">
        <h3>标记为已发布</h3>
        <p style="font-size:13px;color:var(--gray-600);margin-bottom:12px">文章已通过其他平台发布？确认后可触发数据回填与 AI 分析。如已绑定账号将一起保留。</p>
        <div class="form-group">
          <label>绑定账号</label>
          <select id="publishAccountId" style="width:100%;padding:8px;border:1px solid var(--gray-300);border-radius:6px">${options}</select>
        </div>
        <div class="modal-footer">
          <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">取消</button>
          <button class="btn btn-primary" onclick="confirmPublish()" ${accounts.length === 0 ? "disabled" : ""}>确认发布</button>
        </div>
      </div>`;
    document.body.appendChild(overlay);
  } catch (e) { toast("请求失败: " + e.message); }
}

async function confirmPublish() {
  const sel = document.getElementById("publishAccountId");
  if (!sel || !sel.value) { toast("请选择账号"); return; }
  try {
    await api(`/api/articles/${currentArticleId}/publish`, {
      method: "POST",
      body: JSON.stringify({ account_id: parseInt(sel.value) }),
    });
    document.querySelector(".modal-overlay.active")?.remove();
    toast("已标记为已发布");
    renderEditor();
  } catch (e) { toast("请求失败: " + e.message); }
}

// ============================================================
// 文章管理
// ============================================================
async function renderArticles() {
  const c = document.getElementById("pageContent");
  c.innerHTML = `<div class="page-header"><h2>文章管理</h2></div>
    <div class="filter-tabs" id="statusFilters"></div>
    <div id="articlesBody"><div class="loading-spinner"><div class="spinner"></div></div></div>`;

  const statuses = [
    { v: "", l: "全部" }, { v: "topic_selected", l: "选题确认" },
    { v: "writing", l: "AI创作中" }, { v: "written", l: "初稿完成" },
    { v: "editing", l: "审核中" }, { v: "formatting", l: "排版中" },
    { v: "formatted", l: "排版完成" }, { v: "completed", l: "已完成" },
    { v: "published", l: "已发布" }
  ];
  const filters = document.getElementById("statusFilters");
  filters.innerHTML = statuses.map(s =>
    `<div class="filter-tab" data-status="${s.v}">${s.l}</div>`
  ).join("");
  filters.querySelectorAll(".filter-tab").forEach(t => {
    t.addEventListener("click", () => {
      filters.querySelectorAll(".filter-tab").forEach(x => x.classList.remove("active"));
      t.classList.add("active");
      loadArticles(t.dataset.status);
    });
  });
  filters.querySelector(".filter-tab").classList.add("active");
  loadArticles("");
}

async function loadArticles(status) {
  const body = document.getElementById("articlesBody");
  try {
    const url = status ? `/api/articles?status=${status}` : "/api/articles";
    const articles = await api(url);
    if (articles.length === 0) {
      body.innerHTML = `<div class="card"><p style="color:var(--gray-400);text-align:center;padding:40px">暂无文章</p></div>`;
      return;
    }
    const statusMap = {
      topic_selected: ["选题确认","badge-gray"], writing: ["AI创作中","badge-info"],
      written: ["初稿完成","badge-info"], editing: ["审核中","badge-warning"],
      formatting: ["排版中","badge-info"], formatted: ["排版完成","badge-success"],
      reviewing: ["排版审核","badge-warning"], completed: ["已完成","badge-success"],
      published: ["已发布","badge-success"]
    };
    body.innerHTML = `<div class="card"><table>
      <thead><tr><th>标题</th><th>创建人</th><th>字数</th><th>状态</th><th>创建时间</th><th>操作</th></tr></thead>
      <tbody>${articles.map(a => {
        const [label, cls] = statusMap[a.status] || [a.status,"badge-gray"];
        return `<tr>
          <td>${escapeHtml(a.title)}</td>
          <td>${escapeHtml(a.creator_name||"-")}</td>
          <td>${a.word_count||0}</td>
          <td><span class="badge ${cls}">${label}</span></td>
          <td>${fmtTime(a.created_at)}</td>
          <td>
            <button class="btn btn-outline btn-sm" onclick="openEditor(${a.id})">编辑</button>
            <button class="btn btn-danger btn-sm" onclick="deleteArticle(${a.id})">删除</button>
          </td>
        </tr>`;
      }).join("")}</tbody></table></div>`;
  } catch (e) {
    body.innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

function openEditor(id) {
  navigate("editor", { articleId: id });
}

async function deleteArticle(id) {
  // 删除的是「文章管理」里的文章（不是账号管理里的账号）
  // 先拉文章详情（弹窗里要展示标题/创建人/字数/状态/账号/创建时间）
  let article = null;
  try {
    article = await api(`/api/articles/${id}`);
  } catch (e) {
    toast("加载文章失败: " + e.message);
    return;
  }
  showConfirmDeleteArticleModal(article);
}

function showConfirmDeleteArticleModal(article) {
  // 关闭已存在的弹窗
  document.querySelectorAll(".modal-overlay").forEach(el => el.remove());

  const overlay = document.createElement("div");
  overlay.className = "modal-overlay active";
  // 转义防 XSS
  const title = escapeHtml(article.title || "（无标题）");
  const creator = escapeHtml(article.creator_name || "—");
  const words = article.word_count || 0;
  // 复用全局状态映射（与 renderArticles 表格保持一致）
  const statusMap = {
    topic_selected: "选题确认", writing: "AI创作中", written: "初稿完成",
    editing: "审核修改中", formatting: "AI排版中", formatted: "排版完成",
    reviewing: "排版审核", completed: "已完成", published: "已发布"
  };
  const statusLabel = statusMap[article.status] || article.status || "—";
  const createdAt = fmtTime(article.created_at);
  const accountName = escapeHtml(article.account_name || "未绑定");

  overlay.innerHTML = `
    <div class="modal">
      <h3 style="color:var(--danger)">⚠ 确认删除文章</h3>
      <div class="card" style="background:var(--gray-50);padding:12px;margin-bottom:16px">
        <div style="font-weight:600;margin-bottom:8px">${title}</div>
        <div style="font-size:13px;color:var(--gray-500);line-height:1.8">
          创建人：${creator}　|　字数：${words}<br>
          状态：${statusLabel}　|　创建时间：${createdAt}<br>
          发布账号：${accountName}
        </div>
      </div>
      <div class="alert-danger" style="background:#fef2f2;border:1px solid #fecaca;border-radius:6px;padding:10px;font-size:13px;color:#991b1b;margin-bottom:16px">
        此操作将<strong>永久删除</strong>文章及其所有关联数据（编辑历史、AI 任务、数据指标），<strong>不可恢复</strong>。
      </div>
      <div class="form-group">
        <label>请输入文章标题 <code>${title}</code> 以确认删除：</label>
        <input type="text" id="delArticleConfirm" placeholder="完整输入上方标题" autocomplete="off">
      </div>
      <div class="modal-footer">
        <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">取消</button>
        <button class="btn btn-danger" id="delArticleBtn" disabled>确认删除</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);

  const input = document.getElementById("delArticleConfirm");
  const btn = document.getElementById("delArticleBtn");
  input.focus();

  // 输入匹配才解锁
  input.addEventListener("input", () => {
    btn.disabled = input.value.trim() !== (article.title || "").trim();
  });

  // 回车确认
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !btn.disabled) {
      btn.click();
    }
  });

  btn.addEventListener("click", async () => {
    btn.disabled = true;
    btn.textContent = "删除中...";
    try {
      await api(`/api/articles/${article.id}`, { method: "DELETE" });
      toast("已删除");
      overlay.remove();
      loadArticles("");
    } catch (e) {
      toast("删除失败: " + e.message);
      btn.disabled = false;
      btn.textContent = "确认删除";
    }
  });

  // 点遮罩关闭
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) overlay.remove();
  });
}

// ============================================================
// 账号管理
// ============================================================
async function renderAccounts() {
  const c = document.getElementById("pageContent");
  c.innerHTML = `<div class="page-header"><h2>账号管理</h2><div class="page-desc">管理微信公众号账号信息，用于AI写作上下文注入和数据分析</div></div>
    <div id="accountsBody"><div class="loading-spinner"><div class="spinner"></div></div></div>`;
  loadAccounts();
}

async function loadAccounts() {
  const body = document.getElementById("accountsBody");
  try {
    const accounts = await api("/api/accounts");
    let html = "";
    html += `<div style="margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px">
      <div style="color:var(--gray-500);font-size:13px">共 <strong style="color:var(--primary)">${accounts.length}</strong> 个账号 · 点击卡片进入详情</div>
      <button class="btn btn-primary" onclick="showAccountModal()">+ 添加账号</button>
    </div>`;
    if (accounts.length === 0) {
      html += `<div class="card"><p style="color:var(--gray-400);text-align:center;padding:60px">暂无账号，点击右上角"添加账号"开始</p></div>`;
    } else {
      // 3 列网格卡片
      html += `<div class="account-card-grid">${accounts.map(a => {
        const articleCount = a.article_count || 0;
        const lastActive = a.last_active ? fmtTime(a.last_active) : "从未发布";
        const platformLabel = a.wechat_id ? "微信" : "其他";
        // 截断定位/风格
        const positioning = (a.positioning || "").trim();
        const style = (a.style || "").trim();
        const track = a.track ? `<span class="account-tag">${escapeHtml(a.track)}</span>` : "";
        const audience = a.audience ? `<span class="account-tag">${escapeHtml(a.audience)}</span>` : "";
        return `
          <div class="account-card" onclick="navigate('account-detail',{accountId:${a.id}})" data-platform="${escapeHtml(platformLabel)}">
            <div class="account-card-head">
              <div class="account-avatar">${escapeHtml((a.name || "?")[0])}</div>
              <div class="account-card-title">
                <div class="account-name">${escapeHtml(a.name)}</div>
                <div class="account-meta">${escapeHtml(a.wechat_id || platformLabel)} · ${escapeHtml(a.display_name || a.username || "—")}</div>
              </div>
            </div>
            ${positioning ? `<div class="account-positioning">${escapeHtml(positioning.length > 60 ? positioning.substring(0,60) + "..." : positioning)}</div>` : `<div class="account-positioning empty">（未填写账号定位）</div>`}
            <div class="account-tags">${track}${audience}</div>
            <div class="account-card-foot">
              <div class="account-stat">
                <div class="stat-num">${articleCount}</div>
                <div class="stat-label">篇文章</div>
              </div>
              <div class="account-stat">
                <div class="stat-num" style="font-size:13px">${lastActive === "从未发布" ? "—" : lastActive.split(" ")[0]}</div>
                <div class="stat-label">最近活跃</div>
              </div>
              <div class="account-card-actions" onclick="event.stopPropagation()">
                <button class="btn-icon" title="编辑" onclick="showAccountModal(${a.id})">✏</button>
                <button class="btn-icon" title="分析" onclick="navigate('account-analytics',{accountId:${a.id}})">📊</button>
                <button class="btn-icon btn-icon-danger" title="删除" onclick="deleteAccount(${a.id})">🗑</button>
              </div>
            </div>
          </div>`;
      }).join("")}</div>`;
    }
    body.innerHTML = html;
  } catch (e) {
    body.innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

function showAccountModal(accountId = null) {
  accountId
    ? showAccountEditModal(accountId)
    : showAccountCreateModal();
}

async function showAccountEditModal(accountId) {
  try {
    const a = await api(`/api/accounts/${accountId}`);
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay active";
    overlay.innerHTML = `
      <div class="modal modal-lg">
        <h3>编辑账号</h3>
        <div class="form-group"><label>账号名称 *</label><input type="text" id="accName" value="${escapeHtml(a.name)}"></div>
        <div class="form-group"><label>微信号</label><input type="text" id="accWechatId" value="${escapeHtml(a.wechat_id||"")}"></div>
        <div class="form-group"><label>账号定位</label><textarea id="accPositioning" rows="2">${escapeHtml(a.positioning||"")}</textarea></div>
        <div class="form-group"><label>内容赛道</label><input type="text" id="accTrack" value="${escapeHtml(a.track||"")}"></div>
        <div class="form-group"><label>目标受众</label><input type="text" id="accAudience" value="${escapeHtml(a.audience||"")}"></div>
        <div class="form-group"><label>写作风格</label><textarea id="accStyle" rows="2">${escapeHtml(a.style||"")}</textarea></div>
        <div class="form-group"><label>备注</label><textarea id="accNotes" rows="2">${escapeHtml(a.notes||"")}</textarea></div>
        <div class="modal-footer">
          <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">取消</button>
          <button class="btn btn-primary" onclick="saveAccount(${accountId}, this)">保存</button>
        </div>
      </div>`;
    document.body.appendChild(overlay);
  } catch (e) { toast(e.message); }
}

function showAccountCreateModal() {
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay active";
  overlay.innerHTML = `
    <div class="modal modal-lg">
      <h3>添加账号</h3>
      <div class="form-group"><label>账号名称 *</label><input type="text" id="accName" placeholder="如：GEO增长笔记"></div>
      <div class="form-group"><label>微信号</label><input type="text" id="accWechatId" placeholder="如：geo_growth"></div>
      <div class="form-group"><label>账号定位</label><textarea id="accPositioning" rows="2" placeholder="如：专注GEO/SEO营销增长的深度内容账号"></textarea></div>
      <div class="form-group"><label>内容赛道</label><input type="text" id="accTrack" placeholder="如：AI营销、GEO服务"></div>
      <div class="form-group"><label>目标受众</label><input type="text" id="accAudience" placeholder="如：企业市场/品牌负责人"></div>
      <div class="form-group"><label>写作风格</label><textarea id="accStyle" rows="2" placeholder="如：专业但不枯燥，用案例说话，每篇带数据支撑"></textarea></div>
      <div class="form-group"><label>备注</label><textarea id="accNotes" rows="2" placeholder="补充说明"></textarea></div>
      <div class="modal-footer">
        <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">取消</button>
        <button class="btn btn-primary" onclick="createAccount(this)">创建</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
}

async function createAccount(btn) {
  const overlay = btn.closest(".modal-overlay");
  const name = document.getElementById("accName").value.trim();
  if (!name) { toast("请填写账号名称"); return; }
  try {
    await api("/api/accounts", {
      method: "POST",
      body: JSON.stringify({
        name: name,
        wechat_id: document.getElementById("accWechatId").value.trim(),
        positioning: document.getElementById("accPositioning").value.trim(),
        track: document.getElementById("accTrack").value.trim(),
        audience: document.getElementById("accAudience").value.trim(),
        style: document.getElementById("accStyle").value.trim(),
        notes: document.getElementById("accNotes").value.trim()
      })
    });
    toast("账号已创建");
    overlay.remove();
    loadAccounts();
  } catch (e) { toast("创建失败: " + e.message); }
}

async function saveAccount(accountId, btn) {
  const overlay = btn.closest(".modal-overlay");
  const name = document.getElementById("accName").value.trim();
  if (!name) { toast("请填写账号名称"); return; }
  try {
    await api(`/api/accounts/${accountId}`, {
      method: "PUT",
      body: JSON.stringify({
        name: name,
        wechat_id: document.getElementById("accWechatId").value.trim(),
        positioning: document.getElementById("accPositioning").value.trim(),
        track: document.getElementById("accTrack").value.trim(),
        audience: document.getElementById("accAudience").value.trim(),
        style: document.getElementById("accStyle").value.trim(),
        notes: document.getElementById("accNotes").value.trim()
      })
    });
    toast("已保存");
    overlay.remove();
    loadAccounts();
  } catch (e) { toast("保存失败: " + e.message); }
}

async function viewAccount(accountId) {
  try {
    const a = await api(`/api/accounts/${accountId}`);
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay active";
    overlay.innerHTML = `
      <div class="modal modal-lg">
        <h3>${escapeHtml(a.name)}</h3>
        <div class="account-detail">
          <div class="detail-row"><span class="detail-label">微信号</span><span>${escapeHtml(a.wechat_id||"-")}</span></div>
          <div class="detail-row"><span class="detail-label">账号定位</span><span>${escapeHtml(a.positioning||"-")}</span></div>
          <div class="detail-row"><span class="detail-label">内容赛道</span><span>${escapeHtml(a.track||"-")}</span></div>
          <div class="detail-row"><span class="detail-label">目标受众</span><span>${escapeHtml(a.audience||"-")}</span></div>
          <div class="detail-row"><span class="detail-label">写作风格</span><span>${escapeHtml(a.style||"-")}</span></div>
          <div class="detail-row"><span class="detail-label">备注</span><span>${escapeHtml(a.notes||"-")}</span></div>
          <div class="detail-row"><span class="detail-label">创建时间</span><span>${fmtTime(a.created_at)}</span></div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">关闭</button>
          <button class="btn btn-primary" onclick="this.closest('.modal-overlay').remove();showAccountModal(${accountId})">编辑</button>
        </div>
      </div>`;
    document.body.appendChild(overlay);
  } catch (e) { toast(e.message); }
}

async function deleteAccount(accountId) {
  if (!confirm("确认删除此公众号账号？此操作不可恢复。")) return;
  try {
    await api(`/api/accounts/${accountId}`, { method: "DELETE" });
    toast("已删除");
    loadAccounts();
  } catch (e) { toast("删除失败: " + e.message); }
}

function showImportArticleModal(accountId, accountName) {
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay active";
  overlay.innerHTML = `
    <div class="modal modal-lg" style="max-width:720px">
      <h3>录入文章数据 — ${escapeHtml(accountName)}</h3>
      <p style="font-size:13px;color:var(--gray-500);margin-bottom:16px">手动录入已发布文章的基础数据，用于账号维度分析与AI优化建议</p>
      <div class="grid-2" style="gap:12px">
        <div class="form-group"><label>文章标题 *</label><input type="text" id="impTitle" placeholder="如：GEO关键词布局实战指南"></div>
        <div class="form-group"><label>原文链接</label><input type="url" id="impUrl" placeholder="https://..."></div>
        <div class="form-group"><label>发布日期</label><input type="date" id="impDate"></div>
        <div class="form-group"><label>字数（可选）</label><input type="number" id="impWordCount" value="0" min="0" placeholder="留空将自动按正文计算"></div>
        <div class="form-group"><label>阅读量</label><input type="number" id="impReads" value="0" min="0"></div>
        <div class="form-group"><label>点赞</label><input type="number" id="impLikes" value="0" min="0"></div>
        <div class="form-group"><label>分享</label><input type="number" id="impShares" value="0" min="0"></div>
        <div class="form-group"><label>评论</label><input type="number" id="impComments" value="0" min="0"></div>
        <div class="form-group"><label>收藏</label><input type="number" id="impFavorites" value="0" min="0"></div>
        <div class="form-group"><label>新增关注</label><input type="number" id="impFollows" value="0" min="0"></div>
      </div>
      <div class="form-group" style="margin-top:8px">
        <label>文章正文 <span style="color:var(--gray-400);font-weight:normal">（建议粘贴完整正文，AI分析时将作为核心内容源）</span></label>
        <textarea id="impContent" rows="10" placeholder="粘贴微信公众号正文 / 摘要 / 关键段落均可；留空则按基础数据评估"></textarea>
      </div>
      <div class="modal-footer">
        <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">取消</button>
        <button class="btn btn-primary" onclick="importArticle(${accountId}, this)">录入</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
}

async function importArticle(accountId, btn) {
  const overlay = btn.closest(".modal-overlay");
  const title = document.getElementById("impTitle").value.trim();
  if (!title) { toast("请填写文章标题"); return; }
  try {
    const content = document.getElementById("impContent").value.trim();
    const wordCountInput = parseInt(document.getElementById("impWordCount").value) || 0;
    // 字数兜底：未填则按正文字数算（去除空白）
    const finalWordCount = wordCountInput || (content ? content.replace(/\s+/g, "").length : 0);
    await api(`/api/accounts/${accountId}/articles`, {
      method: "POST",
      body: JSON.stringify({
        title: title,
        source_url: document.getElementById("impUrl").value.trim(),
        published_at: document.getElementById("impDate").value || null,
        content: content,
        word_count: finalWordCount,
        reads: parseInt(document.getElementById("impReads").value) || 0,
        likes: parseInt(document.getElementById("impLikes").value) || 0,
        shares: parseInt(document.getElementById("impShares").value) || 0,
        comments: parseInt(document.getElementById("impComments").value) || 0,
        favorites: parseInt(document.getElementById("impFavorites").value) || 0,
        follow_subs: parseInt(document.getElementById("impFollows").value) || 0
      })
    });
    toast(content ? "文章数据已录入（含正文）" : "文章数据已录入（仅基础数据）");
    overlay.remove();
    // 刷新当前页（账号详情或账号管理列表），让新数据立即显示
    if (currentPage === "account-detail" || currentPage === "accounts") {
      navigate(currentPage, window._routeParams || {});
    }
  } catch (e) { toast("录入失败: " + e.message); }
}

// ============================================================
// 数据分析
// ============================================================
async function renderAnalytics() {
  const c = document.getElementById("pageContent");
  c.innerHTML = `<div class="page-header"><h2>数据分析</h2><div class="page-desc">文章数据概览与AI优化建议</div></div>
    <div id="analyticsBody"><div class="loading-spinner"><div class="spinner"></div></div></div>`;
  try {
    const metrics = await api("/api/metrics");
    const reports = await api("/api/reports?limit=5");
    let html = "";

    // 统计卡片
    if (metrics.length > 0) {
      const totalReads = metrics.reduce((s,m) => s + (m.total_reads||0), 0);
      const totalLikes = metrics.reduce((s,m) => s + (m.total_likes||0), 0);
      const totalShares = metrics.reduce((s,m) => s + (m.total_shares||0), 0);
      const totalFollow = metrics.reduce((s,m) => s + (m.total_follow_subs||0), 0);
      html += `<div class="stats-row">
        <div class="stat-card"><div class="stat-value">${totalReads.toLocaleString()}</div><div class="stat-label">总阅读量</div></div>
        <div class="stat-card"><div class="stat-value">${totalLikes.toLocaleString()}</div><div class="stat-label">总点赞</div></div>
        <div class="stat-card"><div class="stat-value">${totalShares.toLocaleString()}</div><div class="stat-label">总分享</div></div>
        <div class="stat-card"><div class="stat-value">${totalFollow.toLocaleString()}</div><div class="stat-label">新增关注</div></div>
      </div>`;
    }

    // 文章对比图
    if (metrics.length > 0) {
      html += `<div class="card"><div class="card-title">文章阅读量对比</div><div class="chart-container"><canvas id="readsChart"></canvas></div></div>`;
    }

    // 数据导入
    html += `<div class="card">
      <div class="card-title">导入文章数据</div>
      <p style="font-size:13px;color:var(--gray-500);margin-bottom:12px">从公众号后台导出CSV文件后上传。可选择单篇文章导入，或选择账号后按标题自动匹配批量导入。</p>

      <div style="display:flex;gap:12px;align-items:flex-end;flex-wrap:wrap;margin-bottom:12px">
        <div class="form-group" style="margin-bottom:0">
          <label>导入模式</label>
          <select id="importMode" style="max-width:220px">
            <option value="single">单篇文章导入</option>
            <option value="account">按账号批量导入（按标题匹配）</option>
          </select>
        </div>

        <div class="form-group" id="singleArticleGroup" style="margin-bottom:0">
          <label>选择文章</label>
          <select id="metricArticleSelect" style="max-width:300px"></select>
        </div>

        <div class="form-group" id="accountGroup" style="margin-bottom:0;display:none">
          <label>选择账号</label>
          <select id="metricAccountSelect" style="max-width:300px"></select>
        </div>

        <div class="form-group" id="csvPreviewGroup" style="margin-bottom:0;display:none">
          <label>&nbsp;</label>
          <button class="btn-secondary" id="previewCsvBtn">预览CSV</button>
        </div>
      </div>

      <div id="csvPreviewBox" style="display:none;margin-bottom:12px"></div>

      <div class="upload-area" id="uploadArea" onclick="document.getElementById('metricFile').click()">
        <p style="color:var(--gray-400)">点击或拖拽CSV文件到此处上传</p>
        <input type="file" id="metricFile" accept=".csv" style="display:none">
      </div>
      <p id="uploadHint" style="font-size:12px;color:var(--gray-400);margin-top:8px"></p>
    </div>`;

    // AI优化建议
    html += `<div class="card"><div class="card-title">AI优化建议</div>`;
    if (reports.length > 0) {
      reports.forEach(r => {
        html += `<div style="border:1px solid var(--gray-200);border-radius:8px;padding:16px;margin-bottom:12px">
          <div style="display:flex;justify-content:space-between;margin-bottom:8px">
            <strong>${escapeHtml(r.article_title||"综合报告")}</strong>
            <span style="font-size:12px;color:var(--gray-400)">${fmtTime(r.generated_at)}</span>
          </div>
          ${r.summary ? `<p style="font-size:13px;margin-bottom:8px">${escapeHtml(r.summary)}</p>` : ""}
          ${r.suggestions ? `<p style="font-size:13px;color:var(--primary)">${escapeHtml(r.suggestions)}</p>` : ""}
        </div>`;
      });
    } else {
      html += `<p style="color:var(--gray-400);text-align:center;padding:20px">暂无分析报告。导入数据后可请求AI生成分析报告。</p>`;
    }
    html += `</div>`;

    document.getElementById("analyticsBody").innerHTML = html;

    // 填充文章选择器 + 账号选择器
    const articles = await api("/api/articles");
    const articleSelect = document.getElementById("metricArticleSelect");
    if (articleSelect) {
      articleSelect.innerHTML = articles.map(a => `<option value="${a.id}">${escapeHtml(a.title)}</option>`).join("");
    }

    let accounts = [];
    try { accounts = await api("/api/accounts") || []; } catch {}
    const accountSelect = document.getElementById("metricAccountSelect");
    if (accountSelect) {
      if (accounts.length === 0) {
        accountSelect.innerHTML = `<option value="">（暂无可用账号，请先到「账号管理」创建）</option>`;
      } else {
        accountSelect.innerHTML = accounts.map(a =>
          `<option value="${a.id}">${escapeHtml(a.name)}${a.track ? " · " + escapeHtml(a.track) : ""}</option>`
        ).join("");
      }
    }

    // 模式切换
    const modeSel = document.getElementById("importMode");
    const singleGroup = document.getElementById("singleArticleGroup");
    const accountGroup = document.getElementById("accountGroup");
    const previewGroup = document.getElementById("csvPreviewGroup");
    const previewBox = document.getElementById("csvPreviewBox");
    const uploadHint = document.getElementById("uploadHint");
    function applyMode() {
      const mode = modeSel.value;
      singleGroup.style.display = mode === "single" ? "" : "none";
      accountGroup.style.display = mode === "account" ? "" : "none";
      previewGroup.style.display = mode === "account" ? "" : "none";
      if (mode === "account") {
        uploadHint.textContent = "批量导入：CSV需包含「文章标题」列。系统会在所选账号下按标题匹配，未命中的行会被跳过并汇总提示。";
      } else {
        uploadHint.textContent = "单篇导入：所有数据行将写入当前选中的文章。";
        previewBox.style.display = "none";
        previewBox.innerHTML = "";
      }
    }
    modeSel.addEventListener("change", applyMode);
    applyMode();

    // CSV 预览
    const previewBtn = document.getElementById("previewCsvBtn");
    const fileInputForPreview = document.getElementById("metricFile");
    previewBtn.addEventListener("click", async () => {
      const file = fileInputForPreview.files[0];
      if (!file) { toast("请先选择CSV文件"); return; }
      const text = await file.text();
      const lines = text.split(/\r?\n/).filter(l => l.length > 0);
      const head = lines[0] || "";
      const cols = head.split(",");
      const headRow = cols.map(c => `<th>${escapeHtml(c.trim())}</th>`).join("");
      const dataRows = lines.slice(1, 6).map(l => {
        const cells = l.split(",");
        return "<tr>" + cells.map(c => `<td>${escapeHtml(c.trim())}</td>`).join("") + "</tr>";
      }).join("");
      previewBox.innerHTML = `
        <div style="border:1px solid var(--gray-200);border-radius:6px;padding:12px;background:var(--gray-50)">
          <div style="font-size:12px;color:var(--gray-500);margin-bottom:6px">CSV 前 5 行预览（共 ${lines.length - 1} 条数据）</div>
          <div style="overflow-x:auto"><table style="width:100%;font-size:12px;border-collapse:collapse">
            <thead><tr>${headRow}</tr></thead>
            <tbody>${dataRows}</tbody>
          </table></div>
        </div>`;
      previewBox.style.display = "";
    });

    // 渲染图表
    if (metrics.length > 0) {
      const ctx = document.getElementById("readsChart");
      if (charts.reads) charts.reads.destroy();
      charts.reads = new Chart(ctx, {
        type: "bar",
        data: {
          labels: metrics.map(m => (m.title||"").substring(0,15)),
          datasets: [{ label: "阅读量", data: metrics.map(m => m.total_reads||0),
            backgroundColor: "rgba(79,70,229,0.6)" },
            { label: "点赞", data: metrics.map(m => m.total_likes||0),
            backgroundColor: "rgba(16,185,129,0.6)" }]
        },
        options: { responsive: true, maintainAspectRatio: false }
      });
    }

    // 上传处理
    const fileInput = document.getElementById("metricFile");
    const uploadArea = document.getElementById("uploadArea");
    if (fileInput) {
      fileInput.addEventListener("change", async (e) => {
        const file = e.target.files[0];
        if (!file) return;

        const mode = document.getElementById("importMode").value;
        const formData = new FormData();
        formData.append("file", file);

        if (mode === "single") {
          const articleId = document.getElementById("metricArticleSelect").value;
          if (!articleId) { toast("请先选择文章"); return; }
          formData.append("article_id", articleId);
        } else {
          const accountId = document.getElementById("metricAccountSelect").value;
          if (!accountId) { toast("请先选择账号"); return; }
          formData.append("account_id", accountId);
          formData.append("match_by_title", "true");
        }

        try {
          const result = await apiUpload("/api/metrics/import", formData);
          // 展示更详细的反馈
          if (result.mode === "title_match") {
            const skipCount = (result.skipped || []).length;
            const skipLines = (result.skipped || []).slice(0, 5)
              .map(s => `· 「${s.title || "(空)"}」— ${s.reason}`).join("\n");
            const more = skipCount > 5 ? `\n…还有 ${skipCount - 5} 条` : "";
            toast(`成功 ${result.imported} 篇，跳过 ${skipCount} 篇${skipCount > 0 ? "\n" + skipLines + more : ""}`, 5000);
          } else {
            toast(result.message);
          }
          // 清空文件选择
          fileInput.value = "";
          renderAnalytics();
        } catch (err) { toast("导入失败: " + err.message); }
      });
    }

  } catch (e) {
    document.getElementById("analyticsBody").innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

// ============================================================
// 账号分析页（单账号维度：数据概览 / 文章列表 / AI 建议）
// ============================================================

let _accountAnalyticsId = null;
let _accountAnalyticsTab = "overview";
let _accountSuggestPollTimer = null;

// ============================================================
// 账号详情页 - 展示该账号下所有专属文章
// ============================================================
async function renderAccountDetail() {
  // 优先取 navigate 写入的 params，再兜底 popstate
  const accountId = (window._routeParams || {}).accountId
    || (history.state && history.state.params && history.state.params.accountId);
  if (!accountId) {
    navigate("accounts");
    return;
  }
  const c = document.getElementById("pageContent");
  c.innerHTML = `<div class="loading-spinner"><div class="spinner"></div></div>`;

  try {
    const a = await api(`/api/accounts/${accountId}`);
    // 取账号下所有文章
    const articles = await api(`/api/accounts/${accountId}/articles`).catch(() => []);

    const positioning = escapeHtml(a.positioning || "（未填写）");
    const style = escapeHtml(a.style || "（未填写）");
    const track = escapeHtml(a.track || "—");
    const audience = escapeHtml(a.audience || "—");
    const wechatId = escapeHtml(a.wechat_id || "—");

    // 状态分布
    const statusMap = {
      topic_selected: "选题确认", writing: "AI创作中", written: "初稿完成",
      editing: "审核修改中", formatting: "AI排版中", formatted: "排版完成",
      reviewing: "排版审核", completed: "已完成", published: "已发布"
    };
    const statusCount = {};
    articles.forEach(art => {
      const s = statusMap[art.status] || art.status;
      statusCount[s] = (statusCount[s] || 0) + 1;
    });
    const statusChips = Object.keys(statusCount).map(s =>
      `<span class="account-status-chip">${s} <strong>${statusCount[s]}</strong></span>`
    ).join("");

    c.innerHTML = `
      <div class="page-header" style="display:flex;align-items:center;gap:16px;flex-wrap:wrap">
        <button class="btn btn-outline btn-sm" onclick="navigate('accounts')">← 返回</button>
        <div class="account-avatar" style="width:48px;height:48px;font-size:20px">${escapeHtml((a.name || "?")[0])}</div>
        <div style="flex:1">
          <h2 style="margin:0">${escapeHtml(a.name)}</h2>
          <div style="color:var(--gray-500);font-size:13px;margin-top:4px">${wechatId} · 所属：${escapeHtml(a.display_name || a.username || "—")}</div>
        </div>
        <button class="btn btn-primary btn-sm" onclick="navigate('account-analytics',{accountId:${a.id}})">📊 数据分析</button>
        <button class="btn btn-outline btn-sm" onclick="showAccountModal(${a.id})">编辑账号</button>
      </div>

      <div class="account-detail-grid" style="display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:24px">
        <div class="card">
          <h4 style="margin-top:0">账号定位</h4>
          <p style="color:var(--gray-700);line-height:1.7">${positioning}</p>
        </div>
        <div class="card">
          <h4 style="margin-top:0">写作风格</h4>
          <p style="color:var(--gray-700);line-height:1.7">${style}</p>
        </div>
        <div class="card">
          <h4 style="margin-top:0">内容赛道</h4>
          <p style="color:var(--gray-700);line-height:1.7">${track}</p>
        </div>
        <div class="card">
          <h4 style="margin-top:0">目标受众</h4>
          <p style="color:var(--gray-700);line-height:1.7">${audience}</p>
        </div>
      </div>

      <div class="card" style="margin-bottom:16px">
        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px">
          <h3 style="margin:0">该账号下的文章 <span style="color:var(--gray-400);font-size:14px;font-weight:normal">（${articles.length} 篇）</span></h3>
          <div style="display:flex;gap:8px;flex-wrap:wrap">${statusChips || "<span style='color:var(--gray-400);font-size:13px'>暂无文章</span>"}</div>
        </div>
      </div>

      <div id="accountArticlesList">${renderAccountArticlesTable(articles, a.id)}</div>
    `;
  } catch (e) {
    c.innerHTML = `<div class="card"><p style="color:var(--danger)">加载失败：${e.message}</p><button class="btn btn-outline" onclick="navigate('accounts')">返回</button></div>`;
  }
}

function renderAccountArticlesTable(articles, accountId) {
  if (!articles || articles.length === 0) {
    return `<div class="card"><p style="color:var(--gray-400);text-align:center;padding:40px">该账号还没有专属文章<br><br><button class="btn btn-primary" onclick="showImportArticleModal(${accountId}, '该账号')">录入第一篇文章</button></p></div>`;
  }
  return `<div class="card"><table>
    <thead><tr><th>标题</th><th>状态</th><th>字数</th><th>创建时间</th><th>发布时间</th><th>操作</th></tr></thead>
    <tbody>${articles.map(a => {
      const statusMap = {
        topic_selected: ["选题确认","badge-gray"], writing: ["AI创作中","badge-info"],
        written: ["初稿完成","badge-info"], editing: ["审核修改中","badge-info"],
        formatting: ["AI排版中","badge-info"], formatted: ["排版完成","badge-success"],
        reviewing: ["排版审核","badge-warning"], completed: ["已完成","badge-success"],
        published: ["已发布","badge-success"]
      };
      const [label, cls] = statusMap[a.status] || [a.status, "badge-gray"];
      return `<tr>
        <td><strong>${escapeHtml(a.title)}</strong></td>
        <td><span class="badge ${cls}">${label}</span></td>
        <td>${a.word_count || 0}</td>
        <td>${fmtTime(a.created_at)}</td>
        <td>${a.published_at ? fmtTime(a.published_at) : "—"}</td>
        <td>
          <button class="btn btn-outline btn-sm" onclick="openEditor(${a.id})">查看/编辑</button>
        </td>
      </tr>`;
    }).join("")}</tbody></table></div>`;
}

async function renderAccountAnalytics() {
  // 优先从 navigate 写入的 routeParams / history.state 取，其次从 URL hash
  const accountId = (window._routeParams && window._routeParams.accountId)
    || (history.state && history.state.params && history.state.params.accountId)
    || _accountAnalyticsId;
  if (!accountId) {
    document.getElementById("pageContent").innerHTML =
      `<div class="card"><p style="color:var(--danger)">缺少 account_id 参数</p></div>`;
    return;
  }
  _accountAnalyticsId = accountId;

  const c = document.getElementById("pageContent");
  c.innerHTML = `<div class="page-header">
      <h2 id="aaTitle">账号分析 <span style="font-size:14px;color:var(--gray-400)">加载中...</span></h2>
      <div class="page-desc">单账号数据维度分析 + AI 运营建议</div>
    </div>
    <div id="aaTabs"></div>
    <div id="aaBody"><div class="loading-spinner"><div class="spinner"></div></div></div>`;

  try {
    const account = await api(`/api/accounts/${accountId}`);
    document.getElementById("aaTitle").innerHTML = `账号分析 <span style="font-size:14px;color:var(--gray-500)">· ${escapeHtml(account.name)} · ${escapeHtml(account.track || "未设赛道")}</span>`;

    document.getElementById("aaTabs").innerHTML = `
      <div class="tab-bar">
        <a class="tab-pill ${_accountAnalyticsTab === "overview" ? "active" : ""}" onclick="switchAccountAnalyticsTab('overview')">数据概览</a>
        <a class="tab-pill ${_accountAnalyticsTab === "articles" ? "active" : ""}" onclick="switchAccountAnalyticsTab('articles')">文章列表</a>
        <a class="tab-pill ${_accountAnalyticsTab === "ai" ? "active" : ""}" onclick="switchAccountAnalyticsTab('ai')">AI 建议</a>
      </div>`;

    if (_accountAnalyticsTab === "overview") return renderAccountOverviewTab(accountId);
    if (_accountAnalyticsTab === "articles") return renderAccountArticlesTab(accountId);
    return renderAccountAITab(accountId);
  } catch (e) {
    document.getElementById("aaBody").innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

function switchAccountAnalyticsTab(tab) {
  _accountAnalyticsTab = tab;
  // 切走 AI tab 时清理轮询
  if (tab !== "ai" && _accountSuggestPollTimer) {
    clearInterval(_accountSuggestPollTimer);
    _accountSuggestPollTimer = null;
  }
  renderAccountAnalytics();
}

// ---------- Tab 1: 数据概览 ----------
async function renderAccountOverviewTab(accountId) {
  const body = document.getElementById("aaBody");
  body.innerHTML = `<div class="loading-spinner"><div class="spinner"></div></div>`;
  try {
    // 复用 get_metrics_by_account... 简化：直接调 /api/metrics 取全量然后筛
    const allMetrics = await api("/api/metrics");
    const articles = await api("/api/articles?limit=200");
    const accArticles = articles.filter(a => a.account_id === accountId);
    const accArticleIds = new Set(accArticles.map(a => a.id));
    const accMetrics = allMetrics.filter(m => accArticleIds.has(m.id));

    const totalReads = accMetrics.reduce((s, m) => s + (m.total_reads || 0), 0);
    const totalLikes = accMetrics.reduce((s, m) => s + (m.total_likes || 0), 0);
    const totalShares = accMetrics.reduce((s, m) => s + (m.total_shares || 0), 0);
    const totalFollow = accMetrics.reduce((s, m) => s + (m.total_follow_subs || 0), 0);

    let html = "";
    html += `<div class="stats-row">
      <div class="stat-card"><div class="stat-value">${totalReads.toLocaleString()}</div><div class="stat-label">总阅读量</div></div>
      <div class="stat-card"><div class="stat-value">${totalLikes.toLocaleString()}</div><div class="stat-label">总点赞</div></div>
      <div class="stat-card"><div class="stat-value">${totalShares.toLocaleString()}</div><div class="stat-label">总分享</div></div>
      <div class="stat-card"><div class="stat-value">${totalFollow.toLocaleString()}</div><div class="stat-label">新增关注</div></div>
      <div class="stat-card"><div class="stat-value">${accArticles.length}</div><div class="stat-label">文章数</div></div>
    </div>`;

    if (accMetrics.length > 0) {
      html += `<div class="card"><div class="card-title">文章阅读量对比</div><div class="chart-container"><canvas id="accReadsChart"></canvas></div></div>`;
    } else {
      html += `<div class="card"><p style="color:var(--gray-400);text-align:center;padding:40px">暂无数据。在「账号管理」中录入文章，或在「数据分析」页通过 CSV 导入。</p></div>`;
    }

    body.innerHTML = html;

    if (accMetrics.length > 0) {
      const ctx = document.getElementById("accReadsChart");
      if (charts.accReads) charts.accReads.destroy();
      charts.accReads = new Chart(ctx, {
        type: "bar",
        data: {
          labels: accMetrics.map(m => (m.title || "").substring(0, 18)),
          datasets: [
            { label: "阅读量", data: accMetrics.map(m => m.total_reads || 0), backgroundColor: "rgba(79,70,229,0.6)" },
            { label: "点赞", data: accMetrics.map(m => m.total_likes || 0), backgroundColor: "rgba(16,185,129,0.6)" },
            { label: "分享", data: accMetrics.map(m => m.total_shares || 0), backgroundColor: "rgba(245,158,11,0.6)" },
          ],
        },
        options: { responsive: true, maintainAspectRatio: false },
      });
    }
  } catch (e) {
    body.innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

// ---------- Tab 2: 文章列表 ----------
async function renderAccountArticlesTab(accountId) {
  const body = document.getElementById("aaBody");
  body.innerHTML = `<div class="loading-spinner"><div class="spinner"></div></div>`;
  try {
    const articles = await api("/api/articles?limit=200");
    const allMetrics = await api("/api/metrics");
    const metricsMap = {};
    allMetrics.forEach(m => { metricsMap[m.id] = m; });
    const accArticles = articles
      .filter(a => a.account_id === accountId)
      .sort((a, b) => new Date(b.published_at || b.created_at) - new Date(a.published_at || a.created_at));

    if (accArticles.length === 0) {
      body.innerHTML = `<div class="card"><p style="color:var(--gray-400);text-align:center;padding:40px">该账号下暂无文章</p></div>`;
      return;
    }

    let html = `<div class="card"><table>
      <thead><tr><th>标题</th><th>状态</th><th>阅读</th><th>点赞</th><th>分享</th><th>关注</th><th>发布日期</th></tr></thead>
      <tbody>${accArticles.map(a => {
        const m = metricsMap[a.id] || {};
        return `<tr>
          <td><strong>${escapeHtml(a.title)}</strong></td>
          <td>${escapeHtml(a.status || "-")}</td>
          <td>${(m.total_reads || 0).toLocaleString()}</td>
          <td>${(m.total_likes || 0).toLocaleString()}</td>
          <td>${(m.total_shares || 0).toLocaleString()}</td>
          <td>${(m.total_follow_subs || 0).toLocaleString()}</td>
          <td>${fmtTime(a.published_at || a.created_at)}</td>
        </tr>`;
      }).join("")}</tbody></table></div>`;
    body.innerHTML = html;
  } catch (e) {
    body.innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

// ---------- Tab 3: AI 建议 ----------
async function renderAccountAITab(accountId) {
  const body = document.getElementById("aaBody");
  body.innerHTML = `<div class="loading-spinner"><div class="spinner"></div></div>`;
  try {
    const status = await api(`/api/accounts/${accountId}/suggest-status`);
    const reports = await api(`/api/accounts/${accountId}/reports?limit=10`);

    const cooldownSec = status.cooldown_remaining || 0;
    const allowed = status.allowed;

    let html = "";
    // 操作区
    html += `<div class="card">
      <div class="card-title">AI 运营建议</div>
      <p style="font-size:13px;color:var(--gray-500);margin-bottom:12px">基于账号画像 + 近30天数据，由大模型生成结构化建议（summary / suggestions / topic_ideas）</p>
      <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
        <button class="btn btn-primary" id="genSuggestBtn" ${allowed ? "" : "disabled"} onclick="triggerAccountSuggest(${accountId})">
          ${allowed ? "🤖 生成新建议" : `⏳ 冷却中（${formatCooldown(cooldownSec)}）`}
        </button>
        <span style="font-size:12px;color:var(--gray-400)" id="suggestStatusText">
          ${status.last_report_at ? `上次生成：${fmtTime(status.last_report_at)}` : "暂无历史建议"}
        </span>
      </div>
      <div id="suggestSpinner" style="display:none;margin-top:12px">
        <div class="loading-spinner"><div class="spinner"></div></div>
        <p style="font-size:12px;color:var(--gray-400);text-align:center;margin-top:8px">AI 正在分析账号数据，最长约 60 秒…</p>
      </div>
    </div>`;

    // 历史报告
    html += `<div class="card">
      <div class="card-title">历史建议（${reports.length} 条）</div>`;
    if (reports.length === 0) {
      html += `<p style="color:var(--gray-400);text-align:center;padding:40px">暂无历史建议，点击上方按钮生成</p>`;
    } else {
      reports.forEach((r, idx) => {
        const isLatest = idx === 0;
        html += `<div style="border:1px solid ${isLatest ? "var(--primary)" : "var(--gray-200)"};border-radius:8px;padding:16px;margin-bottom:12px">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
            <strong>${isLatest ? "📌 最新建议" : "历史报告"} · ${r.period_start} ~ ${r.period_end}</strong>
            <span style="font-size:12px;color:var(--gray-400)">${fmtTime(r.generated_at)}</span>
          </div>
          ${r.summary ? `<div style="background:var(--gray-50);padding:12px;border-radius:6px;margin-bottom:12px;font-size:13px;line-height:1.7">${escapeHtml(r.summary).replace(/\n/g, "<br>")}</div>` : ""}
          ${r.suggestions ? `<div style="margin-bottom:12px">
            <div style="font-size:13px;font-weight:600;margin-bottom:6px">📋 建议</div>
            <div style="font-size:13px;line-height:1.7;white-space:pre-line;color:var(--gray-700)">${escapeHtml(r.suggestions)}</div>
          </div>` : ""}
          ${(r.topic_ideas && r.topic_ideas.length > 0) ? `<div>
            <div style="font-size:13px;font-weight:600;margin-bottom:6px">💡 选题方向</div>
            <div style="display:grid;gap:8px">
              ${r.topic_ideas.map(t => `<div style="background:#fef3c7;padding:10px 12px;border-radius:6px;border-left:3px solid #f59e0b">
                <div style="font-weight:600;font-size:13px;margin-bottom:4px">${escapeHtml(t.title || "")}</div>
                ${t.angle ? `<div style="font-size:12px;color:var(--gray-600);margin-bottom:4px">切入：${escapeHtml(t.angle)}</div>` : ""}
                ${t.expected_effect ? `<div style="font-size:12px;color:var(--gray-600)">预期：${escapeHtml(t.expected_effect)}</div>` : ""}
              </div>`).join("")}
            </div>
          </div>` : ""}
        </div>`;
      });
    }
    html += `</div>`;

    body.innerHTML = html;
  } catch (e) {
    body.innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

function formatCooldown(sec) {
  if (sec <= 0) return "0秒";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  if (m > 0) return `${m}分${s}秒`;
  return `${s}秒`;
}

async function triggerAccountSuggest(accountId) {
  const btn = document.getElementById("genSuggestBtn");
  const spinner = document.getElementById("suggestSpinner");
  if (btn) { btn.disabled = true; btn.textContent = "生成中…"; }
  if (spinner) spinner.style.display = "";

  try {
    const r = await api(`/api/accounts/${accountId}/suggest`, { method: "POST", body: "{}" });
    if (r.code === "cooldown") {
      toast(`冷却中，${r.cooldown_remaining}秒后再试`);
      if (btn) {
        btn.disabled = true;
        btn.textContent = `⏳ 冷却中（${formatCooldown(r.cooldown_remaining)}）`;
      }
      return;
    }
    // 成功
    const tag = r.mode === "llm" ? "✅ AI 建议已生成" : "⚠️ AI 未配置，已生成占位建议";
    toast(tag, 4000);
    renderAccountAITab(accountId);
  } catch (e) {
    toast("生成失败: " + e.message);
    if (btn) { btn.disabled = false; btn.textContent = "🤖 生成新建议"; }
  } finally {
    if (spinner) spinner.style.display = "none";
  }
}

// ============================================================
// 管理面板
// ============================================================
function renderAdminOverviewPanel(ov) {
  const t = ov.totals || {};
  const fmt = n => (n || 0).toLocaleString("zh-CN");
  const memberUsers = (ov.users || []).filter(u => u.role !== "admin");
  const memberAccountCount = memberUsers.reduce((s, u) => s + (u.account_count || 0), 0);
  const memberReads = memberUsers.reduce((s, u) => s + (u.total_reads || 0), 0);

  return `
    <!-- 平台总览：5 个统计卡 + 30天趋势 -->
    <div class="card" style="margin-top:24px">
      <div class="card-title">平台总览<span style="font-size:13px;color:var(--gray-500);font-weight:normal;margin-left:8px">近 ${ov.period_days || 30} 天</span></div>
      <div class="stats-row">
        <div class="stat-card"><div class="stat-label">成员账号数</div><div class="stat-value">${memberAccountCount}</div></div>
        <div class="stat-card"><div class="stat-label">平台文章数</div><div class="stat-value">${fmt(t.articles)}</div></div>
        <div class="stat-card"><div class="stat-label">总阅读量</div><div class="stat-value">${fmt(memberReads)}</div></div>
        <div class="stat-card"><div class="stat-label">总点赞数</div><div class="stat-value">${fmt(t.total_likes)}</div></div>
        <div class="stat-card"><div class="stat-label">总分享数</div><div class="stat-value">${fmt(t.total_shares)}</div></div>
      </div>
      <div style="margin-top:16px">
        <div style="font-size:13px;color:var(--gray-500);margin-bottom:8px">每日阅读/点赞/分享趋势</div>
        <div style="height:280px">
          <canvas id="adminTrendChart"></canvas>
        </div>
      </div>
    </div>

    <!-- 成员账号总览 -->
    <div class="card" style="margin-top:24px">
      <div class="card-title">成员账号总览</div>
      ${memberUsers.length === 0
        ? `<p style="color:var(--gray-500);padding:16px 0">暂无成员账号</p>`
        : `<table>
            <thead>
              <tr>
                <th>成员</th>
                <th>角色</th>
                <th>账号数</th>
                <th>发文数</th>
                <th>总阅读</th>
                <th>总点赞</th>
                <th>总分享</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              ${memberUsers.map(u => `
                <tr>
                  <td><strong>${escapeHtml(u.display_name || u.username)}</strong><br><span style="font-size:12px;color:var(--gray-500)">@${escapeHtml(u.username)}</span></td>
                  <td><span class="badge badge-gray">成员</span></td>
                  <td>${u.account_count}</td>
                  <td>${fmt(u.total_articles)}</td>
                  <td>${fmt(u.total_reads)}</td>
                  <td>${fmt(u.total_likes)}</td>
                  <td>${fmt(u.total_shares)}</td>
                  <td>
                    <button class="btn btn-outline btn-sm" onclick="viewMemberAccounts(${u.id}, '${escapeHtml(u.display_name || u.username).replace(/'/g, "\\'")}')">查看账号</button>
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
          ${memberUsers.some(u => u.accounts && u.accounts.length > 0) ? `
            <div style="margin-top:16px">
              <div style="font-size:13px;color:var(--gray-500);margin-bottom:8px">账号明细</div>
              <table>
                <thead><tr><th>账号</th><th>所属成员</th><th>赛道</th><th>文章数</th><th>总阅读</th><th>总点赞</th><th>操作</th></tr></thead>
                <tbody>
                  ${memberUsers.flatMap(u => (u.accounts || []).map(a => `
                    <tr>
                      <td>${escapeHtml(a.name)}</td>
                      <td>${escapeHtml(u.display_name || u.username)}</td>
                      <td>${escapeHtml(a.track || "-")}</td>
                      <td>${a.article_count}</td>
                      <td>${fmt(a.total_reads)}</td>
                      <td>${fmt(a.total_likes)}</td>
                      <td><button class="btn btn-outline btn-sm" onclick="navigate('account-analytics','?account_id=${a.id}')">分析</button></td>
                    </tr>
                  `)).join("")}
                </tbody>
              </table>
            </div>
          ` : ""}`}
    </div>
  `;
}

function viewMemberAccounts(userId, userName) {
  toast(`查看 ${userName} 的账号：暂未实现自动跳转，请进入「账号管理」页面过滤`);
  navigate("accounts");
}

async function renderAdmin() {
  if (currentUser.role !== "admin") {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p>权限不足</p></div>`;
    return;
  }
  const c = document.getElementById("pageContent");
  c.innerHTML = `<div class="page-header"><h2>管理面板</h2></div>
    <div id="adminBody"><div class="loading-spinner"><div class="spinner"></div></div></div>`;
  try {
    const [users, knowledge, overview] = await Promise.all([
      api("/api/admin/users"),
      api("/api/knowledge"),
      api("/api/admin/overview?days=30")
    ]);
    let html = `<div class="grid-2">
      <div class="card">
        <div class="card-title">用户管理</div>
        <button class="btn btn-primary btn-sm" onclick="showCreateUserModal()" style="margin-bottom:16px">添加用户</button>
        <table><thead><tr><th>用户名</th><th>姓名</th><th>角色</th><th>状态</th><th>操作</th></tr></thead>
        <tbody>${users.map(u => `<tr>
          <td>${escapeHtml(u.username)}</td>
          <td>${escapeHtml(u.display_name)}</td>
          <td><span class="badge ${u.role==="admin"?"badge-info":"badge-gray"}">${u.role==="admin"?"管理员":"成员"}</span></td>
          <td><span class="badge ${u.is_active?"badge-success":"badge-danger"}">${u.is_active?"正常":"停用"}</span></td>
          <td>
            <button class="btn btn-outline btn-sm" onclick="viewUserDetail(${u.id})">查看</button>
            <button class="btn btn-outline btn-sm" onclick="toggleUser(${u.id},${u.is_active?0:1})">${u.is_active?"停用":"启用"}</button>
          </td>
        </tr>`).join("")}</tbody></table>
      </div>
      <div class="card">
        <div class="card-title">知识库管理</div>
        <div class="form-group">
          <label>分类</label>
          <select id="kbCategory" style="max-width:200px">
            <option value="product">产品定位</option>
            <option value="update">升级内容</option>
            <option value="company">公司数据</option>
            <option value="style">写作风格</option>
          </select>
        </div>
        <div class="upload-area" onclick="document.getElementById('kbFile').click()">
          <p style="color:var(--gray-400)">上传MD或PDF文件到知识库</p>
          <input type="file" id="kbFile" accept=".md,.pdf" style="display:none">
        </div>
        ${knowledge.length > 0 ? `<div style="margin-top:16px"><table><thead><tr><th>标题</th><th>分类</th><th>类型</th></tr></thead>
          <tbody>${knowledge.map(k => `<tr><td>${escapeHtml(k.title)}</td><td>${escapeHtml(k.category||"-")}</td><td>${k.file_type||"-"}</td></tr>`).join("")}</tbody></table></div>` : ""}
      </div>
    </div>

    ${renderAdminOverviewPanel(overview)}`;

    document.getElementById("adminBody").innerHTML = html;

    // 渲染趋势图
    if (overview.trend_30d && overview.trend_30d.length > 0) {
      const ctx = document.getElementById("adminTrendChart");
      if (ctx) {
        if (charts.adminTrend) charts.adminTrend.destroy();
        charts.adminTrend = new Chart(ctx, {
          type: "line",
          data: {
            labels: overview.trend_30d.map(t => t.date.slice(5)),
            datasets: [
              { label: "阅读", data: overview.trend_30d.map(t => t.reads),
                borderColor: "rgba(79,70,229,1)", backgroundColor: "rgba(79,70,229,0.1)", tension: 0.3, yAxisID: "y" },
              { label: "点赞", data: overview.trend_30d.map(t => t.likes),
                borderColor: "rgba(16,185,129,1)", backgroundColor: "rgba(16,185,129,0.1)", tension: 0.3, yAxisID: "y" },
              { label: "分享", data: overview.trend_30d.map(t => t.shares),
                borderColor: "rgba(245,158,11,1)", backgroundColor: "rgba(245,158,11,0.1)", tension: 0.3, yAxisID: "y" }
            ]
          },
          options: {
            responsive: true, maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            scales: { y: { beginAtZero: true } }
          }
        });
      }
    }

    // 知识库上传
    const kbFile = document.getElementById("kbFile");
    if (kbFile) {
      kbFile.addEventListener("change", async (e) => {
        const file = e.target.files[0];
        if (!file) return;
        const formData = new FormData();
        formData.append("file", file);
        formData.append("category", document.getElementById("kbCategory").value);
        try {
          const result = await apiUpload("/api/knowledge/import", formData);
          toast(result.message);
          renderAdmin();
        } catch (err) { toast("上传失败: " + err.message); }
      });
    }
  } catch (e) {
    document.getElementById("adminBody").innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

function showCreateUserModal() {
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay active";
  overlay.innerHTML = `
    <div class="modal">
      <h3>添加用户</h3>
      <div class="form-group"><label>用户名</label><input type="text" id="newUsername"></div>
      <div class="form-group">
        <label>密码</label>
        <div class="input-with-eye">
          <input type="password" id="newPassword">
          <span class="eye-toggle" onclick="togglePasswordEye(this, 'newPassword')">&#128065;</span>
        </div>
      </div>
      <div class="form-group"><label>姓名</label><input type="text" id="newDisplayName"></div>
      <div class="form-group"><label>角色</label><select id="newRole"><option value="member">成员</option><option value="admin">管理员</option></select></div>
      <div class="modal-footer">
        <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">取消</button>
        <button class="btn btn-primary" onclick="createUser(this)">创建</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
}

function togglePasswordEye(icon, inputId) {
  const input = document.getElementById(inputId);
  if (!input) return;
  const isPassword = input.type === "password";
  input.type = isPassword ? "text" : "password";
  icon.textContent = isPassword ? "&#128064;" : "&#128065;";
}

async function createUser(btn) {
  const overlay = btn.closest(".modal-overlay");
  try {
    await api("/api/admin/users", {
      method: "POST",
      body: JSON.stringify({
        username: document.getElementById("newUsername").value,
        password: document.getElementById("newPassword").value,
        display_name: document.getElementById("newDisplayName").value,
        role: document.getElementById("newRole").value
      })
    });
    toast("用户已创建");
    overlay.remove();
    renderAdmin();
  } catch (e) { toast("创建失败: " + e.message); }
}

async function toggleUser(userId, isActive) {
  try {
    await api(`/api/admin/users/${userId}`, {
      method: "PUT",
      body: JSON.stringify({ is_active: isActive })
    });
    toast(isActive ? "已启用" : "已停用");
    renderAdmin();
  } catch (e) { toast("操作失败: " + e.message); }
}

async function viewUserDetail(userId) {
  try {
    const u = await api(`/api/admin/users/${userId}`);
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay active";
    overlay.innerHTML = `
      <div class="modal modal-lg">
        <h3>用户详情</h3>
        <div class="account-detail">
          <div class="detail-row"><span class="detail-label">用户名</span><span>${escapeHtml(u.username)}</span></div>
          <div class="detail-row"><span class="detail-label">姓名</span><span>${escapeHtml(u.display_name)}</span></div>
          <div class="detail-row"><span class="detail-label">角色</span><span>${u.role==="admin"?"管理员":"成员"}</span></div>
          <div class="detail-row"><span class="detail-label">状态</span><span>${u.is_active?"正常":"已停用"}</span></div>
          <div class="detail-row"><span class="detail-label">注册时间</span><span>${fmtTime(u.created_at)}</span></div>
          <div class="detail-row"><span class="detail-label">密码</span><span style="color:var(--gray-400);font-size:12px">密码已加密存储，不可查看明文。可在下方重置密码。</span></div>
        </div>
        <div style="border-top:1px solid var(--gray-200);padding-top:16px;margin-top:8px">
          <div class="form-group">
            <label>新密码（留空不修改）</label>
            <div class="input-with-eye">
              <input type="password" id="resetPassword">
              <span class="eye-toggle" onclick="togglePasswordEye(this, 'resetPassword')">&#128065;</span>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">关闭</button>
          <button class="btn btn-primary" onclick="resetUserPassword(${userId}, this)">重置密码</button>
        </div>
      </div>`;
    document.body.appendChild(overlay);
  } catch (e) { toast(e.message); }
}

async function resetUserPassword(userId, btn) {
  const password = document.getElementById("resetPassword").value.trim();
  if (!password) { toast("请输入新密码"); return; }
  if (password.length < 4) { toast("密码至少4位"); return; }
  try {
    await api(`/api/admin/users/${userId}`, {
      method: "PUT",
      body: JSON.stringify({ password: password })
    });
    toast("密码已重置");
    btn.closest(".modal-overlay").remove();
  } catch (e) { toast("重置失败: " + e.message); }
}

// 启动
init();
