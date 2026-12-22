// LY2 spike harness (local only; nothing is published). Builds a synthetic 512 px Terrarium DEM (Driftless-like relief
// around Jackson County, z12, quantized to 0.25 m) as PNG tiles in one PMTiles v3 archive, serves it, the vendored
// MapLibre / pmtiles and a maplibre-contour dist folder with the site's exact CSP header (tools/site_deploy.py) and HTTP
// range support, then drives headless Chrome over the DevTools protocol at each CPU throttle rate:
//   bench.html      per-tile decode / isoline CPU on the main thread and in a dedicated worker, plus an eval control
//   e2e.html?mode=  MapLibre + hillshade + contours from add-protocol-worker inside MapLibre's workers, every DEM tile
//                   through one main-thread wi:// handler (saved = whole file / FileSource, range = FetchSource)
// Usage: node tools/contour_spike/run.mjs --contour <dir with add-protocol-worker.js + index.min.js> --out <empty dir>
//        [--chrome <chrome.exe>] [--rates 1,4]
// The maplibre-contour files are the npm package's dist/ (pin: docs/layers.md, LY2). Prints one JSON line per run.
// Chrome refuses Emulation.setCPUThrottlingRate on worker targets ("only supported for pages"), so the throttled
// numbers that count are bench.html's main-thread ones (same code as in a worker); worker and e2e times stay unthrottled.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import vm from 'node:vm';
import {spawn, execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url)), ROOT = path.resolve(HERE, '..', '..');
const arg = (k, d) => { const i = process.argv.indexOf('--' + k); return i > 0 ? process.argv[i + 1] : d; };
const CONTOUR = arg('contour'), OUT = arg('out');
const CHROME = arg('chrome', process.platform === 'win32' ? 'C:/Program Files/Google/Chrome/Application/chrome.exe' : 'google-chrome');
const RATES = arg('rates', '1,4').split(',').map(Number);
if (!CONTOUR || !OUT) { console.error('usage: --contour DIR --out DIR'); process.exit(2); }
// Never inside the repo: the archive and the Chrome profile must not end up tracked (check.py refuses tracked .pmtiles).
const outRel = path.relative(ROOT, path.resolve(OUT));
if (!outRel || (!outRel.startsWith('..') && !path.isAbsolute(outRel))) { console.error('--out must be outside the repo'); process.exit(2); }
fs.mkdirSync(OUT, {recursive: true});

// ---------- synthetic terrain ----------
const hash = (i, j) => { let h = (i * 374761393 + j * 668265263) | 0; h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296; };
const sm = t => t * t * (3 - 2 * t);
function noise(x, y) { const i = Math.floor(x), j = Math.floor(y), fx = sm(x - i), fy = sm(y - j);
  const a = hash(i, j), b = hash(i + 1, j), c = hash(i, j + 1), d = hash(i + 1, j + 1);
  return a + (b - a) * fx + (c - a) * fy + (a - b - c + d) * fx * fy; }
// Metres: broad ridges and coulees (~110 m relief), side valleys, small bumps. WI relief is ~176-595 m.
function elev(mx, my) {
  const ridge = 1 - Math.abs(2 * noise(mx / 6000, my / 6000) - 1);
  return 300 + 110 * ridge * ridge + 30 * noise(mx / 1500, my / 1500) + 8 * noise(mx / 300, my / 300) + 1.5 * noise(mx / 70, my / 70);
}
const Z = 12, SIZE = 512, WORLD = 40075016.686, N = 6;
const lon2x = (lon, z) => (lon + 180) / 360 * 2 ** z;
const lat2y = (lat, z) => (1 - Math.log(Math.tan(lat * Math.PI / 180) + 1 / Math.cos(lat * Math.PI / 180)) / Math.PI) / 2 * 2 ** z;
const x2lon = (x, z) => x / 2 ** z * 360 - 180;
const y2lat = (y, z) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / 2 ** z))) * 180 / Math.PI;
const CLON = -90.85, CLAT = 44.32;                       // Jackson County (Driftless edge)
const x0 = Math.floor(lon2x(CLON, Z)) - N / 2, y0 = Math.floor(lat2y(CLAT, Z)) - N / 2;
const k = Math.cos(CLAT * Math.PI / 180);                // ground metres per mercator metre

