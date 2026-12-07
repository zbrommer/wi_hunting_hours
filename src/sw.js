// Service worker: offline use and Android notifications.
// Pages from this site are network-first (fresh hours whenever there's signal, the last copy when there isn't,
// or when the network takes over 4 s). Google Fonts are cache-first since their files never change.
// The home page (/, /index.html, any ?area=… link) is stored as './'; other pages (privacy.html) under their own path.
// Bump CACHE to drop old copies. Everything else (GoatCounter) passes straight through.
// The apps (iOS, Android TWA) never request Google Fonts or GoatCounter (wiApp in the page), so nothing reaches them via this worker.
// wi-v3 dropped pages cached before that change, which still linked the fonts unconditionally.
// Land map (/map/): the page is network-first like the others (stored as map/); its vendored code and glyphs
// (/map/vendor/, pinned by hash in tools/check.py) are cache-first, cached when first used (not on install, so home-page
// visitors don't download MapLibre). Bump CACHE whenever a vendor file changes. wi-v4 added the map.
// wi-v5: the move from GitHub Pages to CloudFront, so every device fetches fresh copies from the new host.
// The county map files (/map/data/) are never put in Cache Storage: the map page keeps them in IndexedDB.
// Owner-name lookups (/api/, card NA5) pass straight through too: never stored, never answered from a cache.
// wi-v6 drops anything a v5 worker could have stored for /api/ before this rule.
// Map layers (/map/layers/, LY4) pass straight through as well, with no CACHE bump: no page asked for them before, and a
// bump would delete the cached map page and vendor files that let a hunter open saved counties offline.
const CACHE = 'wi-v6';
const CORE = ['./', 'manifest.webmanifest', 'icons/icon-180.png', 'icons/icon-192.png'];

self.addEventListener('install', e => {
  self.skipWaiting();
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(CORE)).catch(() => {}));
});
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim())));

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  // Map data (owner names, removal-sensitive) is never kept in Cache Storage; the map page stores it itself with expiry.
  if (url.origin === location.origin && url.pathname.includes('/map/data/')) return;
  // Map layers (/map/layers/, LY4 Topo): range reads of the statewide DEM, and the index and county packs the map page
  // keeps itself; never stored here, so a what=off 404 is always seen and a saved pack isn't kept twice.
  if (url.origin === location.origin && url.pathname.includes('/map/layers/')) return;
  if (url.origin === location.origin && url.pathname.startsWith('/api/')) return;
  if (url.origin === location.origin) {
    // The home page under './' (queries ignored), the map page under 'map/'; everything else under its own path.
    const root = new URL(self.registration.scope).pathname, p = url.pathname;
    if (p.startsWith(root + 'map/vendor/')) {
      e.respondWith(caches.match(p).then(hit => hit || fetch(req).then(r => {
        if (r.ok) { const c = r.clone(); e.waitUntil(caches.open(CACHE).then(x => x.put(p, c))); }
        return r;
      })));
      return;
    }
    const key = p === root || p === root + 'index.html' ? './' : p === root + 'map/' || p === root + 'map/index.html' ? 'map/' : p;
    // no-cache: revalidate with the server so a reload never serves a copy from before the last deploy.
    const net = fetch(req, { cache: 'no-cache' }).then(r => {
      if (r.ok) { const c = r.clone(); e.waitUntil(caches.open(CACHE).then(x => x.put(key, c))); }
      return r;
    });
    e.waitUntil(net.catch(() => {}));
    e.respondWith(new Promise(resolve => {
      let done = false;
      const fromCache = () => caches.match(key);
      const timer = setTimeout(() => fromCache().then(r => { if (r && !done) { done = true; resolve(r); } }), 4000);
      net.then(r => { if (!done) { done = true; clearTimeout(timer); resolve(r); } },
        () => { clearTimeout(timer); fromCache().then(r => { if (!done) { done = true; resolve(r || Response.error()); } }); });
    }));
  } else if (url.hostname === 'fonts.googleapis.com' || url.hostname === 'fonts.gstatic.com') {
    e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(r => {
      if (r.ok || r.type === 'opaque') { const c = r.clone(); e.waitUntil(caches.open(CACHE).then(x => x.put(req, c))); }
      return r;
    })));
  }
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    .then(cs => cs.length ? cs[0].focus() : self.clients.openWindow('./')));
});
