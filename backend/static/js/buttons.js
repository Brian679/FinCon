/* Opposing actions (delete, reject, decline, cancel, suspend, revoke, return, refuse, void, write off, remove, deactivate,
   "No, take me back") are red; every other button is blue. Marks them by their wording so no page is missed. */
(function () {
  var OPPOSE = /^(no[, ]|delete|reject|decline|cancel|suspend|revoke|return|refuse|void|write[ -]?off|remove|deactivate|disqualify|terminate|block|withdraw|dismiss|not approved|disapprove|stop|close account|unlink)/i;
  function mark(root) {
    (root || document).querySelectorAll('button, input[type=submit], input[type=button], a.button, ul.object-tools a, .btn')
      .forEach(function (b) {
        if (b.closest('.ctx-menu, .row-menu, nav, #nav-sidebar, #header')) return;
        var t = (b.value && b.tagName === 'INPUT' ? b.value : b.textContent || '').trim();
        if (OPPOSE.test(t)) b.classList.add('btn-oppose');
      });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { mark(); }); else mark();
})();
