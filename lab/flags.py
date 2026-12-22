import glob, os, resource, subprocess, sys, time
f = "tools/check.py"; s = open(f, encoding="utf-8").read()
s = s.replace("\ndef timed(fn):\n    name = fn.__name__\n", "\ndef timed(fn):\n    name = fn.__name__\n    if name not in ('check_ft2', 'check_na5', 'check_ou1', 'check_pl4a', 'check_off1', 'check_ft1b', 'check_pl1_labels'): return\n    globals()['LABN'] = name\n")
s = s.replace("    res = par_map(one, scripts)\n    mute", "    open(f'/tmp/lab-{globals().get(\"LABN\")}.js', 'w').write(max(scripts, key=len))\n    res = par_map(one, scripts)\n    mute")
s = s.replace("    def run(js):", "    open('/tmp/lab-pl1.js', 'w').write(_pl1[0][0])\n    def run(js):")
open("tools/check_lab.py", "w", encoding="utf-8").write(s)
subprocess.run([sys.executable, "tools/check_lab.py"], env={**os.environ, "CHECK_WORKERS": "1"}, capture_output=True)
open("/tmp/empty.js", "w").write("0")
print(open("/proc/cpuinfo").read().split("model name")[1].split("\n")[0])
SETS = {"plain": [], "semi32": ["--max-semi-space-size=32"], "single": ["--single-threaded"], "single+semi": ["--single-threaded", "--max-semi-space-size=32"],
        "nosnap-lazy": ["--no-opt"], "sparkplug": ["--always-sparkplug"], "semi+maglev0": ["--max-semi-space-size=32", "--no-maglev"]}
for js in sorted(glob.glob("/tmp/lab-*.js")) + ["/tmp/empty.js"]:
    row = []
    for k, fl in SETS.items():
        a = resource.getrusage(resource.RUSAGE_CHILDREN); t = time.time()
        ps = [subprocess.Popen(["node", *fl, js], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(8)]
        for p in ps: p.wait()
        b = resource.getrusage(resource.RUSAGE_CHILDREN)
        row.append(f"{k} cpu {(b.ru_utime + b.ru_stime - a.ru_utime - a.ru_stime) / 8:.2f} wall8 {time.time() - t:.2f}")
    print("FLAGS", os.path.basename(js), " | ".join(row), flush=True)
