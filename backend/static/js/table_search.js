// Any table marked data-search gets a search box that filters its rows as you type.
(function () {
  function setup(table) {
    if (table.dataset.searchReady) return;
    table.dataset.searchReady = "1";
    var box = document.createElement("input");
    box.type = "search";
    box.className = "form-control mb-2 no-print table-search";
    box.placeholder = table.dataset.search || "Search";
    box.setAttribute("aria-label", box.placeholder);
    var holder = table.closest(".module, .card, .table-responsive") || table;
    holder.parentNode.insertBefore(box, holder);
    box.addEventListener("input", function () {
      var q = box.value.trim().toLowerCase();
      var rows = table.tBodies.length ? table.tBodies[0].rows : table.querySelectorAll("tr");
      Array.prototype.forEach.call(rows, function (tr) {
        if (tr.querySelector("th[scope=col]") || tr.parentNode.tagName === "THEAD") return;
        tr.style.display = !q || tr.textContent.toLowerCase().indexOf(q) !== -1 ? "" : "none";
      });
    });
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("table[data-search]").forEach(setup);
  });
})();
