// Record options, as in the admin: a row opens with one click / tap; a long press (touch or mouse) or right-click
// pops its options up at the pointer. Print / Share items work anywhere.
(function () {
  var pop = null, openedAt = 0;

  function flash(text) {
    var d = document.createElement("div");
    d.className = "more-toast"; d.textContent = text; document.body.appendChild(d);
    setTimeout(function () { d.remove(); }, 1800);
  }

  function closeMenu() {
    if (!pop) return;
    pop.remove(); pop = null;
    document.querySelectorAll(".more-selected").forEach(function (r) { r.classList.remove("more-selected"); });
  }

  function openMenu(row, x, y) {
    var html = "";
    row.querySelectorAll(".row-menu").forEach(function (m) { if (m.closest("[data-more]") === row) html += m.innerHTML; });
    if (!html) return false;
    closeMenu();
    pop = document.createElement("div");
    pop.className = "ctx-menu"; pop.setAttribute("role", "menu");
    pop.innerHTML = html;
    pop.querySelectorAll("a,button").forEach(function (a) { a.setAttribute("role", "menuitem"); });
    document.body.appendChild(pop);
    row.classList.add("more-selected");
    var w = pop.offsetWidth, h = pop.offsetHeight, vw = window.innerWidth, vh = window.innerHeight;
    pop.style.left = Math.max(6, Math.min(x, vw - w - 6)) + window.scrollX + "px";
    pop.style.top = Math.max(6, (y + h > vh - 6 ? y - h : y)) + window.scrollY + "px";
    openedAt = Date.now();
    var first = pop.querySelector("a,button"); if (first) first.focus({ preventScroll: true });
    return true;
  }

  document.addEventListener("click", function (e) {
    var p = e.target.closest("[data-print]");
    if (p) { e.preventDefault(); closeMenu(); window.print(); return; }
    var s = e.target.closest("[data-share-url]");
    if (s) {
      e.preventDefault(); closeMenu();
      var url = s.getAttribute("data-share-url"), title = s.getAttribute("data-share-title") || document.title;
      if (navigator.share) { navigator.share({ title: title, url: url }).catch(function () {}); }
      else if (navigator.clipboard) { navigator.clipboard.writeText(url).then(function () { flash("Link copied"); }); }
      else { window.prompt("Copy this link", url); }
      return;
    }
    if (pop && !pop.contains(e.target)) { closeMenu(); e.preventDefault(); return; }
    if (pop) return;
    // one click on a row opens the record (links, buttons and fields inside the row keep their own behaviour)
    var row = e.target.closest("[data-href]");
    if (!row || e.target.closest("a,button,input,select,textarea,label,summary,details,.action-checkbox") || Date.now() - openedAt < 400) return;
    if (window.getSelection && String(window.getSelection()).length) return;
    if (e.ctrlKey || e.metaKey || row.getAttribute("data-target") === "_blank") window.open(row.getAttribute("data-href"), "_blank");
    else window.location.href = row.getAttribute("data-href");
  });

  document.addEventListener("contextmenu", function (e) {
    var row = e.target.closest("[data-more]");
    if (row && !e.target.closest("input,textarea,select") && openMenu(row, e.clientX, e.clientY)) e.preventDefault();
  });

  // long press: touch, or holding the mouse button
  var timer = null, sx = 0, sy = 0, suppressClick = false;
  function start(row, x, y) {
    sx = x; sy = y;
    timer = setTimeout(function () { timer = null; if (openMenu(row, x, y)) suppressClick = true; }, 550);
  }
  function cancel() { if (timer) { clearTimeout(timer); timer = null; } }
  document.addEventListener("touchstart", function (e) {
    var row = e.target.closest("[data-more]");
    if (row && e.touches.length === 1) start(row, e.touches[0].clientX, e.touches[0].clientY);
  }, { passive: true });
  document.addEventListener("touchmove", function (e) {
    if (timer && e.touches.length && (Math.abs(e.touches[0].clientX - sx) > 10 || Math.abs(e.touches[0].clientY - sy) > 10)) cancel();
  }, { passive: true });
  document.addEventListener("touchend", function (e) { cancel(); if (suppressClick) { e.preventDefault(); suppressClick = false; } });
  document.addEventListener("touchcancel", cancel, { passive: true });
  document.addEventListener("mousedown", function (e) {
    if (e.button !== 0) return;
    var row = e.target.closest("[data-more]");
    if (row && !e.target.closest("input,textarea,select")) start(row, e.clientX, e.clientY);
  });
  document.addEventListener("mousemove", function (e) { if (timer && (Math.abs(e.clientX - sx) > 6 || Math.abs(e.clientY - sy) > 6)) cancel(); });
  document.addEventListener("mouseup", cancel);
  document.addEventListener("click", function (e) {
    if (suppressClick) { suppressClick = false; e.preventDefault(); e.stopPropagation(); }
  }, true);

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeMenu();
    // keyboard: the context-menu key or Shift+F10 on a focused row
    if ((e.key === "ContextMenu" || (e.shiftKey && e.key === "F10")) && document.activeElement) {
      var row = document.activeElement.closest("[data-more]");
      if (row) { var r = row.getBoundingClientRect(); if (openMenu(row, r.left + 24, r.bottom)) e.preventDefault(); }
    }
  });
  window.addEventListener("resize", closeMenu);

  // admin actions: tick rows, "select all", and the "n of N selected" counter
  function countSelected(form) {
    var boxes = form.querySelectorAll("input.action-select"), n = 0;
    boxes.forEach(function (b) { if (b.checked) n++; var tr = b.closest("tr"); if (tr) tr.classList.toggle("selected", b.checked); });
    var c = form.querySelector(".action-counter"); if (c) c.textContent = n + " of " + boxes.length + " selected";
    var t = form.querySelector("#action-toggle"); if (t) t.checked = n > 0 && n === boxes.length;
  }
  document.addEventListener("change", function (e) {
    var form = e.target.closest("form"); if (!form) return;
    if (e.target.id === "action-toggle") form.querySelectorAll("input.action-select").forEach(function (b) { b.checked = e.target.checked; });
    if (e.target.id === "action-toggle" || e.target.classList.contains("action-select")) countSelected(form);
  });
})();
