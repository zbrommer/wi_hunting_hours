// Service worker: offline use and Android notifications.
// Pages from this site are network-first (fresh hours whenever there's signal, the last copy when there isn't,
// when the whole page isn't here after 4 s, or when it stops halfway).
// The home page (/, /index.html, any ?area=… link) is stored as './'; other pages (questions/, chart/, privacy.html) under their own
// path.
// Bump CACHE to drop old copies. Everything else (GoatCounter) passes straight through.
// The apps (iOS, Android TWA) never request GoatCounter (wiApp in the page), so nothing reaches it via this worker.
// wi-v3 dropped pages cached before that change, which still linked the fonts unconditionally.
// Land map (/map/): the page is network-first like the others (stored as map/); its vendored code, glyphs and fonts
// (/map/vendor/, pinned by hash in tools/check.py) are cache-first, cached when first used (not on install, so home-page
// visitors don't download MapLibre). wi-v4 added the map.
// The map page is stored only by keepMap (FT1b), after every vendor file its own tags name is stored, so the stored page and
// its MapLibre always belong together. A vendor file is never changed under its name: a new version gets a new file name
// (check_ft1b), which needs no CACHE bump. The first visit's page and MapLibre load before this worker controls it, so the
// map page asks for keepMap itself ('keep-map').
// wi-v5: the move from GitHub Pages to CloudFront, so every device fetches fresh copies from the new host.
// The county map files (/map/data/) are never put in Cache Storage: the map page keeps them in IndexedDB.
// Owner-name lookups (/api/, card NA5) pass straight through too: never stored, never answered from a cache.
// wi-v6 drops anything a v5 worker could have stored for /api/ before this rule.
// Map layers (/map/layers/, LY4) pass straight through as well, with no CACHE bump: no page asked for them before, and a
// bump would delete the cached map page and vendor files that let a hunter open saved counties offline. The wind file
// (/map/wx/, WX1) is the same.
const CACHE = 'wi-v6';
const CORE = ['./', 'manifest.webmanifest', 'icons/icon-180.png', 'icons/icon-192.png'];

// Pages kept for no signal besides the hours page: each by itself, given up after 10 seconds, and then the copy that was there
// stays. A new worker asks for all of them; after that a visit to the hours page, once the page itself has come from the network,
// asks for one that is missing or whose copy (x-kept: when it was put there) is over a day old, so a corrected time gets here.
const EXTRA = ['questions/', 'chart/', 'zones/', 'zones/towns.json', 'deer/', 'seasons/'];
// What's open today says how old its season dates are, like the hours page (putHome): its copy has the day written into it.
const body = async (p, r) => p.endsWith('seasons/') ? (await r.text()).replace('<div id="today"', '<div id="today" data-kept="' + Date.now() + '"') : r.blob();
const extras = all => Promise.all(EXTRA.map(async p => {
  const ac = new AbortController(), to = setTimeout(() => ac.abort(), 1e4);
  try {
    const c = await caches.open(CACHE);
    const old = all ? null : await c.match(p), at = old ? +old.headers.get('x-kept') : 0;
    if (at && Math.abs(Date.now() - at) < 864e5) return;
    const r = await fetch(p, { cache: 'no-cache', signal: ac.signal });
    if (!r.ok) return;
    const h = new Headers(r.headers);
    h.set('x-kept', Date.now());
    await c.put(p, new Response(await body(p, r), { headers: h }));
  } catch (err) {} finally { clearTimeout(to); }
}));

self.addEventListener('install', e => {
  self.skipWaiting();
  const n = ++visits;
  e.waitUntil(caches.open(CACHE).then(c => Promise.all(CORE.map(p => (p === './' ? fetch(p).then(r => r.ok && putHome(r, n)) : c.add(p)).catch(() => {})))).catch(() => {}));  // each by itself: an icon that fails doesn't cost the hours page its copy
  // Not waited for: a stalled answer must not keep this worker, and so the hours page, from working with no signal.
  extras(true);
});
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim())));

