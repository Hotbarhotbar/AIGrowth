// 应用壳层：导航与用户身份信息。
// 页面业务与 API 调用保留在 app.js，避免界面骨架和业务页面继续耦合。
(function () {
  window.renderAppLayout = function renderAppLayout() {
    const app = document.getElementById("app");
    const adminNav = currentUser.role === "admin"
      ? `<a data-page="admin"><span class="nav-icon nav-icon-admin" aria-hidden="true"></span><span>管理面板</span></a>`
      : "";

    app.innerHTML = `
      <div class="app-layout">
        <aside class="sidebar">
          <div class="sidebar-logo">
            <span class="sidebar-mark" aria-hidden="true"></span>
            <span><strong>内容运营系统</strong><small>EDITORIAL SIGNAL DESK</small></span>
          </div>
          <nav class="sidebar-nav" aria-label="主导航">
            <div class="nav-section-label">内容流</div>
            <a data-page="topics" class="active"><span class="nav-icon nav-icon-topics" aria-hidden="true"></span><span>热点趋势</span></a>
            <a data-page="editor"><span class="nav-icon nav-icon-editor" aria-hidden="true"></span><span>写作工作台</span></a>
            <a data-page="articles"><span class="nav-icon nav-icon-articles" aria-hidden="true"></span><span>文章管理</span></a>
            <div class="nav-section-label">资产与复盘</div>
            <a data-page="accounts"><span class="nav-icon nav-icon-accounts" aria-hidden="true"></span><span>账号管理</span></a>
            <a data-page="analytics"><span class="nav-icon nav-icon-analytics" aria-hidden="true"></span><span>数据分析</span></a>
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

    document.querySelectorAll(".sidebar-nav a").forEach((link) => {
      link.addEventListener("click", (event) => {
        event.preventDefault();
        navigate(link.dataset.page);
      });
    });
  };
}());
