import cProfile, pstats, io, os, re, sys, subprocess, json, glob, collections, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); f = os.path.join(ROOT, "tools", "check.py")
s = open(f, encoding="utf-8").read()
s = s.replace("\ntimed(check_pl4g)\n", """
import cProfile as _cp, pstats as _ps
_p = _cp.Profile(); _p.enable(); check_pl4g(); _p.disable()
_ps.Stats(_p).sort_stats('tottime').print_stats(14); _ps.Stats(_p).sort_stats('cumtime').print_stats(30)
""")
s = s.replace("\ndef timed(fn):\n    name = fn.__name__\n", "\ndef timed(fn):\n    name = fn.__name__\n    if name not in ('check_ft2', 'check_na5', 'check_ou1', 'check_pl4a', 'check_off1'): return\n    globals()['LABN'] = name\n")
s = s.replace("    res = par_map(one, scripts)\n    mute", "    open(f'/tmp/lab-{globals().get(\"LABN\")}.js', 'w').write(max(scripts[:1], key=len))\n    res = par_map(one, scripts)\n    mute")
s = s.replace("    for _mi, ((_js, _want), rr) in", "    open('/tmp/lab-pl1.js', 'w').write(_js5)\n    for _mi, ((_js, _want), rr) in")
g = os.path.join(ROOT, "tools", "check_lab.py"); open(g, "w", encoding="utf-8").write(s)
subprocess.run([sys.executable, g], env={**os.environ, "CHECK_WORKERS": "1"})
for js in sorted(glob.glob("/tmp/lab-*.js")):
    d = "/tmp/prof-" + os.path.basename(js); t = time.time()
    r = subprocess.run(["node", "--cpu-prof", "--cpu-prof-dir", d, js], capture_output=True, text=True)
    print("NODE", js, "%.2f s" % (time.time() - t), len(open(js).read()), r.stdout[:80])
    for p in glob.glob(d + "/*"):
        P = json.load(open(p)); dt = collections.Counter()
        for i, x in zip(P["samples"], P["timeDeltas"]): dt[i] += x
        n = {x["id"]: x for x in P["nodes"]}; c = collections.Counter()
        for i, v in dt.items(): q = n[i]["callFrame"]; c[(q["functionName"], q["lineNumber"] + 1, os.path.basename(q["url"]))] += v
        for k, v in c.most_common(9): print("   %.0f ms" % (v / 1e3), *k)
