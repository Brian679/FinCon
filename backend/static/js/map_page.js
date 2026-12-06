/* The council map: the list beside the map, layer filters, and pins (with a Google Maps API key) or Google's embedded map (without). */
(function () {
  var points = JSON.parse(document.getElementById("map-points").textContent);
  var byId = {};
  points.forEach(function (p) { byId[p.id] = p; });
  var rows = Array.prototype.slice.call(document.querySelectorAll("#map-list tbody tr"));
  var boxes = Array.prototype.slice.call(document.querySelectorAll("#map-layers input"));
  var frame = document.getElementById("map-frame");
  var map = null, markers = {}, lines = {}, info = null;

  function enabled() {
    var on = {};
    boxes.forEach(function (b) { if (b.checked) on[b.value] = true; });
    return on;
  }
  var search = document.getElementById("map-search");
  function applyLayers() {
    var on = enabled(), q = search.value.trim().toLowerCase();
    rows.forEach(function (r) {
      var show = on[r.dataset.layer] && (!q || r.textContent.toLowerCase().indexOf(q) !== -1);
      r.style.display = show ? "" : "none";
      if (markers[r.dataset.id]) markers[r.dataset.id].setVisible(!!show);
      if (lines[r.dataset.id]) lines[r.dataset.id].setVisible(!!show);
    });
  }
  function select(id, fromMap) {
    rows.forEach(function (r) { r.classList.toggle("active", r.dataset.id === id); });
    var p = byId[id];
    if (!p) return;
    if (frame) {
      frame.src = p.embed;
    } else if (map) {
      if (p.path) {
        var b = new window.google.maps.LatLngBounds();
        p.path.forEach(function (q) { b.extend({lat: q[0], lng: q[1]}); });
        map.fitBounds(b);
      } else {
        map.panTo({lat: p.lat, lng: p.lng});
        if (map.getZoom() < 14) map.setZoom(15);
      }
      openInfo(p);
    }
    if (fromMap) {
      var row = rows.filter(function (r) { return r.dataset.id === id; })[0];
      if (row) row.scrollIntoView({block: "nearest"});
    }
  }
  function esc(s) { var d = document.createElement("div"); d.textContent = s; return d.innerHTML; }
  function openInfo(p) {
    info.setContent('<div style="min-width:180px"><strong><a href="' + p.url + '">' + esc(p.title) + "</a></strong><br>" + esc(p.layer_label) +
      (p.subtitle ? "<br>" + esc(p.subtitle) : "") + '<br><a href="' + p.link + '" target="_blank" rel="noopener">' + (p.path ? "Open the route in Google Maps" : "Open in Google Maps") + "</a></div>");
    info.open({map: map, anchor: markers[p.id]});
  }
  rows.forEach(function (r) {
    r.addEventListener("click", function (e) { if (e.target.tagName !== "A") select(r.dataset.id, false); });
  });
  boxes.forEach(function (b) { b.addEventListener("change", applyLayers); });
  search.addEventListener("input", applyLayers);

  window.initCouncilMap = function () {
    var g = window.google.maps;
    map = new g.Map(document.getElementById("map-canvas"), {center: {lat: -20.19, lng: 32.62}, zoom: 9, mapTypeControl: true, streetViewControl: false});
    info = new g.InfoWindow();
    var bounds = new g.LatLngBounds();
    points.forEach(function (p) {
      var m = new g.Marker({position: {lat: p.lat, lng: p.lng}, map: map, title: p.title,
        icon: {path: g.SymbolPath.CIRCLE, scale: 7, fillColor: p.colour, fillOpacity: 0.95, strokeColor: "#fff", strokeWeight: 2}});
      m.addListener("click", function () { select(p.id, true); });
      markers[p.id] = m;
      bounds.extend(m.getPosition());
      if (p.path) {
        var line = new g.Polyline({path: p.path.map(function (q) { return {lat: q[0], lng: q[1]}; }), map: map,
          strokeColor: p.colour, strokeOpacity: 0.9, strokeWeight: 5});
        line.addListener("click", function () { select(p.id, true); });
        lines[p.id] = line;
        p.path.forEach(function (q) { bounds.extend({lat: q[0], lng: q[1]}); });
      }
    });
    if (points.length > 1) map.fitBounds(bounds); else if (points.length) { map.setCenter(bounds.getCenter()); map.setZoom(15); }
    applyLayers();
  };

  applyLayers();
  if (window.COUNCIL_MAP.key) {
    var s = document.createElement("script");
    s.src = "https://maps.googleapis.com/maps/api/js?key=" + encodeURIComponent(window.COUNCIL_MAP.key) + "&callback=initCouncilMap";
    s.async = true;
    document.head.appendChild(s);
  }
})();
