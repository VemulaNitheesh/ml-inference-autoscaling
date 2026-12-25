#!/usr/bin/env python3
"""CPU used by the load generator itself, and CPU per request with each generator (reviewer point 5).

Question: why does the pod CPU per request differ between the closed-loop runs (13.5-19.1 ms) and the open-loop 2C runs
(10.1-10.9 ms, same as the calibration)? Does the generator, which shares the 8 threads with the cluster, explain it?

Design: a fixed number of static replicas (no autoscaler), the same steady offered rate (amplitude x C = users) first with Locust (closed
loop, 1 user = 1 req/s) and then with load/openloop.py, alternating, REPS times each. During the steady part we sample
  * pod CPU (metrics-server, sum over pods), also with no load for IDLE_S seconds before each run
  * CPU time used by the generator process and its children (psutil)
  * busy share of the whole host (psutil.cpu_times)
and report CPU ms per request (total and net of the idle pods), generator cores, and the host busy share.

    python scripts/loadgen_cpu_v4.py --amp 2 --replicas 4 --reps 3          # about 40 min
"""
import argparse
import json
import random
import statistics
import sys
import threading
import time
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import v4_common as C  # noqa: E402

H = C.H


def tree_cpu_seconds(pid):
    try:
        procs = [psutil.Process(pid)] + psutil.Process(pid).children(recursive=True)
    except psutil.NoSuchProcess:
        return None
    tot = 0.0
    for p in procs:
        try:
            t = p.cpu_times()
            tot += t.user + t.system
        except psutil.Error:
            pass
    return tot


class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.halt, self.rows, self.pid = threading.Event(), [], None

    def run(self):
        while not self.halt.is_set():
            t = time.time()
            try:
                top = H.top_pods()
                pod = sum(c for c, _ in top.values()) if top else None
                ct = psutil.cpu_times()
                busy = sum(getattr(ct, f, 0.0) for f in ("user", "nice", "system", "irq", "softirq", "steal"))
                total = busy + ct.idle + getattr(ct, "iowait", 0.0)
                gen = tree_cpu_seconds(self.pid) if self.pid else None
                self.rows.append({"t": t, "pod_m": pod, "host_busy_s": busy, "host_total_s": total, "gen_s": gen})
            except Exception:
                pass
            self.halt.wait(max(0.0, 3.0 - (time.time() - t)))


def window(rows, lo, hi):
    return [r for r in rows if lo <= r["t"] <= hi]


def measure(kind, k, rate, seconds, skip_s, idle_s, tag, url):
    C.settle(k)
    s = Sampler()
    s.start()
    time.sleep(idle_s)                              # idle pods, no load
    idle_rows = [r for r in s.rows if r["pod_m"] is not None]
    idle_m = statistics.fmean(r["pod_m"] for r in idle_rows) if idle_rows else None
    out_dir = C.OUT / "loadgen_cpu" / f"{tag}_{kind}"
    t_load = {}

    def started(proc):
        s.pid = proc.pid
        t_load["t0"] = time.time()

    try:
        C.run_generator(kind, out_dir, [(seconds, rate)], url, on_started=started)
    finally:
        s.halt.set()
        s.join(timeout=10)
    t0 = t_load["t0"]
    lo, hi = t0 + skip_s, t0 + seconds
    w = window(s.rows, lo, hi)
    ts, lat, ok = H.read_requests(out_dir)
    n = sum(1 for t in ts if lo <= t <= hi)
    rps = n / (hi - lo)
    pods = [r["pod_m"] for r in w if r["pod_m"] is not None]
    gen = [r for r in w if r["gen_s"] is not None]
    gen_cores = (gen[-1]["gen_s"] - gen[0]["gen_s"]) / (gen[-1]["t"] - gen[0]["t"]) if len(gen) > 2 else None
    busy = (w[-1]["host_busy_s"] - w[0]["host_busy_s"]) / max(w[-1]["host_total_s"] - w[0]["host_total_s"], 1e-9) if len(w) > 2 else None
    pod_m = statistics.fmean(pods) if pods else None
    lats = sorted(l for t, l in zip(ts, lat) if lo <= t <= hi)
    r = {"kind": kind, "replicas": k, "offered_rps": rate, "served_rps": round(rps, 2), "idle_pod_m": idle_m, "pod_m": pod_m,
         "cpu_ms_per_request": round(pod_m / rps, 2) if pod_m and rps else None,
         "cpu_ms_per_request_net_of_idle": round((pod_m - idle_m) / rps, 2) if pod_m and rps and idle_m is not None else None,
         "generator_cores": round(gen_cores, 3) if gen_cores is not None else None,
         "host_busy_share": round(busy, 3) if busy is not None else None,
         "p95_ms": round(lats[int(0.95 * (len(lats) - 1))]) if lats else None,
         "failed_share": round(1 - sum(o for t, o in zip(ts, ok) if lo <= t <= hi) / max(n, 1), 4)}
    print(f"  {kind:6s} {rate} req/s on {k} pods: {r['cpu_ms_per_request']} ms/request "
          f"(net of idle {r['cpu_ms_per_request_net_of_idle']}), generator {r['generator_cores']} cores, host busy {r['host_busy_share']}, "
          f"p95 {r['p95_ms']} ms", flush=True)
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--amp", type=float, default=2.0)
    ap.add_argument("--replicas", type=int, default=4)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--seconds", type=int, default=240)
    ap.add_argument("--skip", type=int, default=60)
    ap.add_argument("--idle", type=int, default=45)
    ap.add_argument("--url", default=None)
    a = ap.parse_args()
    rate = round(a.amp * H.C_RPS)
    order = ["closed", "open"] * a.reps
    random.Random("loadgen-cpu-v4").shuffle(order)
    print(f"=== generator CPU: {rate} req/s on {a.replicas} static pods, order {order}", flush=True)
    runs = []
    for i, kind in enumerate(order, 1):
        runs.append(measure(kind, a.replicas, rate, a.seconds, a.skip, a.idle, f"rep{i}", a.url))
        (C.OUT / "loadgen_cpu.json").write_text(json.dumps({"runs": runs}, indent=2))
    C.settle(1)

    def med(kind, key):
        v = [r[key] for r in runs if r["kind"] == kind and r[key] is not None]
        return statistics.median(v) if v else None

    summary = {k: {key: med(k, key) for key in ("cpu_ms_per_request", "cpu_ms_per_request_net_of_idle", "generator_cores", "host_busy_share", "served_rps", "p95_ms")}
               for k in ("closed", "open")}
    c, o = summary["closed"], summary["open"]
    if c["cpu_ms_per_request"] and o["cpu_ms_per_request"]:
        diff_cores = (c["cpu_ms_per_request"] - o["cpu_ms_per_request"]) * c["served_rps"] / 1000
        summary["extra_pod_cpu_cores_closed_vs_open"] = round(diff_cores, 3)
        if c["generator_cores"] is not None and o["generator_cores"] is not None:
            summary["extra_generator_cores_closed_vs_open"] = round(c["generator_cores"] - o["generator_cores"], 3)
    (C.OUT / "loadgen_cpu.json").write_text(json.dumps({"runs": runs, "summary": summary, "rate": rate, "replicas": a.replicas}, indent=2))
    print("\nSUMMARY (medians):")
    for k in ("closed", "open"):
        print(f"  {k:6s}: {summary[k]}")
    for k in ("extra_pod_cpu_cores_closed_vs_open", "extra_generator_cores_closed_vs_open"):
        if k in summary:
            print(f"  {k}: {summary[k]}")
    print("Saved results/v4/loadgen_cpu.json")


if __name__ == "__main__":
    main()
