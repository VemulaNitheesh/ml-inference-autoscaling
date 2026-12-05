#!/usr/bin/env python3
"""Calibrate one pod: its SLO capacity C and the operating point of both scaling signals at C.

Removes every autoscaler, pins the Deployment to 1 replica and steps the load up by CAL_STEP_USERS
users every CAL_STEP_S seconds (each user sends ~1 request/s). In every step it records
throughput, latency, failures, pod CPU (% of the CPU request) and the in-flight gauge.

    C                      = throughput of the last step before p95 > SLO (or any failure)
    cpu_pct_at_C           = pod CPU (% of request) around that step
    inflight_per_pod_at_C  = in-flight gauge around that step

The pass is repeated CAL_REPEATS times (default 3) and medians are used. Writes
results/calibration.json, which scripts/derive_targets.py turns into scaler targets.
Needs Prometheus reachable at PROM_URL (the gauge is read from it).

    python tests/calibrate_c.py
"""
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_scaler_runs as H  # reuses helpers and the request logger

STEP_S = int(os.environ.get("CAL_STEP_S", "30"))
STEP_USERS = int(os.environ.get("CAL_STEP_USERS", "1"))
STEPS = int(os.environ.get("CAL_STEPS", "24"))
SKIP_S = int(os.environ.get("CAL_SKIP_S", "10"))      # settling time ignored at the start of each step
REPEATS = int(os.environ.get("CAL_REPEATS", "3"))
SLO_MS = H.SLO_MS


def compute_c(table, slo_ms=SLO_MS):
    """Index of the last step of the initial run of steps that meet the SLO with no failures.

    A step also has to deliver at least 85% of the offered rate (users x 1 req/s); otherwise the
    pod was already saturated even though latency looked acceptable. Returns None if even the
    first step fails.
    """
    last = None
    for i, row in enumerate(table):
        ok = row["p95_ms"] <= slo_ms and row["fail_rate"] == 0 and row["rps"] >= 0.85 * row["users"]
        if not ok:
            break
        last = i
    return last


def operating_point(table, idx):
    """Mean CPU and gauge over the C step and the step before it (less noisy than one step)."""
    rows = table[max(0, idx - 1): idx + 1]
    cpu = statistics.fmean(r["cpu_pct_of_request"] for r in rows if r["cpu_pct_of_request"] is not None)
    infl = [r["inflight_gauge"] for r in rows if r["inflight_gauge"] is not None]
    return cpu, (statistics.fmean(infl) if infl else None)


class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.halt, self.rows = threading.Event(), []

    def run(self):
        while not self.halt.is_set():
            t = time.time()
            try:
                top = H.top_pods()
                cpu = sum(c for c, _ in top.values()) if top else None
                self.rows.append((t, cpu, H.prom_in_flight()))
            except Exception:
                pass
            self.halt.wait(max(0.0, 3.0 - (time.time() - t)))


def reset_one_replica():
    for name in ("ml-inference-cpu", "ml-inference-inflight"):
        H.sh("kubectl", "delete", "hpa", name, "--ignore-not-found")
    H.sh("kubectl", "delete", "scaledobject", H.SCALEDOBJECT_NAME, "--ignore-not-found")
    H.sh("kubectl", "scale", "deployment", H.DEPLOYMENT, "--replicas=1")
    H.sh("kubectl", "rollout", "status", f"deployment/{H.DEPLOYMENT}", "--timeout=300s", timeout=330)
    deadline = time.time() + 300
    while time.time() < deadline:   # wait for exactly one ready pod and an idle CPU
        pods = H.live_pods()
        top = H.top_pods()
        if len(pods) == 1 and H.pod_ready_time(pods[0]) and top and sum(c for c, _ in top.values()) <= H.IDLE_CPU_M:
            break
        time.sleep(10)
    for _ in range(30):
        H.http_predict()