// The vendor files the page is fetching right now (path -> stored, or failed), so keepMap doesn't fetch them a second time.
// Only keepMap waits on these, and never for longer than LIMIT: a page's own request goes out by itself, always.
const FLY = new Map(), LIMIT = 12e4;
const limited = f => { const ac = new AbortController(), to = setTimeout(() => ac.abort(), LIMIT); return f(ac.signal).finally(() => clearTimeout(to)); };
// The vendor files a map page needs to open: the ones its script and link tags name.
const MAP = new URL('map/', self.registration.scope).pathname;
const mapFiles = html => [...html.matchAll(/<(?:script|link)\b[^>]*?\s(?:src|href)="(vendor\/[^"?#]+)"/g)].map(m => MAP + m[1]);
// Labels: kept too when they can be, but the page opens without them.
const GLYPHS = ['noto-regular', 'noto-medium'].map(f => MAP + 'vendor/glyphs/' + f + '/0-255.pbf');
// The website's fonts (87 KB): kept when the hours page or the map page asks ('keep-fonts', never from an app), once it has drawn; the pages open
// without them too. Side by side, and apart from the pages: a font that fails or stalls costs no other font and no page its copy.
const FONTS = ['barlow-v13-400', 'barlow-v13-500', 'barlow-v13-600', 'barlow-condensed-v13-700'].map(f => MAP + 'vendor/fonts/' + f + '.woff2');
const have = async (c, p) => {
  if (await c.match(p)) return;
  const f = FLY.get(p);
  if (f) await limited(s => Promise.race([f, new Promise(k => { s.onabort = k; })])).catch(() => {});
  if (f && await c.match(p)) return;
  await limited(async signal => { const r = await fetch(p, { signal }); if (!r.ok) throw new Error('HTTP ' + r.status); await c.put(p, r); });
};
// Visits are numbered as they start, so a slow page that ends after a newer visit's was kept never takes its place.
let visits = 0;
const LAST = { home: 0, map: 0 };  // the visit whose page is kept
// Where the map page's copy has its day, like the hours page's (putHome): when it is over 30 days old, the card no longer says that no waterfowl season is open (HP9b).
const SPOT = '<section class="sheet" id="spot"', dated = (t, headers, day) => new Response(t.replace(SPOT, SPOT + ' data-kept="' + day + '"'), { headers });
// Keep the map page (r: its answer from the network; none = the page asked) with what it needs to open offline. The page is
// put last: when a file can't be fetched or stored, the copy that was there stays, whole, and the next visit tries again.
// When the page asks, a whole copy already there is left alone; else mode says how to ask: 'force-cache' = the browser's own
// copy of the load just done, when the visit was to the plain address; 'no-cache' = checked with the server, when it had a
// query (the browser's plain copy can be old). Only the plain address is asked for and nothing of the visit's own address
// (?…) is stored. One at a time.
async function keepNow(r, mode, n) {
  const c = await caches.open(CACHE), old = await c.match('map/'), had = old ? await old.text() : '', was = mapFiles(had);
  if (!r) {
    if (was.length && (await Promise.all(was.map(p => c.match(p)))).every(Boolean)) {
      // A copy the worker before this one kept has no day yet: the day the server sent it.
      if (!had.includes(SPOT + ' data-kept=')) await c.put('map/', dated(had, old.headers, Date.parse(old.headers.get('date')) || Date.now()));
      return;
    }
    r = await limited(async signal => { const x = await fetch('map/', { cache: mode, signal }); return new Response(await x.text(), { status: x.status, headers: x.headers }); });
  }
  const html = r.ok ? await r.text() : '', files = mapFiles(html);
  if (!files.length || n < LAST.map) return;
  for (const p of files) await have(c, p);
  await c.put('map/', dated(html, r.headers, Date.now()));
  LAST.map = n;
  for (const p of was) if (!files.includes(p)) await c.delete(p);
  for (const p of GLYPHS) await have(c, p);
}
// The hours page, only when it is ours and whole: a sign-in page some network answers with never takes the copy's place.
// The other pages are asked for after it, so on a weak signal they never slow it down.
// The day is written into the copy (data-kept), so an old one can say so by its season dates; a page from the network never has it.
async function putHome(r, n) {
  const t = await r.text(), mark = '<div id="card"';
  if (!t.includes(mark)) return false;
  const c = await caches.open(CACHE);
  if (n < LAST.home) return false;
  LAST.home = n;
  await c.put('./', new Response(t.replace(mark, mark + ' data-kept="' + Date.now() + '"'), { headers: r.headers }));
  return true;
}
const keepHome = async (r, n) => { if (await putHome(r, n)) await extras(); };
let keeping = Promise.resolve();
// The page's body is read before it joins the queue: a load that stalls must not keep a later one from being stored.
const keepMap = async (r, mode, n = ++visits) => {
  if (r) r = await r.text().then(t => new Response(t, { headers: r.headers })).catch(() => null);
  if (r || mode) await (keeping = keeping.then(() => keepNow(r, mode, n)).catch(() => {}));
};
let lettering = Promise.resolve();
const keepFonts = () => lettering = lettering.then(async () => { const c = await caches.open(CACHE); await Promise.all(FONTS.map(p => have(c, p).catch(() => {}))); }).catch(() => {});
const ASKED = new Map([['keep-map', 'force-cache'], ['keep-map-new', 'no-cache'], ['keep-fonts', 'fonts']]);
self.addEventListener('message', e => { const m = ASKED.get(e.data); if (m) e.waitUntil(m === 'fonts' ? keepFonts() : keepMap(null, m)); });

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  // Map data (owner names, removal-sensitive) is never kept in Cache Storage; the map page stores it itself with expiry.
  if (url.origin === location.origin && url.pathname.includes('/map/data/')) return;
  // Map layers (/map/layers/, LY4 Topo): range reads of the statewide DEM, and the index and county packs the map page
  // keeps itself; never stored here, so a what=off 404 is always seen and a saved pack isn't kept twice.
  if (url.origin === location.origin && url.pathname.includes('/map/layers/')) return;
  // The statewide wind file (/map/wx/, WX1): the map page keeps its own copy and deletes it when the forecast runs out or an
  // "off" file comes, so a copy here could bring old wind back.
  if (url.origin === location.origin && url.pathname.includes('/map/wx/')) return;
  if (url.origin === location.origin && url.pathname.startsWith('/api/')) return;
  if (url.origin === location.origin) {
    // The home page under './' (queries ignored), the map page under 'map/'; everything else under its own path.
    const root = new URL(self.registration.scope).pathname, p = url.pathname;
    if (p.startsWith(root + 'map/vendor/')) {
      e.respondWith(caches.match(p).then(hit => {
        if (hit) return hit;
        const res = fetch(req), kept = res.then(r => { if (!r.ok) return; const c = r.clone(); return caches.open(CACHE).then(x => x.put(p, c)); })
          .catch(() => {}).then(() => { if (FLY.get(p) === kept) FLY.delete(p); });
        FLY.set(p, kept);
        e.waitUntil(kept);
        return res;
      }));
      return;
    }
    const key = p === root || p === root + 'index.html' ? './' : p === root + 'map/' || p === root + 'map/index.html' ? 'map/' : p;
    // no-cache: revalidate with the server so a reload never serves a copy from before the last deploy.
    const n = ++visits, net = fetch(req, { cache: 'no-cache' }).then(r => {
      if (r.ok) { const c = r.clone(); e.waitUntil(key === 'map/' ? keepMap(c, null, n) : key === './' ? keepHome(c, n) : caches.open(CACHE).then(async x => x.put(key, key.endsWith('seasons/') ? new Response(await body(key, c), { headers: c.headers }) : c))); }
      return r;
    });
    e.waitUntil(net.catch(() => {}));
    // With a copy kept, the page is shown only once all of it is here: one that stops halfway, or isn't whole after 4 s, gives way to the
    // copy. So does a server error, and for the hours page any error (a phone the firewall refuses gets the site's 404 page); a 404
    // elsewhere is shown as it is. Without a copy the answer goes to the page as it comes. The first of these to call show() decides.
    e.respondWith(new Promise(resolve => {
      const kept = () => caches.match(key).catch(() => {}), show = r => { if (r) { clearTimeout(timer); resolve(r); } };
      const timer = setTimeout(() => kept().then(show), 4000);
      net.then(async r => {
        const k = r.status && await kept();
        if (!k) return show(r);
        if (key === './' ? !r.ok : r.status >= 500 || key === 'map/' && (r.status === 403 || r.status === 429)) return show(k);
        show(new Response(await r.blob(), { status: r.status, statusText: r.statusText, headers: r.headers }));
      }).catch(async () => show(await kept() || Response.error()));
    }));
  }
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    .then(cs => cs.length ? cs[0].focus() : self.clients.openWindow('./')));
});
