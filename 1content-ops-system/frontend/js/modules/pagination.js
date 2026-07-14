// 选题页分页：始终只呈现当前页附近的可操作页码，避免大量页码挤出容器。
(function () {
  function getVisiblePages(currentPage, totalPages) {
    if (totalPages <= 7) return Array.from({ length: totalPages }, (_, index) => index + 1);

    const pages = [1];
    const start = Math.max(2, currentPage - 2);
    const end = Math.min(totalPages - 1, currentPage + 2);

    if (start > 2) pages.push("ellipsis-left");
    for (let page = start; page <= end; page += 1) pages.push(page);
    if (end < totalPages - 1) pages.push("ellipsis-right");
    pages.push(totalPages);
    return pages;
  }

  window.buildPaginationMarkup = function buildPaginationMarkup(pagination, actionName) {
    if (!pagination || pagination.total_pages <= 1) return "";

    const { page, total, total_pages: totalPages } = pagination;
    const buttons = getVisiblePages(page, totalPages).map((item) => {
      if (typeof item !== "number") return `<span class="pagination-ellipsis" aria-hidden="true">…</span>`;
      const current = item === page;
      return `<button class="pagination-page ${current ? "is-current" : ""}" onclick="${actionName}(${item})" ${current ? 'aria-current="page"' : ""}>${item}</button>`;
    }).join("");

    return `<nav class="pagination" aria-label="选题列表分页">
      <button class="pagination-action" onclick="${actionName}(${page - 1})" ${page <= 1 ? "disabled" : ""}><span aria-hidden="true">←</span><span>上一页</span></button>
      <div class="pagination-pages">${buttons}</div>
      <button class="pagination-action" onclick="${actionName}(${page + 1})" ${page >= totalPages ? "disabled" : ""}><span>下一页</span><span aria-hidden="true">→</span></button>
      <span class="pagination-total">共 <strong>${total}</strong> 条</span>
    </nav>`;
  };
}());
