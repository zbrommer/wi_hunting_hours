"""Throwaway (DX40 lab): whole check.py runs with different worker counts."""
import os, re, resource, subprocess, sys, threading, time
subprocess.run(["git", "checkout", "-q", "HEAD^1", "--", ".github/workflows/pr-check.yml"], check=True)
if os.path.exists("lab/flags.py"): subprocess.run([sys.executable, "lab/flags.py"])
for w in open("lab/plan.txt").read().split():
    low = [1 << 40]; stop = threading.Event()
    def mem():
        while not stop.wait(.5):
            low[0] = min(low[0], int(re.search(r"MemAvailable:\s+(\d+)", open("/proc/meminfo").read()).group(1)))
    start = int(re.search(r"MemAvailable:\s+(\d+)", open("/proc/meminfo").read()).group(1))
    t = threading.Thread(target=mem); t.start(); t0 = time.time()
    r = subprocess.run([sys.executable, "tools/check.py"], env={**os.environ, "CHECK_WORKERS": w}, capture_output=True, text=True)
    stop.set(); t.join()
    out = r.stdout + r.stderr
    left = [x for x in os.listdir("/tmp") if x.startswith(("wi-check-", "tmp"))]
    print(f"RUN workers={w} exit={r.returncode} secs={time.time() - t0:.0f} peak_mem_mb={(start - low[0]) // 1024} left={left[:5]}")
    print("   ", (re.findall(r"check times.*", out) or ["no times"])[0][:420], (re.findall(r"other checks.*", out) or [""])[0])
    print("   ", "\n    ".join(out[out.find("problem(s)") - 4:].splitlines()[:12]) if "problem(s)" in out else out.strip().splitlines()[-1], flush=True)