function png(w, h, rgb) {
  const crc = (() => { const t = new Int32Array(256); for (let n = 0; n < 256; n++) { let c = n; for (let i = 0; i < 8; i++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; t[n] = c; }
    return b => { let c = -1; for (const v of b) c = t[(c ^ v) & 255] ^ (c >>> 8); return (c ^ -1) >>> 0; }; })();
  const chunk = (type, data) => { const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const td = Buffer.concat([Buffer.from(type), data]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([len, td, c]); };
  const raw = Buffer.alloc((w * 3 + 1) * h);
  for (let y = 0; y < h; y++) { raw[y * (w * 3 + 1)] = 0; rgb.copy(raw, y * (w * 3 + 1) + 1, y * w * 3, (y + 1) * w * 3); }
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk('IHDR', ihdr),
    chunk('IDAT', zlib.deflateSync(raw, {level: 9})), chunk('IEND', Buffer.alloc(0))]);
}
function tile(tx, ty) {
  const rgb = Buffer.alloc(SIZE * SIZE * 3), res = WORLD / (2 ** Z * SIZE);
  for (let py = 0; py < SIZE; py++) for (let px = 0; px < SIZE; px++) {
    const mx = ((tx * SIZE + px + 0.5) * res) * k, my = ((ty * SIZE + py + 0.5) * res) * k;
    const v = Math.round(elev(mx, my) * 4) / 4 + 32768, o = (py * SIZE + px) * 3;
    rgb[o] = Math.floor(v / 256); rgb[o + 1] = Math.floor(v) % 256; rgb[o + 2] = Math.floor((v - Math.floor(v)) * 256);
  }
  return png(SIZE, SIZE, rgb);
}

// ---------- PMTiles v3 writer (tile ids from the vendored pmtiles.js, so they match the reader) ----------
const ctx = {}; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(ROOT, 'src/map/vendor/pmtiles.js'), 'utf8') + ';this.pmtiles=pmtiles;', ctx);
const varint = n => { const o = []; do { let b = n % 128; n = Math.floor(n / 128); o.push(b | (n ? 128 : 0)); } while (n); return o; };
function pmtilesArchive(tiles) {   // tiles: [{z,x,y,data}]
  const ents = tiles.map(t => ({id: ctx.pmtiles.zxyToTileId(t.z, t.x, t.y), data: t.data})).sort((a, b) => a.id - b.id);
  let off = 0; for (const e of ents) { e.off = off; off += e.data.length; }
  const dir = [...varint(ents.length)]; let last = 0;
  for (const e of ents) { dir.push(...varint(e.id - last)); last = e.id; }
  for (const _ of ents) dir.push(...varint(1));
  for (const e of ents) dir.push(...varint(e.data.length));
  ents.forEach((e, i) => dir.push(...varint(i > 0 ? 0 : e.off + 1)));
  const root = Buffer.from(dir), md = Buffer.from('{}'), ro = 127, mo = ro + root.length, to = mo + md.length;
  const h = Buffer.alloc(127); h.write('PMTiles', 0); h[7] = 3;
  [ro, root.length, mo, md.length, to, 0, to, off, ents.length, ents.length, ents.length]
    .forEach((v, i) => h.writeBigUInt64LE(BigInt(v), 8 + i * 8));
  h[96] = 1; h[97] = 1; h[98] = 1; h[99] = 2; h[100] = Z; h[101] = Z;     // clustered, no compression, PNG, z12 only
  const b = [x2lon(x0, Z), y2lat(y0 + N, Z), x2lon(x0 + N, Z), y2lat(y0, Z)].map(v => Math.round(v * 1e7));
  b.forEach((v, i) => h.writeInt32LE(v, 102 + i * 4)); h[118] = Z;
  h.writeInt32LE(Math.round(CLON * 1e7), 119); h.writeInt32LE(Math.round(CLAT * 1e7), 123);
  return Buffer.concat([h, root, md, ...ents.map(e => e.data)]);
}

