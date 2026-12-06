// LY2 spike: per-tile CPU cost of maplibre-contour (decode + isolines) on 512 px Terrarium DEM tiles.
// Runs the same way on the page's main thread and inside a dedicated worker (bench-worker.js); needs
// /contour/index.min.js (maplibre-contour, global mlcontour) loaded first. Input: z12 tile bytes keyed "z/x/y".
/* global mlcontour */
// Thresholds in feet (multiplier 3.28084), the design's per-zoom [minor, major].
const LEVELS = {12: [40, 200], 13: [20, 100], 14: [10, 50]};
const opts = z => ({levels: LEVELS[z], multiplier: 3.28084, contourLayer: 'contours', elevationKey: 'ele',
  levelKey: 'level', extent: 4096, buffer: 1});

async function runBench(tiles, block) {
  const getTile = async url => {
    const b = tiles[url];
    if (!b) throw Object.assign(new Error('404 ' + url), {status: 404});
    return {data: new Blob([b], {type: 'image/png'})};
  };
  const mgr = () => new mlcontour.LocalDemManager({demUrlPattern: '{z}/{x}/{y}', cacheSize: 64, encoding: 'terrarium',
    maxzoom: 12, timeoutMs: 60000, getTile});
  const ac = () => new AbortController();
  const t = () => performance.now();
  const out = {decode: [], c12: [], c13: [], c14: [], cold: [], bytes12: []};
  const {x0, y0, n} = block;
  // Warm-up (JIT) on a throwaway manager: not counted.
  await mgr().fetchContourTile(12, x0 + 2, y0 + 2, opts(12), ac());
  // 1. Decode every DEM tile once (cold manager): PNG -> Float32 elevations.
  const m = mgr();
  for (let y = y0; y < y0 + n; y++) for (let x = x0; x < x0 + n; x++) {
    const s = t(); await m.fetchAndParseTile(12, x, y, ac()); out.decode.push(t() - s);
  }
  // 2. Contours with the DEM tiles already decoded: z12 (one contour tile per DEM tile), z13 (4 per DEM tile), z14 (16).
  for (let y = y0 + 1; y < y0 + n - 1; y++) for (let x = x0 + 1; x < x0 + n - 1; x++) {
    const s = t(); const r = await m.fetchContourTile(12, x, y, opts(12), ac()); out.c12.push(t() - s);
    out.bytes12.push(r.arrayBuffer.byteLength);
  }
  const cx = x0 + (n >> 1), cy = y0 + (n >> 1);
  for (const [px, py] of [[cx - 1, cy - 1], [cx, cy - 1], [cx - 1, cy], [cx, cy]])
    for (let dy = 0; dy < 2; dy++) for (let dx = 0; dx < 2; dx++) {
      const s = t(); await m.fetchContourTile(13, px * 2 + dx, py * 2 + dy, opts(13), ac()); out.c13.push(t() - s);
    }
  for (let dy = 0; dy < 4; dy++) for (let dx = 0; dx < 4; dx++) {
    const s = t(); await m.fetchContourTile(14, cx * 4 + dx, cy * 4 + dy, opts(14), ac()); out.c14.push(t() - s);
  }
  // 3. First contour tile from nothing: fetch + decode 9 DEM tiles (tile + 8 neighbours) + isolines.
  for (const [x, y] of [[x0 + 1, y0 + 1], [x0 + 2, y0 + 3], [x0 + 3, y0 + 2], [x0 + 4, y0 + 4]]) {
    const s = t(); await mgr().fetchContourTile(12, x, y, opts(12), ac()); out.cold.push(t() - s);
  }
  return out;
}
if (typeof self !== 'undefined') self.runBench = runBench;
