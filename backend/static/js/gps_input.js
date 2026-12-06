/* GPS position fields: take the device's current position, or open the typed position in Google Maps. */
(function () {
  function parse(v) {
    var m = /^\s*([-+]?\d{1,3}(?:\.\d+)?)\s*[,;\s]\s*([-+]?\d{1,3}(?:\.\d+)?)\s*$/.exec(v || "");
    return m ? [parseFloat(m[1]), parseFloat(m[2])] : null;
  }
  document.querySelectorAll("input[data-gps]").forEach(function (input) {
    var bar = document.createElement("div");
    bar.className = "gps-tools";
    var here = document.createElement("button");
    here.type = "button";
    here.className = "button";
    here.textContent = "Use my current location";
    var view = document.createElement("a");
    view.target = "_blank";
    view.rel = "noopener";
    view.textContent = "View on Google Maps";
    var note = document.createElement("span");
    note.className = "quiet";
    function refresh() {
      var p = parse(input.value);
      view.style.display = p ? "" : "none";
      if (p) view.href = "https://www.google.com/maps/search/?api=1&query=" + p[0] + "," + p[1];
    }
    if (!navigator.geolocation) here.style.display = "none";
    here.addEventListener("click", function () {
      here.disabled = true;
      note.textContent = "Finding your position…";
      navigator.geolocation.getCurrentPosition(function (pos) {
        input.value = pos.coords.latitude.toFixed(6) + ", " + pos.coords.longitude.toFixed(6);
        note.textContent = "Accurate to about " + Math.round(pos.coords.accuracy) + " m";
        here.disabled = false;
        refresh();
      }, function (err) {
        note.textContent = err.code === 1 ? "Location access was refused." : "Your position could not be found.";
        here.disabled = false;
      }, {enableHighAccuracy: true, timeout: 20000, maximumAge: 0});
    });
    input.addEventListener("input", refresh);
    bar.appendChild(here);
    bar.appendChild(view);
    bar.appendChild(note);
    var wrap = document.createElement("div");
    wrap.className = "gps-field";
    input.parentNode.insertBefore(wrap, input);
    wrap.appendChild(input);
    wrap.appendChild(bar);
    refresh();
  });
  /* Route fields: one position per line; each tap adds the device's current position as the next point. */
  document.querySelectorAll("textarea[data-gps-route]").forEach(function (area) {
    var bar = document.createElement("div");
    bar.className = "gps-tools";
    var here = document.createElement("button");
    here.type = "button";
    here.className = "button";
    here.textContent = "Add my current location";
    var note = document.createElement("span");
    note.className = "quiet";
    function count() {
      var n = area.value.split(/\n/).filter(function (l) { return parse(l); }).length;
      note.textContent = n ? n + " route point" + (n === 1 ? "" : "s") : "";
    }
    if (!navigator.geolocation) here.style.display = "none";
    here.addEventListener("click", function () {
      here.disabled = true;
      note.textContent = "Finding your position…";
      navigator.geolocation.getCurrentPosition(function (pos) {
        var line = pos.coords.latitude.toFixed(6) + ", " + pos.coords.longitude.toFixed(6);
        area.value = area.value.replace(/\s+$/, "") + (area.value.trim() ? "\n" : "") + line;
        here.disabled = false;
        count();
        note.textContent += " · last point accurate to about " + Math.round(pos.coords.accuracy) + " m";
      }, function (err) {
        note.textContent = err.code === 1 ? "Location access was refused." : "Your position could not be found.";
        here.disabled = false;
      }, {enableHighAccuracy: true, timeout: 20000, maximumAge: 0});
    });
    area.addEventListener("input", count);
    bar.appendChild(here);
    bar.appendChild(note);
    var wrap = document.createElement("div");
    wrap.className = "gps-field";
    area.parentNode.insertBefore(wrap, area);
    wrap.appendChild(area);
    wrap.appendChild(bar);
    count();
  });
})();
