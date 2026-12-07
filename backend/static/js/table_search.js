// Any table marked data-search gets a search box that filters its rows as you type.
(function () {
  function setup(table) {
    if (table.dataset.searchReady) return;
    table.dataset.searchReady = "1";
    var box = document.createElement("input");
    box.type = "search";
    box.className = "no-print table-search";
    box.placeholder = table.dataset.search || "Search";
    box.setAttribute("aria-label", box.placeholder);
    // admin changelist toolbar: grey bar with the magnifier, directly above the table
    var target = table.closest(".results, .table-responsive") || table;
    var bar = document.createElement("div");
    bar.className = "toolbar table-toolbar no-print";
    var icon = document.createElement("img");
    icon.src = "/static/admin/img/search.svg"; icon.alt = "";
    bar.appendChild(icon); bar.appendChild(box);
    target.parentNode.insertBefore(bar, target);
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