const t0 = Date.now(), list = [];
for (let y = y0; y < y0 + N; y++) for (let x = x0; x < x0 + N; x++) list.push({z: Z, x, y, data: tile(x, y)});
const archive = pmtilesArchive(list);
fs.writeFileSync(path.join(OUT, 'dem.pmtiles'), archive);
const cx = x0 + N / 2, cy = y0 + N / 2;
fs.writeFileSync(path.join(OUT, 'meta.json'), JSON.stringify({x0, y0, n: N, center: [x2lon(cx, Z), y2lat(cy, Z)]}));
const sizes = list.map(t => t.data.length).sort((a, b) => a - b);
console.log(JSON.stringify({tiles: list.length, archiveBytes: archive.length, pngMedianBytes: sizes[sizes.length >> 1],
  buildMs: Date.now() - t0}));

// ---------- server: the site's CSP on every response, range reads ----------
const PY = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const CSP = execFileSync(PY, ['-c', 'import sys;sys.path.insert(0,sys.argv[1]);import site_deploy;print(site_deploy.CSP)',
  path.join(ROOT, 'tools')], {encoding: 'utf8'}).trim();
const TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
  '.pmtiles': 'application/octet-stream', '.pbf': 'application/x-protobuf'};
function resolve(u) {
  let p; try { p = decodeURIComponent(new URL(u, 'http://x').pathname); } catch (e) { return null; }
  const map = [['/vendor/', path.join(ROOT, 'src/map/vendor')], ['/contour/', CONTOUR], ['/tiles/', OUT], ['/', HERE]];
  for (const [pre, dir] of map) if (p.startsWith(pre)) {
    const f = path.resolve(dir, p.slice(pre.length)), rel = path.relative(path.resolve(dir), f);
    return rel && !rel.startsWith('..') && !path.isAbsolute(rel) ? f : null; }
  return null;
}
const server = http.createServer((req, res) => {
  const f = resolve(req.url);
  if (!f || !fs.existsSync(f) || !fs.statSync(f).isFile()) { res.writeHead(404, {'Content-Security-Policy': CSP}); return res.end(); }
  const body = fs.readFileSync(f), hd = {'Content-Security-Policy': CSP, 'Content-Type': TYPES[path.extname(f)] || 'application/octet-stream',
    'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store'};
  const m = /^bytes=(\d+)-(\d*)$/.exec(req.headers.range || '');
  if (m && +m[1] >= body.length) { res.writeHead(416, {...hd, 'Content-Range': `bytes */${body.length}`}); return res.end(); }
  if (m) { const a = +m[1], b = Math.min(m[2] ? +m[2] : body.length - 1, body.length - 1);
    res.writeHead(206, {...hd, 'Content-Range': `bytes ${a}-${b}/${body.length}`, 'Content-Length': b - a + 1}); return res.end(body.subarray(a, b + 1)); }
  res.writeHead(200, {...hd, 'Content-Length': body.length}); res.end(body);
});
await new Promise(ok => server.listen(0, '127.0.0.1', ok));
const BASE = `http://127.0.0.1:${server.address().port}`;

