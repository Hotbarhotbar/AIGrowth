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

function toast(msg) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3000);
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
  navigate("topics");
}

function renderLayout() {
  const app = document.getElementById("app");
  const adminNav = currentUser.role === "admin"
    ? `<a data-page="admin"><span class="nav-icon">&#9881;</span> 管理面板</a>` : "";
  app.innerHTML = `
    <div class="app-layout">
      <aside class="sidebar">
        <div class="sidebar-logo">内容运营系统</div>
        <nav class="sidebar-nav">
          <a data-page="topics" class="active"><span class="nav-icon">&#128293;</span> 热点趋势</a>
          <a data-page="editor"><span class="nav-icon">&#9998;</span> 写作工作台</a>
          <a data-page="articles"><span class="nav-icon">&#128196;</span> 文章管理</a>
          <a data-page="analytics"><span class="nav-icon">&#128202;</span> 数据分析</a>
          ${adminNav}
        </nav>
        <div class="sidebar-user">
          <div class="user-name">${escapeHtml(currentUser.display_name)}</div>
          <div class="user-role">${currentUser.role === "admin" ? "管理员" : "成员"}</div>
          <button class="btn-logout" onclick="logout()">退出登录</button>
        </div>
      </aside>
      <main class="main-content" id="pageContent"></main>
    </div>
  `;
  document.querySelectorAll(".sidebar-nav a").forEach(a => {
    a.addEventListener("click", (e) => {
      e.preventDefault();
      navigate(a.dataset.page);
    });
  });
}

async function logout() {
  await api("/api/auth/logout", { method: "POST" });
  window.location.href = "/login.html";
}

function navigate(page, params = {}) {
  currentPage = page;
  currentArticleId = params.articleId || null;
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  document.querySelectorAll(".sidebar-nav a").forEach(a => {
    a.classList.toggle("active", a.dataset.page === page);
  });
  const pages = { topics: renderTopics, editor: renderEditor, articles: renderArticles,
                  analytics: renderAnalytics, admin: renderAdmin };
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
  if (!topicPagination || topicPagination.total_pages <= 1) return "";
  const p = topicPagination;
  let html = `<div class="pagination">`;
  html += `<button class="btn btn-outline btn-sm" onclick="gotoPage(${p.page - 1})" ${p.page <= 1 ? "disabled" : ""}>上一页</button>`;
  for (let i = 1; i <= p.total_pages; i++) {
    html += `<button class="btn btn-sm ${i === p.page ? 'btn-primary' : 'btn-outline'}" onclick="gotoPage(${i})">${i}</button>`;
  }
  html += `<button class="btn btn-outline btn-sm" onclick="gotoPage(${p.page + 1})" ${p.page >= p.total_pages ? "disabled" : ""}>下一页</button>`;
  html += `<span style="margin-left:12px;font-size:13px;color:var(--gray-500)">共 ${p.total} 条</span>`;
  html += `</div>`;
  return html;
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
      "行业选题": "#4f46e5",
      "市场热点": "#dc2626",
      "国家政策": "#d97706",
      "研报": "#059669"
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
        const levelLabel = t.level ? `<span class="badge" style="background:${t.level==='S'?'#dc2626':t.level==='A'?'#d97706':'#6b7280'};color:#fff">${t.level}级</span>` : "";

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
            ${t.topic_reason ? `<div class="topic-reason">${escapeHtml(t.topic_reason)}</div>` : ""}
            ${t.angles ? (() => {
              try {
                const angles = typeof t.angles === 'string' ? JSON.parse(t.angles) : t.angles;
                return `<div class="topic-angles" style="margin-top:12px;display:flex;flex-wrap:wrap;gap:8px">
                  ${angles.map((a,i) => `<span class="badge" style="background:#f3f4f6;color:#374151;font-size:12px;padding:4px 10px">角度${i+1}: ${escapeHtml((a.title||'').substring(0,30))}</span>`).join("")}
                </div>`;
              } catch { return ""; }
            })() : ""}
            <div class="topic-footer">
              <div class="selection-badges">${badges}</div>
              <button class="btn btn-primary btn-sm" onclick="selectTopic(${t.id}, '${escapeHtml(t.title).replace(/'/g,"\\'")}')">选此选题写文章</button>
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

