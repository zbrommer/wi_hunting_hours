// LY2 spike: bench.js inside a dedicated worker (same origin, so worker-src 'self'), like contours would run off the
// main thread. The page posts {tiles, block}; the worker answers {ok, result} or {ok: false, error}.
importScripts('/contour/index.min.js', '/bench.js');
self.onmessage = async e => {
  try { self.postMessage({ok: true, result: await self.runBench(e.data.tiles, e.data.block)}); }
  catch (err) { self.postMessage({ok: false, error: String(err && err.stack || err)}); }
};
