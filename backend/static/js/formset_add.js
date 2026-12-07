// Item tables (request for funds, payment voucher): "Add item" appends a blank row, with no fixed number of rows.
(function () {
  function setup(tbody) {
    if (tbody.dataset.formsetReady) return;
    tbody.dataset.formsetReady = "1";
    var prefix = tbody.dataset.formset, tpl = document.getElementById(prefix + "-empty");
    var total = document.querySelector("input[name=" + prefix + "-TOTAL_FORMS]");
    var max = document.querySelector("input[name=" + prefix + "-MAX_NUM_FORMS]");
    if (!tpl || !total) return;
    var btn = document.createElement("button");
    btn.type = "button"; btn.className = "button"; btn.textContent = "Add item";
    var bar = document.createElement("div"); bar.className = "formset-add no-print"; bar.appendChild(btn);
    tbody.closest("table").parentNode.insertBefore(bar, tbody.closest("table").nextSibling);
    btn.addEventListener("click", function () {
      var n = parseInt(total.value, 10) || 0;
      if (max && n >= parseInt(max.value, 10)) return;
      var holder = document.createElement("tbody");
      holder.innerHTML = tpl.innerHTML.replace(/__prefix__/g, n);
      var row = holder.firstElementChild;
      tbody.appendChild(row);
      total.value = n + 1;
      var first = row.querySelector("input:not([type=hidden]), select, textarea");
      if (first) first.focus();
      tbody.dispatchEvent(new Event("input", { bubbles: true }));
    });
  }
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("tbody[data-formset]").forEach(setup);
  });
})();
