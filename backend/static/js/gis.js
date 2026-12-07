/* GIS map: council layers (points, lines, areas), register overlays, drawing, measuring and "what's inside". */
(function () {
  'use strict';
  var cfg = window.GIS || {};
  var data = JSON.parse(document.getElementById('gis-data').textContent);
  var regData = JSON.parse(document.getElementById('gis-registers-data').textContent);
  var csrf = (document.querySelector('[name=csrfmiddlewaretoken]') || {}).value;

  var streets = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19, attribution: '&copy; OpenStreetMap contributors'});
  var satellite = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {maxZoom: 19, attribution: 'Imagery &copy; Esri'});
  var map = L.map('gis-canvas', {layers: [streets], zoomControl: true}).setView([-20.19, 32.62], 9);
  L.control.layers({'Street map': streets, 'Satellite': satellite}, null, {position: 'topright'}).addTo(map);
  L.control.scale({imperial: false}).addTo(map);

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); }
  function fmt(n, d) { return Number(n).toLocaleString(undefined, {minimumFractionDigits: d, maximumFractionDigits: d}); }

  /* ---- measurements (same formulas as the server, gis/geometry.py) ---- */
  var R = 6378137;
  function rad(d) { return d * Math.PI / 180; }
  function ringArea(ll) {
    var t = 0;
    for (var i = 0; i < ll.length; i++) {
      var a = ll[i], b = ll[(i + 1) % ll.length];
      t += rad(b.lng - a.lng) * (2 + Math.sin(rad(a.lat)) + Math.sin(rad(b.lat)));
    }
    return Math.abs(t * R * R / 2);
  }
  function pathKm(ll, closed) {
    var t = 0, n = ll.length;
    for (var i = 0; i < n - (closed ? 0 : 1); i++) t += ll[i].distanceTo(ll[(i + 1) % n]);
    return t / 1000;
  }
  function areaText(m2) { return m2 >= 10000 ? fmt(m2 / 10000, 2) + ' ha' : fmt(m2, 0) + ' m²'; }
  function kmText(km) { return km >= 1 ? fmt(km, 2) + ' km' : fmt(km * 1000, 0) + ' m'; }

  function inRing(lat, lng, ring) {
    var inside = false;
    for (var i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      var xi = ring[i][0], yi = ring[i][1], xj = ring[j][0], yj = ring[j][1];
      if ((yi > lat) !== (yj > lat) && lng < (xj - xi) * (lat - yi) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }
  function polys(g) { return g.type === 'Polygon' ? [g.coordinates] : g.type === 'MultiPolygon' ? g.coordinates : []; }
  function contains(g, lat, lng) {
    return polys(g).some(function (p) { return inRing(lat, lng, p[0]) && !p.slice(1).some(function (h) { return inRing(lat, lng, h); }); });
  }

  /* ---- council layers ---- */
  var layers = {}, bounds = L.latLngBounds([]);
  var listBox = document.getElementById('gis-layers');
  function style(colour) { return {color: colour, weight: 2, fillColor: colour, fillOpacity: 0.18}; }
  function pointIcon(colour) {
    return L.divIcon({className: 'gis-pin', html: '<span style="background:' + colour + '"></span>', iconSize: [14, 14], iconAnchor: [7, 7]});
  }
  function bindFeature(info, f, lyr) {
    lyr.feature = f;
    lyr.on('click', function () { select(info, lyr); });
    if (f.properties && f.properties.name) lyr.bindTooltip(esc(f.properties.name), {sticky: true});
  }
  function addFeature(info, f) {
    var g = L.geoJSON(f, {
      style: function () { return style(info.colour); },
      pointToLayer: function (_f, ll) { return L.marker(ll, {icon: pointIcon(info.colour)}); },
      onEachFeature: function (ff, lyr) { bindFeature(info, ff, lyr); }
    });
    g.eachLayer(function (lyr) { info.group.addLayer(lyr); });
    return g;
  }
  data.forEach(function (d) {
    var info = {id: d.id, name: d.name, kind: d.kind, colour: d.colour, group: L.featureGroup()};
    layers[d.id] = info;
    d.features.features.forEach(function (f) { addFeature(info, f); });
    if (d.visible) { info.group.addTo(map); if (info.group.getLayers().length) bounds.extend(info.group.getBounds()); }
    var row = document.createElement('label');
    row.innerHTML = '<input type="checkbox"' + (d.visible ? ' checked' : '') + '><span class="map-dot" style="background:' + esc(d.colour) + '"></span>' +
      esc(d.name) + ' <span class="quiet">(' + d.features.features.length + ')</span>';
    row.querySelector('input').addEventListener('change', function (e) { if (e.target.checked) info.group.addTo(map); else map.removeLayer(info.group); });
    info.counter = row.querySelector('.quiet');
    listBox.appendChild(row);
  });
  if (!data.length) listBox.innerHTML = '<p class="module-note">None yet.</p>';

  /* ---- register overlays (stands, business centres, boreholes, roads ...) ---- */
  var registers = [];
  var regBox = document.getElementById('gis-registers');
  regData.forEach(function (r) {
    var grp = L.featureGroup();
    r.points.forEach(function (p) {
      var popup = '<strong>' + (p.url ? '<a href="' + esc(p.url) + '">' + esc(p.title) + '</a>' : esc(p.title)) + '</strong>' + (p.subtitle ? '<br>' + esc(p.subtitle) : '');
      if (p.path) L.polyline(p.path, {color: r.colour, weight: 4}).bindPopup(popup).addTo(grp);
      else L.circleMarker([p.lat, p.lng], {radius: 6, color: '#fff', weight: 1.5, fillColor: r.colour, fillOpacity: 1}).bindPopup(popup).addTo(grp);
    });
    registers.push({key: r.key, name: r.name, points: r.points, group: grp});
    if (regBox) {
      var row = document.createElement('label');
      row.innerHTML = '<input type="checkbox"><span class="map-dot" style="background:' + esc(r.colour) + '"></span>' + esc(r.name) + ' <span class="quiet">(' + r.points.length + ')</span>';
      row.querySelector('input').addEventListener('change', function (e) { if (e.target.checked) grp.addTo(map); else map.removeLayer(grp); });
      regBox.appendChild(row);
    }
  });
  if (bounds.isValid()) map.fitBounds(bounds, {padding: [20, 20], maxZoom: 15});

  /* ---- side panel ---- */
  var panel = document.getElementById('gis-panel'), pTitle = document.getElementById('gis-panel-title'), pBody = document.getElementById('gis-panel-body');
  var selected = null, editing = null;
  function showPanel(title, html) { pTitle.textContent = title; pBody.innerHTML = html; panel.hidden = false; }
  function hidePanel() { panel.hidden = true; if (selected) { resetStyle(selected); selected = null; } }
  function resetStyle(lyr) { if (lyr.setStyle && lyr._gisInfo) lyr.setStyle(style(lyr._gisInfo.colour)); }

  function measures(lyr) {
    var out = [];
    if (lyr instanceof L.Polygon) {
      var ll = lyr.getLatLngs(), parts = !Array.isArray(ll[0]) ? [[ll]] : !Array.isArray(ll[0][0]) ? [ll] : ll, m2 = 0, km = 0;
      parts.forEach(function (rings) { rings.forEach(function (r, i) { m2 += i === 0 ? ringArea(r) : -ringArea(r); }); km += pathKm(rings[0], true); });
      out.push(['Area', areaText(m2)], ['Perimeter', kmText(km)]);
    } else if (lyr instanceof L.Polyline) {
      var ll = lyr.getLatLngs(); ll = Array.isArray(ll[0]) ? ll.reduce(function (a, b) { return a.concat(b); }, []) : ll;
      out.push(['Length', kmText(pathKm(ll, false))]);
    } else if (lyr.getLatLng) {
      var p = lyr.getLatLng(); out.push(['Position', p.lat.toFixed(6) + ', ' + p.lng.toFixed(6)]);
    }
    return out;
  }

  function select(info, lyr) {
    if (editing) return;
    if (selected) resetStyle(selected);
    selected = lyr; lyr._gisInfo = info;
    if (lyr.setStyle) lyr.setStyle({weight: 4, fillOpacity: 0.3});
    var p = lyr.feature.properties || {};
    var rows = [['Layer', esc(info.name)]];
    if (p.ward) rows.push(['Ward', esc(p.ward)]);
    measures(lyr).forEach(function (m) { rows.push(m); });
    Object.keys(p).forEach(function (k) {
      if (['name', 'ward', 'area_ha', 'length_km'].indexOf(k) < 0 && p[k] !== null && p[k] !== '') rows.push([esc(k.charAt(0).toUpperCase() + k.slice(1).replace(/_/g, ' ')), esc(p[k])]);
    });
    var html = '<table class="w-100 gis-props"><tbody>' + rows.map(function (r) { return '<tr><th>' + r[0] + '</th><td>' + r[1] + '</td></tr>'; }).join('') + '</tbody></table>';
    html += '<div class="gis-actions">';
    if (lyr instanceof L.Polygon) html += '<button type="button" class="button" id="gis-inside">What\'s inside</button>';
    if (cfg.canManage) html += '<button type="button" class="button" id="gis-edit">Edit</button><button type="button" class="button deletelink" id="gis-delete">Delete</button>';
    html += '</div><div id="gis-inside-out"></div>';
    showPanel(p.name || info.name, html);
    var b;
    if ((b = document.getElementById('gis-inside'))) b.onclick = function () { inside(lyr); };
    if ((b = document.getElementById('gis-edit'))) b.onclick = function () { edit(info, lyr); };
    if ((b = document.getElementById('gis-delete'))) b.onclick = function () { remove(info, lyr); };
  }

  function inside(lyr) {
    var g = lyr.toGeoJSON().geometry, out = document.getElementById('gis-inside-out'), html = '', total = 0;
    registers.forEach(function (r) {
      var hits = r.points.filter(function (p) { return contains(g, p.lat, p.lng); });
      if (!hits.length) return;
      total += hits.length;
      html += '<h3>' + esc(r.name) + ' (' + hits.length + ')</h3><ul>' + hits.slice(0, 50).map(function (p) {
        return '<li>' + (p.url ? '<a href="' + esc(p.url) + '">' + esc(p.title) + '</a>' : esc(p.title)) + '</li>'; }).join('') + (hits.length > 50 ? '<li>…</li>' : '') + '</ul>';
    });
    Object.keys(layers).forEach(function (id) {
      var info = layers[id], hits = [];
      if (info.kind !== 'point') return;
      info.group.eachLayer(function (m) { if (m.getLatLng && m !== lyr) { var ll = m.getLatLng(); if (contains(g, ll.lat, ll.lng)) hits.push(m.feature.properties.name || info.name); } });
      if (!hits.length) return;
      total += hits.length;
      html += '<h3>' + esc(info.name) + ' (' + hits.length + ')</h3><ul>' + hits.slice(0, 50).map(function (n) { return '<li>' + esc(n) + '</li>'; }).join('') + '</ul>';
    });
    out.innerHTML = total ? html : '<p class="module-note">Nothing inside.</p>';
  }

  function send(url, body) {
    return fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf}, credentials: 'same-origin', body: JSON.stringify(body)})
      .then(function (r) { return r.json().then(function (j) { if (!r.ok) throw new Error(j.error || 'The change was not saved.'); return j; }); });
  }

  function kindOf(lyr) { return lyr instanceof L.Polygon ? 'polygon' : lyr instanceof L.Polyline ? 'line' : 'point'; }
  function layerOptions(current, kind) {
    return Object.keys(layers).filter(function (id) { return !kind || layers[id].kind === kind; })
      .map(function (id) { return '<option value="' + id + '"' + (id === current ? ' selected' : '') + '>' + esc(layers[id].name) + '</option>'; }).join('');
  }

  function featureForm(title, f, layerId, kind, onSave, onCancel, extra) {
    var p = (f && f.properties) || {};
    var custom = Object.keys(p).filter(function (k) { return ['name', 'ward', 'area_ha', 'length_km'].indexOf(k) < 0; });
    var html = '<div class="gis-form">' +
      '<div class="form-row"><label class="required" for="gf-layer">Layer:</label><select id="gf-layer">' + layerOptions(layerId, kind) + '</select></div>' +
      '<div class="form-row"><label for="gf-name">Name:</label><input id="gf-name" type="text" maxlength="200" value="' + esc(p.name || '') + '"></div>' +
      '<div class="form-row"><label for="gf-ward">Ward:</label><input id="gf-ward" type="number" min="1" max="999" value="' + esc(p.ward || '') + '"></div>' +
      '<div class="form-row"><label for="gf-props">Details:</label><textarea id="gf-props" rows="4" placeholder="key = value">' +
      esc(custom.map(function (k) { return k + ' = ' + p[k]; }).join('\n')) + '</textarea></div>' +
      (extra || '') + '<p class="errornote" id="gf-error" hidden></p>' +
      '<div class="submit-row"><input type="button" class="default" id="gf-save" value="Save"><a href="#" class="button cancel-link" id="gf-cancel">Cancel</a></div></div>';
    showPanel(title, html);
    document.getElementById('gf-cancel').onclick = function (e) { e.preventDefault(); onCancel(); };
    document.getElementById('gf-save').onclick = function () {
      var props = {};
      document.getElementById('gf-props').value.split('\n').forEach(function (line) {
        var i = line.indexOf('='); if (i > 0) props[line.slice(0, i).trim()] = line.slice(i + 1).trim();
      });
      var btn = this; btn.disabled = true;
      onSave({layer: document.getElementById('gf-layer').value, name: document.getElementById('gf-name').value.trim(),
              ward: document.getElementById('gf-ward').value, properties: props})
        .catch(function (err) { var e = document.getElementById('gf-error'); e.textContent = err.message; e.hidden = false; btn.disabled = false; });
    };
  }

  function placeSaved(json, oldLyr, oldInfo) {
    if (oldLyr && oldInfo) oldInfo.group.removeLayer(oldLyr);
    var info = layers[json.layerId];
    addFeature(info, json.feature);
    if (!map.hasLayer(info.group)) info.group.addTo(map);
    Object.keys(layers).forEach(function (id) { layers[id].counter.textContent = '(' + layers[id].group.getLayers().length + ')'; });
    var added = null; info.group.eachLayer(function (l) { if (l.feature && l.feature.id === json.feature.id) added = l; });
    if (added) select(info, added);
  }

  function edit(info, lyr) {
    var shape = lyr.editing;
    editing = lyr;
    if (shape) shape.enable(); else if (lyr.dragging) lyr.dragging.enable();
    function stop() { if (shape) shape.disable(); else if (lyr.dragging) lyr.dragging.disable(); editing = null; }
    featureForm('Edit', lyr.feature, info.id, kindOf(lyr), function (body) {
      body.geometry = lyr.toGeoJSON().geometry;
      return send(cfg.base + 'features/' + lyr.feature.id + '/', body).then(function (f) {
        stop(); placeSaved({layerId: body.layer, feature: f}, lyr, info);
      });
    }, function () {
      stop(); info.group.removeLayer(lyr); addFeature(info, lyr.feature); hidePanel();
    });
  }

  function remove(info, lyr) {
    if (!window.confirm('Delete "' + ((lyr.feature.properties || {}).name || 'this feature') + '"?')) return;
    send(cfg.base + 'features/' + lyr.feature.id + '/delete/', {}).then(function () {
      info.group.removeLayer(lyr); info.counter.textContent = '(' + info.group.getLayers().length + ')'; selected = null; hidePanel();
    }).catch(function (e) { window.alert(e.message); });
  }

  /* ---- drawing and measuring ---- */
  var shapeOpts = {shapeOptions: {color: '#417690', weight: 3}, showArea: true, metric: true};
  var handlers = {
    marker: function () { return new L.Draw.Marker(map, {icon: pointIcon('#417690')}); },
    polyline: function () { return new L.Draw.Polyline(map, shapeOpts); },
    polygon: function () { return new L.Draw.Polygon(map, Object.assign({allowIntersection: false}, shapeOpts)); },
    rectangle: function () { return new L.Draw.Rectangle(map, shapeOpts); }
  };
  var active = null, mode = null, sketch = L.featureGroup().addTo(map);
  function start(kind, m) {
    if (active) active.disable();
    if (editing) return;
    mode = m; active = handlers[kind](); active.enable();
  }
  document.querySelectorAll('[data-draw]').forEach(function (b) { b.addEventListener('click', function () { start(b.dataset.draw, 'draw'); }); });
  document.querySelectorAll('[data-measure]').forEach(function (b) { b.addEventListener('click', function () { start(b.dataset.measure, 'measure'); }); });


  map.on(L.Draw.Event.CREATED, function (e) {
    var lyr = e.layer; active = null;
    sketch.clearLayers(); sketch.addLayer(lyr);
    if (mode === 'measure') {
      var m = measures(lyr);
      showPanel('Measurement', '<table class="w-100 gis-props"><tbody>' + m.map(function (r) { return '<tr><th>' + r[0] + '</th><td>' + r[1] + '</td></tr>'; }).join('') +
        '</tbody></table><div class="gis-actions"><button type="button" class="button" id="gis-clear">Clear</button>' +
        (lyr instanceof L.Polygon ? '<button type="button" class="button" id="gis-inside">What\'s inside</button>' : '') + '</div><div id="gis-inside-out"></div>');
      document.getElementById('gis-clear').onclick = function () { sketch.clearLayers(); hidePanel(); };
      var ib = document.getElementById('gis-inside'); if (ib) ib.onclick = function () { inside(lyr); };
      return;
    }
    var kind = kindOf(lyr);
    if (!layerOptions(null, kind)) {
      showPanel('New feature', '<p class="errornote">' + {polygon: 'There is no layer for areas.', line: 'There is no layer for lines.', point: 'There is no layer for points.'}[kind] +
        '</p><div class="gis-actions"><a class="button" href="' + cfg.base + 'layers/new/">Add layer</a></div>');
      sketch.clearLayers();
      return;
    }
    var extra = '<table class="w-100 gis-props"><tbody>' + measures(lyr).map(function (r) { return '<tr><th>' + r[0] + '</th><td>' + r[1] + '</td></tr>'; }).join('') + '</tbody></table>';
    featureForm('New feature', null, null, kind, function (body) {
      body.geometry = lyr.toGeoJSON().geometry;
      return send(cfg.newUrl, body).then(function (f) { sketch.clearLayers(); placeSaved({layerId: body.layer, feature: f}); });
    }, function () { sketch.clearLayers(); hidePanel(); }, extra);
  });

  /* ---- search, coordinates, my location ---- */
  var search = document.getElementById('gis-search');
  search.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    var q = search.value.trim().toLowerCase(); if (!q) return;
    var gps = q.match(/^\s*(-?\d+(?:\.\d+)?)\s*[,\s]\s*(-?\d+(?:\.\d+)?)\s*$/);
    if (gps) { map.setView([+gps[1], +gps[2]], 16); L.popup().setLatLng([+gps[1], +gps[2]]).setContent(esc(search.value)).openOn(map); return; }
    var hit = null;
    Object.keys(layers).some(function (id) {
      layers[id].group.eachLayer(function (l) { if (!hit && ((l.feature.properties || {}).name || '').toLowerCase().indexOf(q) >= 0) hit = [layers[id], l]; });
      return hit;
    });
    if (hit) {
      if (!map.hasLayer(hit[0].group)) hit[0].group.addTo(map);
      if (hit[1].getBounds) map.fitBounds(hit[1].getBounds(), {maxZoom: 17, padding: [40, 40]}); else map.setView(hit[1].getLatLng(), 17);
      select(hit[0], hit[1]);
      return;
    }
    registers.some(function (r) {
      var p = r.points.filter(function (x) { return (x.title || '').toLowerCase().indexOf(q) >= 0; })[0];
      if (p) { if (!map.hasLayer(r.group)) r.group.addTo(map); map.setView([p.lat, p.lng], 17); L.popup().setLatLng([p.lat, p.lng]).setContent(esc(p.title)).openOn(map); }
      return p;
    });
  });
  var coords = document.getElementById('gis-coords');
  map.on('mousemove', function (e) { coords.textContent = e.latlng.lat.toFixed(6) + ', ' + e.latlng.lng.toFixed(6); });
  document.getElementById('gis-locate').addEventListener('click', function () { map.locate({setView: true, maxZoom: 16}); });
  map.on('locationfound', function (e) { L.circle(e.latlng, {radius: e.accuracy, color: '#417690', weight: 1}).addTo(sketch); });
})();
