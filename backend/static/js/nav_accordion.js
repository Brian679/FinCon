// Side menu: each department is a heading that opens its list; opening one closes the others.
// The department holding the current page (or the user's own department) starts open; typing in the filter opens every match.
(function () {
  function init() {
    var nav = document.getElementById("nav-sidebar");
    if (!nav) return;
    var modules = Array.prototype.slice.call(nav.querySelectorAll(":scope > .module"));
    if (modules.length < 2) return;
    nav.classList.add("nav-accordion");
    var KEY = "crdc-nav-open";
    function open(m) {
      modules.forEach(function (x) { x.classList.toggle("collapsed", x !== m); x.querySelector("caption").setAttribute("aria-expanded", x === m ? "true" : "false"); });
      try { sessionStorage.setItem(KEY, m.querySelector(".section").textContent.trim()); } catch (e) {}
    }
    modules.forEach(function (m) {
      var cap = m.querySelector("caption");
      cap.setAttribute("role", "button");
      cap.setAttribute("tabindex", "0");
      var toggle = function () { if (m.classList.contains("collapsed")) open(m); else { m.classList.add("collapsed"); cap.setAttribute("aria-expanded", "false"); } };
      cap.addEventListener("click", toggle);
      cap.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
    });
    var start = nav.querySelector(".module.current-app");
    if (!start) {
      var remembered = null;
      try { remembered = sessionStorage.getItem(KEY); } catch (e) {}
      start = modules.filter(function (m) { return m.querySelector(".section").textContent.trim() === remembered; })[0] || modules[0];
    }
    open(start);
    var filter = document.getElementById("nav-filter");
    if (filter) filter.addEventListener("input", function () {
      if (filter.value.trim()) modules.forEach(function (m) { m.classList.remove("collapsed"); });
      else open(nav.querySelector(".module.current-app") || start);
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
