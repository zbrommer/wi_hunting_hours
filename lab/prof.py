"""Throwaway (DX40 lab): runs tools/check.py statement by statement; prints slow top-level statements and what each timed
check leaves changed in module state."""
import resource, json, ast, os, sys, time, types, threading, hashlib
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); src = os.path.join(ROOT, "tools", "check.py")
code = open(src, encoding="utf-8").read(); t = ast.parse(code); lines = code.splitlines()
sys.path.insert(0, os.path.join(ROOT, "tools")); sys.argv = [src]
m = types.ModuleType("__main__"); m.__file__ = src; sys.modules["__main__"] = m; g = m.__dict__
real_out = sys.stdout
def h(v):
    if isinstance(v, (str, bytes, int, float, bool, type(None))): return hash(v)
    if isinstance(v, (list, dict, set, tuple)):
        try: return hashlib.md5(repr(v).encode("utf-8", "replace")).hexdigest()
        except Exception: return id(v)
    return id(v)
def files():
    o = {}
    for d, ds, fs in os.walk(ROOT):
        ds[:] = [x for x in ds if x not in (".git", "__pycache__", "node_modules")]
        for f in fs:
            p = os.path.join(d, f)
            try: s = os.stat(p); o[p] = (s.st_mtime_ns, s.st_size)
            except OSError: pass
    return o
def snap():
    o = {}
    for mn, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None) or ""
        if mn == "__main__" or (f.startswith(ROOT) and "site-packages" not in f):
            for k, v in list(vars(mod).items()):
                if k in ("TIMES", "TIMED_NAMES", "fails", "__builtins__"): continue
                o[mn + "." + k] = h(v)
                if isinstance(v, type) and v.__module__ == mn:
                    for a, b in list(vars(v).items()): o[f"{mn}.{k}.{a}"] = h(b)
    for k, v in os.environ.items(): o["env " + k] = v
    o["cwd"] = os.getcwd(); o["path"] = repr(sys.path); o["stdout"] = id(sys.stdout)
    for x in ("subprocess.run", "subprocess.Popen", "time.sleep", "time.time", "shutil.which", "urllib.request.urlopen"):
        a, b = x.rsplit(".", 1)
        if a in sys.modules: o["std " + x] = id(getattr(sys.modules[a], b))
    for k, v in files().items(): o["file " + k[len(ROOT):]] = v
    return o
def timed(fn):
    g["TIMED_NAMES"].add(fn.__name__); a = snap(); mods = set(sys.modules); t0 = time.perf_counter()
    try: fn()
    finally:
        d = time.perf_counter() - t0; g["TIMES"].append((fn.__name__, d)); b = snap(); th = threading.active_count()
        ch = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k)); new = sorted(set(sys.modules) - mods)
        newm = {x for x in new}
        ch = [k for k in ch if k.split(".")[0] not in newm]
        print(f"STATE {fn.__name__} {d:.1f}s threads={th} changed={ch[:40]} newmods={[x for x in new if '.' not in x][:20]}", file=real_out, flush=True)
LAB = "/tmp/lab_nodes.jsonl"; open(LAB, "w").close()
os.environ.update(LAB_OUT=LAB, LAB_NAME="(untimed)", NODE_OPTIONS="--require " + os.path.join(ROOT, "lab", "hook.js"))
def ru():
    a, b = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime, b.ru_utime + b.ru_stime
def timed(fn):
    g["TIMED_NAMES"].add(fn.__name__); os.environ["LAB_NAME"] = fn.__name__; r0 = ru(); t0 = time.perf_counter()
    try: fn()
    finally:
        d = time.perf_counter() - t0; r1 = ru(); g["TIMES"].append((fn.__name__, d)); os.environ["LAB_NAME"] = "(untimed)"
        ns = [json.loads(x) for x in open(LAB) if json.loads(x)[0] == fn.__name__]
        print(f"CPU {fn.__name__} wall {d:.1f} self {r1[0]-r0[0]:.1f} children {r1[1]-r0[1]:.1f} node n={len(ns)} busy {sum(x[1] for x in ns)/1e3:.1f} leftover {sum(x[2] for x in ns)/1e3:.1f} maxleft {max([x[2] for x in ns] or [0])/1e3:.1f} cpu {sum(x[3] for x in ns)/1e3:.1f}", file=real_out, flush=True)
rows = []
try:
    for n in t.body:
        a = time.perf_counter()
        try: exec(compile(ast.Module([n], []), src, "exec"), g)
        finally:
            d = time.perf_counter() - a
            if d > 0.1 and not lines[n.lineno - 1].startswith("timed("): rows.append((d, n.lineno, n.end_lineno, lines[n.lineno - 1][:100]))
        if getattr(n, "name", "") == "timed": g["timed"] = timed
finally:
    for r in rows: print("TOP %.2f %d-%d %s" % r, file=real_out)