def one_pass(k):
    out_dir = H.ROOT / "results" / "calibration" / f"pass{k}"
    out_dir.mkdir(parents=True, exist_ok=True)
    reset_one_replica()
    stages = [((i + 1) * STEP_S, STEP_USERS * (i + 1)) for i in range(STEPS)]
    (out_dir / "request_logger.py").write_text(H.REQUEST_LOGGER)
    (out_dir / "shape.py").write_text(H.SHAPE_TEMPLATE.replace("__STAGES__", repr(stages)).replace("__SPAWN__", "50"))
    files = [H.ROOT / "load" / "locustfile.py", out_dir / "request_logger.py", out_dir / "shape.py"]
    cmd = [sys.executable, "-m", "locust", "-f", ",".join(map(str, files)), "--headless",
           "-H", H.service_url(), "--logfile", str(out_dir / "locust.log"), "--exit-code-on-error", "0"]
    env = {**os.environ, "RUN_DIR": str(out_dir), "USER_RPS": "1"}
    sampler = Sampler()
    sampler.start()
    t_start = time.time()
    try:
        with open(out_dir / "locust.stdout", "w") as log:
            subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=STEPS * STEP_S + 240)
    finally:
        sampler.halt.set()
        sampler.join(timeout=10)

    ts, lat, ok = H.read_requests(out_dir)
    t0 = min(ts)
    table = []
    for i in range(STEPS):
        lo, hi = i * STEP_S + SKIP_S, (i + 1) * STEP_S
        idx = [j for j, t in enumerate(ts) if lo <= t - t0 < hi]
        if not idx:
            continue
        lats = [lat[j] for j in idx]
        samples = [(c, g) for (t, c, g) in sampler.rows if lo <= t - t0 < hi]
        cpu = [c / H.REQUEST_CPU_M * 100 for c, _ in samples if c is not None]
        gauge = [g for _, g in samples if g is not None]
        table.append({
            "users": STEP_USERS * (i + 1), "rps": round(len(idx) / (hi - lo), 2),
            "p50_ms": round(H.pct(lats, 50)), "p95_ms": round(H.pct(lats, 95)),
            "fail_rate": round(1 - sum(ok[j] for j in idx) / len(idx), 4),
            "cpu_pct_of_request": round(statistics.fmean(cpu), 1) if cpu else None,
            "inflight_gauge": round(statistics.fmean(gauge), 3) if gauge else None,
            "inflight_littles_law": round(len(idx) / (hi - lo) * statistics.fmean(lats) / 1000, 3),
        })
    (out_dir / "table.json").write_text(json.dumps(table, indent=2))
    return table


def main():
    if H.prom_in_flight() is None:
        sys.exit(f"Prometheus not reachable at {H.PROM_URL}. Start the port-forward first:\n"
                 "  kubectl -n monitoring port-forward svc/prom-kube-prometheus-stack-prometheus 9090:9090 &")
    passes = []
    for k in range(1, REPEATS + 1):
        print(f"\n=== calibration pass {k}/{REPEATS} ({STEPS} steps x {STEP_S}s)")
        table = one_pass(k)
        idx = compute_c(table)
        if idx is None:
            print("  SLO already violated at the first step; skipping this pass")
            continue
        cpu, infl = operating_point(table, idx)
        c = table[idx]["rps"]
        print(f"{'users':>6} {'rps':>7} {'p50':>6} {'p95':>7} {'fail':>6} {'cpu%req':>8} {'gauge':>7}")
        for r in table:
            mark = "  <-- C" if r is table[idx] else ""
            print(f"{r['users']:>6} {r['rps']:>7} {r['p50_ms']:>6} {r['p95_ms']:>7} {r['fail_rate']:>6} "
                  f"{str(r['cpu_pct_of_request']):>8} {str(r['inflight_gauge']):>7}{mark}")
        passes.append({"C_RPS": c, "cpu_pct_at_C": cpu, "inflight_per_pod_at_C": infl})
        print(f"  pass {k}: C={c} req/s, CPU at C={cpu:.0f}% of request, gauge at C={infl}")
    usable = [p for p in passes if p["inflight_per_pod_at_C"] is not None]
    if not usable:
        sys.exit("No usable calibration pass (is Prometheus returning the in-flight gauge?)")
    result = {
        "C_RPS": statistics.median(p["C_RPS"] for p in usable),
        "cpu_pct_at_C": statistics.median(p["cpu_pct_at_C"] for p in usable),
        "inflight_per_pod_at_C": statistics.median(p["inflight_per_pod_at_C"] for p in usable),
        "slo_ms": SLO_MS, "passes": usable, "repeats": REPEATS, "step_s": STEP_S, "step_users": STEP_USERS,
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "spread_C": [min(p["C_RPS"] for p in usable), max(p["C_RPS"] for p in usable)],
    }
    (H.ROOT / "results").mkdir(exist_ok=True)
    (H.ROOT / "results" / "calibration.json").write_text(json.dumps(result, indent=2))
    print(f"\nC = {result['C_RPS']} req/s per pod (passes: {[p['C_RPS'] for p in usable]}), "
          f"CPU at C = {result['cpu_pct_at_C']:.0f}% of request, gauge at C = {result['inflight_per_pod_at_C']:.2f}")
    print("Saved results/calibration.json. Next: python scripts/derive_targets.py")


if __name__ == "__main__":
    main()
