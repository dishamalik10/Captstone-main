"""Run a command; kill it if memory runs out. Records peak RSS of the process tree and swap."""
import subprocess, sys, time, re, json

def swap_mb():
    out = subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout
    return float(re.search(r"used = ([\d.]+)M", out).group(1))

def pressure():
    return int(subprocess.run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True, text=True).stdout)

def used_gb():
    """RAM in use system-wide (active + wired + compressed), like Activity Monitor's "Memory Used"."""
    out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
    page = int(re.search(r"page size of (\d+)", out).group(1))
    get = lambda key: int(re.search(key + r":\s+(\d+)", out).group(1))
    pages = get("Pages active") + get("Pages wired down") + get("Pages occupied by compressor")
    return pages * page / 1024**3

def hot():
    """True once macOS reports a thermal or performance warning (it slows the CPU when hot)."""
    out = subprocess.run(["pmset", "-g", "therm"], capture_output=True, text=True).stdout
    return "No thermal warning level has been recorded" not in out or "No performance warning level has been recorded" not in out

def tree_rss_mb(pid):
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
    rows = [tuple(map(int, l.split())) for l in out.strip().splitlines()]
    kids, pids = {}, {pid}
    for p, pp, _ in rows: kids.setdefault(pp, []).append(p)
    stack = [pid]
    while stack:
        for k in kids.get(stack.pop(), []): pids.add(k); stack.append(k)
    return sum(r for p, _, r in rows if p in pids) / 1024

base = swap_mb()
proc = subprocess.Popen(sys.argv[1:])
peak_rss = peak_swap = peak_used = 0.0
worst = 1
reason = None
while proc.poll() is None:
    rss, swap, level, used = tree_rss_mb(proc.pid), swap_mb(), pressure(), used_gb()
    peak_rss, peak_swap, worst, peak_used = max(peak_rss, rss), max(peak_swap, swap), max(worst, level), max(peak_used, used)
    if used > 14.0 or level >= 2 or swap - base > 2048 or hot():
        reason = f"guard: used {used:.1f} GB, pressure level {level}, swap +{swap - base:.0f} MB, hot={hot()}"
        proc.kill(); break
    time.sleep(1)
proc.wait()
print(json.dumps({"exit": proc.returncode, "killed": reason, "peak_rss_mb": round(peak_rss),
                  "swap_start_mb": round(base), "swap_peak_mb": round(peak_swap), "worst_pressure": worst, "peak_used_gb": round(peak_used, 1)}))