// ---------- headless Chrome over CDP ----------
// One saved profile, kept between runs: on Windows a new profile makes Chrome try a blank password, which counts toward a lockout.
const prof = path.join(OUT, 'profile'); fs.rmSync(path.join(prof, 'DevToolsActivePort'), {force: true});
const chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${prof}`, '--no-first-run',
  '--no-default-browser-check', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--disable-gpu-sandbox', 'about:blank'],
  {stdio: 'ignore'});
process.on('exit', () => { try { chrome.kill(); } catch (e) {} });   // also on a throw before the try/finally below
const wait = ms => new Promise(ok => setTimeout(ok, ms));
let port; for (let i = 0; i < 100 && !port; i++) { try { port = fs.readFileSync(path.join(prof, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch (e) { await wait(200); } }
if (!port) { console.error('Chrome did not start (no DevToolsActivePort): check --chrome'); server.close(); process.exit(1); }
const ver = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
const ws = new WebSocket(ver.webSocketDebuggerUrl);
await new Promise(ok => ws.addEventListener('open', ok));
let id = 0; const pending = new Map(), handlers = [];
ws.addEventListener('message', ev => { const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { const [ok, no] = pending.get(m.id); pending.delete(m.id); m.error ? no(m.error) : ok(m.result); }
  else handlers.forEach(h => h(m)); });
const send = (method, params = {}, sessionId) => new Promise((ok, no) => { const i = ++id; pending.set(i, [ok, no]);
  ws.send(JSON.stringify({id: i, method, params, sessionId})); });

async function run(page, rate) {
  const {targetId} = await send('Target.createTarget', {url: 'about:blank'});
  const {sessionId} = await send('Target.attachToTarget', {targetId, flatten: true});
  const notes = {console: [], workerThrottle: []};
  const h = async m => {
    if (m.method === 'Target.attachedToTarget' && m.sessionId === sessionId) {
      const ws2 = m.params.sessionId;
      // Throttle the worker too if Chrome allows it on a worker target; record what happened either way.
      try { await send('Emulation.setCPUThrottlingRate', {rate}, ws2); notes.workerThrottle.push('ok'); }
      catch (e) { notes.workerThrottle.push('refused: ' + (e.message || JSON.stringify(e))); }
      try { await send('Runtime.enable', {}, ws2); } catch (e) {}
      try { await send('Runtime.runIfWaitingForDebugger', {}, ws2); } catch (e) {}
    }
    if ((m.method === 'Runtime.exceptionThrown') && notes.console.length < 20) notes.console.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
    if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error' && notes.console.length < 20) notes.console.push(m.params.entry.text);
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error' && notes.console.length < 20) notes.console.push(m.params.args.map(a => a.value || a.description).join(' '));
  };
  handlers.push(h);
  await send('Runtime.enable', {}, sessionId); await send('Log.enable', {}, sessionId);
  await send('Emulation.setCPUThrottlingRate', {rate}, sessionId);
  await send('Target.setAutoAttach', {autoAttach: true, waitForDebuggerOnStart: true, flatten: true}, sessionId);
  await send('Page.enable', {}, sessionId);
  await send('Page.navigate', {url: BASE + page}, sessionId);
  let res = null;
  for (let i = 0; i < 600 && !res; i++) { await wait(500);
    const r = await send('Runtime.evaluate', {expression: 'window.RESULT ? JSON.stringify(window.RESULT) : ""', returnByValue: true}, sessionId);
    if (r.result && r.result.value) res = JSON.parse(r.result.value); }
  handlers.splice(handlers.indexOf(h), 1);
  await send('Target.closeTarget', {targetId});
  return {page, rate, ...(res || {timeout: true}), notes};
}
const q = (a, p) => { if (!a || !a.length) return null; const s = [...a].sort((x, y) => x - y); return Math.round(s[Math.min(s.length - 1, Math.floor(p * s.length))] * 10) / 10; };
const sum = b => b && Object.fromEntries(Object.entries(b).map(([k, v]) => [k, {n: v.length, p50: q(v, 0.5), p90: q(v, 0.9), max: q(v, 0.999)}]));
try {
  console.log(JSON.stringify({chrome: ver.Browser, csp: CSP}));
  for (const rate of RATES) {
    const b = await run('/bench.html', rate);
    console.log(JSON.stringify({page: b.page, rate, error: b.error, csp: b.csp, evalControl: b.evalControl, main: sum(b.main),
      worker: b.worker && (b.worker.ok ? sum(b.worker.result) : b.worker), notes: b.notes}));
    for (const mode of ['saved', 'range']) console.log(JSON.stringify(await run('/e2e.html?mode=' + mode, rate)));
  }
} finally {   // a normal close, so the profile is saved; the kill is only for a Chrome that doesn't answer
  const gone = new Promise(ok => chrome.once('exit', ok));
  send('Browser.close').catch(() => {}); await Promise.race([gone, wait(8000)]);
  ws.close(); chrome.kill(); server.close();
}
