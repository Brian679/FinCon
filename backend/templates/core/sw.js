// Service worker. Pages and the site's CSS/JS: network first, with the last saved copy used only when offline.
// Images and fonts: cache first. The cache name carries the asset version, so each deployment replaces old files.
const CACHE = 'crdc-{{ ASSET_VERSION }}';
const PRECACHE = ['/offline/', '/static/img/logo.png', '/static/img/icon-32.png'];
self.addEventListener('install', e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(PRECACHE)).then(() => self.skipWaiting())); });
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
function networkFirst(req) {
  return fetch(req).then(resp => {
    if (resp.ok && resp.type === 'basic') { const copy = resp.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
    return resp;
  }).catch(() => caches.match(req, { ignoreSearch: req.url.includes('/static/') }).then(hit => hit || caches.match('/offline/')));
}
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET' || new URL(req.url).origin !== location.origin) return;
  const url = new URL(req.url);
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/admin/')) return;
  if (url.pathname.startsWith('/static/') && !/\.(css|js)$/.test(url.pathname)) {
    e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(resp => { const copy = resp.clone(); caches.open(CACHE).then(c => c.put(req, copy)); return resp; })));
    return;
  }
  e.respondWith(networkFirst(req));
});