async function selectTopic(topicId, topicTitle) {
  if (!confirm(`确认选择选题「${topicTitle}」并开始创作？`)) return;
  try {
    await api(`/api/topics/${topicId}/select`, { method: "POST" });
    const article = await api("/api/articles", {
      method: "POST",
      body: JSON.stringify({ topic_id: topicId, title: topicTitle })
    });
    toast("选题成功，正在进入写作工作台...");
    // 自动请求AI写作
    await api("/api/tasks/write", {
      method: "POST",
      body: JSON.stringify({ article_id: article.id })
    });
    navigate("editor", { articleId: article.id });
  } catch (e) {
    toast("操作失败: " + e.message);
  }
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
            ${topic.topic_reason ? `<div style="font-size:12px;color:var(--gray-600);background:var(--gray-50);padding:8px;border-radius:6px;margin-bottom:12px">${escapeHtml(topic.topic_reason)}</div>` : ""}
            ${topic.selections && topic.selections.length > 0 ? `
              <div style="margin-top:12px"><div style="font-size:12px;color:var(--gray-500);margin-bottom:6px">已选此题:</div>
              ${topic.selections.map(s => `<div class="badge badge-warning" style="margin-bottom:4px">${escapeHtml(s.display_name)} &middot; ${fmtTime(s.selected_at)}</div>`).join("<br>")}
              </div>` : ""}
          ` : "<p style='color:var(--gray-400);font-size:13px'>无选题关联</p>"}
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
            <button class="btn btn-outline btn-sm" onclick="markPublished()" ${article.status==="completed"?"":"disabled"}>标记已发布</button>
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
    await api(`/api/articles/${currentArticleId}/publish`, { method: "POST" });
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
            ${currentUser.role === "admin" ? `<button class="btn btn-danger btn-sm" onclick="deleteArticle(${a.id})">删除</button>` : ""}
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
  if (!confirm("确认删除？此操作不可恢复。")) return;
  try {
    await api(`/api/articles/${id}`, { method: "DELETE" });
    toast("已删除");
    loadArticles("");
  } catch (e) { toast("删除失败: " + e.message); }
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
      <p style="font-size:13px;color:var(--gray-500);margin-bottom:12px">从公众号后台导出CSV文件后上传。CSV格式：metric_date,reads,likes,shares,comments,favorites,follow_subs</p>
      <div class="form-group">
        <label>选择文章</label>
        <select id="metricArticleSelect" style="max-width:300px"></select>
      </div>
      <div class="upload-area" id="uploadArea" onclick="document.getElementById('metricFile').click()">
        <p style="color:var(--gray-400)">点击或拖拽CSV文件到此处上传</p>
        <input type="file" id="metricFile" accept=".csv" style="display:none">
      </div>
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

    // 填充文章选择器
    const articles = await api("/api/articles");
    const select = document.getElementById("metricArticleSelect");
    if (select) {
      select.innerHTML = articles.map(a => `<option value="${a.id}">${escapeHtml(a.title)}</option>`).join("");
    }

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
        const articleId = document.getElementById("metricArticleSelect").value;
        if (!articleId) { toast("请先选择文章"); return; }
        const formData = new FormData();
        formData.append("file", file);
        formData.append("article_id", articleId);
        try {
          const result = await apiUpload("/api/metrics/import", formData);
          toast(result.message);
          renderAnalytics();
        } catch (err) { toast("导入失败: " + err.message); }
      });
    }

  } catch (e) {
    document.getElementById("analyticsBody").innerHTML = `<div class="card"><p style="color:var(--danger)">${e.message}</p></div>`;
  }
}

// ============================================================
// 管理面板
// ============================================================
async function renderAdmin() {
  if (currentUser.role !== "admin") {
    document.getElementById("pageContent").innerHTML = `<div class="card"><p>权限不足</p></div>`;
    return;
  }
  const c = document.getElementById("pageContent");
  c.innerHTML = `<div class="page-header"><h2>管理面板</h2></div>
    <div id="adminBody"><div class="loading-spinner"><div class="spinner"></div></div></div>`;
  try {
    const users = await api("/api/admin/users");
    const knowledge = await api("/api/knowledge");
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
          <td><button class="btn btn-outline btn-sm" onclick="toggleUser(${u.id},${u.is_active?0:1})">${u.is_active?"停用":"启用"}</button></td>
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
    </div>`;

    document.getElementById("adminBody").innerHTML = html;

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
      <div class="form-group"><label>密码</label><input type="password" id="newPassword"></div>
      <div class="form-group"><label>姓名</label><input type="text" id="newDisplayName"></div>
      <div class="form-group"><label>角色</label><select id="newRole"><option value="member">成员</option><option value="admin">管理员</option></select></div>
      <div class="modal-footer">
        <button class="btn btn-outline" onclick="this.closest('.modal-overlay').remove()">取消</button>
        <button class="btn btn-primary" onclick="createUser(this)">创建</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);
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

// 启动
init();
