/* Text alignment in tables, as in the Django admin change list:
   amounts sit flush right under a right-aligned heading; dates, record numbers and amounts never break across lines. */
(function () {
  var AMOUNT = /^(?:(?:USD|ZWG|ZAR|US\$|\$)\s?)?-?[\d,]+\.\d{2}(?:\s?(?:USD|ZWG))?$/;
  var COUNT = /^-?[\d,]+$/;
  var DATE = /^\d{1,2} [A-Z][a-z]{2} \d{4}(?:,? \d{1,2}:\d{2})?$|^\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?$/;
  var CODE = /^[A-Z]{1,6}\d{0,4}(?:-[A-Z0-9]+)+$/;
  function text(el) { return (el.textContent || '').replace(/\s+/g, ' ').trim(); }
  function align(table) {
    var body = table.tBodies[0]; if (!body) return;
    var rows = Array.prototype.filter.call(body.rows, function (r) { return !r.closest('template'); });
    var head = table.tHead && table.tHead.rows[table.tHead.rows.length - 1];
    var cols = {};
    rows.forEach(function (r) {
      if (r.cells.length < 2) return;
      Array.prototype.forEach.call(r.cells, function (c, i) {
        var t = text(c);
        if (c.colSpan > 1 || c.querySelector('input, select, textarea, button')) { (cols[i] = cols[i] || {}).mixed = true; return; }
        if (DATE.test(t) && /:\d{2}$/.test(t) && c.children.length === 0) {
          // date and time: each half stays whole, the time may drop under the date
          var cut = t.lastIndexOf(' ');
          c.innerHTML = '<span class="nowrap"></span> <span class="nowrap"></span>';
          c.firstChild.textContent = t.slice(0, cut).replace(/,$/, ''); c.lastChild.textContent = t.slice(cut + 1);
        } else if (DATE.test(t) || AMOUNT.test(t) || (CODE.test(t) && (i === 0 || c.querySelector('a')))) c.classList.add('nowrap');
        if (!t || t === '—' || t === '-') return;
        var k = cols[i] = cols[i] || { num: 0, other: 0, amount: 0 };
        if (AMOUNT.test(t)) { k.num++; k.amount++; } else if (COUNT.test(t)) k.num++; else k.other++;
      });
    });
    Object.keys(cols).forEach(function (i) {
      var k = cols[i]; if (k.mixed || !k.num || k.other || (!k.amount && +i === 0)) return;
      rows.forEach(function (r) { var c = r.cells[i]; if (c && c.colSpan === 1) c.classList.add('num'); });
      if (head && head.cells[i] && head.cells.length === rows[0].cells.length) head.cells[i].classList.add('num');
    });
  }
  function run() { document.querySelectorAll('#content table').forEach(align); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run); else run();
})();
