// ⋮ "more options" menus: Print / Share items, and right-click or long press on a row or card opens its menu.
(function () {
  document.addEventListener("click", function (e) {
    var p = e.target.closest("[data-print]");
    if (p) { e.preventDefault(); window.print(); return; }
    var s = e.target.closest("[data-share-url]");
    if (s) {
      e.preventDefault();
      var url = s.getAttribute("data-share-url"), title = s.getAttribute("data-share-title") || document.title;
      if (navigator.share) { navigator.share({ title: title, url: url }).catch(function () {}); }
      else if (navigator.clipboard) { navigator.clipboard.writeText(url).then(function () { flash("Link copied"); }); }
      else { window.prompt("Copy this link", url); }
    }
  });
  function flash(text) {
    var d = document.createElement("div");
    d.className = "more-toast"; d.textContent = text; document.body.appendChild(d);
    setTimeout(function () { d.remove(); }, 1800);
  }
  function openMenu(el) {
    var btn = el.querySelector(".more-btn");
    if (!btn || !window.bootstrap) return false;
    el.classList.add("more-selected");
    bootstrap.Dropdown.getOrCreateInstance(btn).show();
    btn.addEventListener("hidden.bs.dropdown", function () { el.classList.remove("more-selected"); }, { once: true });
    return true;
  }
  document.addEventListener("contextmenu", function (e) {
    var el = e.target.closest("[data-more]");
    if (el && !e.target.closest("a,input,textarea,select") && openMenu(el)) e.preventDefault();
  });
  var timer = null;
  document.addEventListener("touchstart", function (e) {
    var el = e.target.closest("[data-more]");
    if (!el) return;
    timer = setTimeout(function () { timer = null; openMenu(el); }, 550);
  }, { passive: true });
  ["touchend", "touchmove", "touchcancel"].forEach(function (t) {
    document.addEventListener(t, function () { if (timer) { clearTimeout(timer); timer = null; } }, { passive: true });
  });
})();
