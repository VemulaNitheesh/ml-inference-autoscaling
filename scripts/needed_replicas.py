#!/usr/bin/env python3
"""Empirical 'replicas needed' for each spike amplitude, independent of both scalers.

For an amplitude of a x C the spike has round(a x C) users. For k = 1, 2, ... static replicas (no autoscaler) the same
closed-loop load as in the experiment is applied for SECONDS and the steady part is judged:
   passed  <=>  p95 <= 500 ms  and  no failed request  and  throughput >= 85% of the users
The smallest k that passes twice in a row is the replicas needed. Writes results/v3/needed_replicas.json.

    python scripts/needed_replicas.py --amps 2 4        # about 20 min per amplitude
"""
import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLO_MS = 500


def evaluate(ts, lat, ok, users, t_from=60.0):
    """Pure function: judge the steady part of one static-replica test."""
    t0 = min(ts)
    idx = [i for i, t in enumerate(ts) if t - t0 >= t_from]
    if not idx:
        return {"p95_ms": None, "fail_rate": None, "rps": 0.0, "passed": False}
    span = max(ts[i] - t0 for i in idx) - t_from or 1.0
    lats = sorted(lat[i] for i in idx)
    p95 = lats[min(len(lats) - 1, int(0.95 * (len(lats) - 1) + 0.5))]
    fail = 1 - sum(ok[i] for i in idx) / len(idx)
    rps = len(idx) / span
    return {"p95_ms": round(p95), "fail_rate": round(fail, 4), "rps": round(rps, 1), "passed": bool(p95 <= SLO_MS and fail == 0 and rps >= 0.85 * users)}


def search(users, capacity, run_k, max_k=10, confirm=True):
    """Pure function: smallest k that passes (twice in a row when confirm=True). Returns (k or None, tests)."""
    k, tests = max(1, math.ceil(users / capacity) - 1), []
    while k <= max_k:
        r = run_k(k)
        tests.append({**r, "k": k})
        if r["passed"]:
            if not confirm:
                return k, tests
            r2 = run_k(k)
            tests.append({**r2, "k": k, "confirm": True})
            if r2["passed"]:
                return k, tests
        k += 1
    return None, tests


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--amps", nargs="+", type=float, default=[2, 4])
    ap.add_argument("--seconds", type=int, default=180)
    ap.add_argument("--merge", action="store_true", help="keep amplitudes already measured in needed_replicas.json and add these")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT / "tests"))
    import test_scaler_runs as H

    capacity = H.C_RPS
    if not capacity:
        sys.exit("results/calibration.json not found: calibrate first")

    def settle(n):
        for name in ("ml-inference-cpu", "ml-inference-inflight"):
            H.sh("kubectl", "delete", "hpa", name, "--ignore-not-found")
        for so in ("ml-inference-keda", "ml-inference-keda-cpu"):
            H.sh("kubectl", "delete", "scaledobject", so, "--ignore-not-found")
        H.sh("kubectl", "scale", "deployment", H.DEPLOYMENT, f"--replicas={n}")
        H.sh("kubectl", "rollout", "status", f"deployment/{H.DEPLOYMENT}", "--timeout=300s", timeout=330)
        deadline = time.time() + 300
        while time.time() < deadline:
            pods = [p for p in H.live_pods() if "deletionTimestamp" not in p["metadata"]]
            top = H.top_pods()
            if len(pods) == n and all(H.pod_ready_time(p) for p in pods) and top and sum(c for c, _ in top.values()) <= H.IDLE_CPU_M * n:
                break
            time.sleep(8)
        for _ in range(30):
            H.http_predict()

    result = {"C_RPS": capacity, "slo_ms": SLO_MS, "seconds": a.seconds, "rule": "p95 <= 500 ms, no failure, throughput >= 85% of users, passed twice", "amps": {}}
    prev = ROOT / "results" / "v3" / "needed_replicas.json"
    if a.merge and prev.exists():
        result["amps"] = json.loads(prev.read_text()).get("amps", {})
    for amp in a.amps:
        users = max(1, round(amp * capacity))
        n_test = [0]

        def run_k(k, users=users, amp=amp, n_test=n_test):
            n_test[0] += 1
            out_dir = ROOT / "results" / "v3" / "needed" / f"amp{amp:g}C_k{k}_t{n_test[0]}"
            out_dir.mkdir(parents=True, exist_ok=True)
            settle(k)
            stages = [(a.seconds, users)]
            (out_dir / "request_logger.py").write_text(H.REQUEST_LOGGER)
            (out_dir / "shape.py").write_text(H.SHAPE_TEMPLATE.replace("__STAGES__", repr(stages)).replace("__SPAWN__", "50"))
            files = [ROOT / "load" / "locustfile.py", out_dir / "request_logger.py", out_dir / "shape.py"]
            cmd = [sys.executable, "-m", "locust", "-f", ",".join(map(str, files)), "--headless", "-H", H.service_url(),
                   "--logfile", str(out_dir / "locust.log"), "--exit-code-on-error", "0"]
            env = {**__import__("os").environ, "RUN_DIR": str(out_dir), "USER_RPS": "1"}
            with open(out_dir / "locust.stdout", "w") as log:
                subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=a.seconds + 240)
            ts, lat, ok = H.read_requests(out_dir)
            r = evaluate(ts, lat, ok, users)
            print(f"  {amp:g}C ({users} users), {k} replicas: p95 {r['p95_ms']} ms, failures {r['fail_rate']}, throughput {r['rps']}/s -> "
                  f"{'PASS' if r['passed'] else 'fail'}", flush=True)
            return r

        print(f"\n=== {amp:g}C = {users} users (calibrated capacity {capacity} req/s per pod)", flush=True)
        needed, tests = search(users, capacity, run_k)
        result["amps"][f"{amp:g}"] = {"users": users, "needed": needed if needed is not None else f">{10}", "tests": tests}
        print(f"  replicas needed at {amp:g}C: {needed if needed is not None else 'more than 10'}", flush=True)
    settle(1)
    (ROOT / "results" / "v3").mkdir(parents=True, exist_ok=True)
    (ROOT / "results" / "v3" / "needed_replicas.json").write_text(json.dumps(result, indent=2))
    print("\nSaved results/v3/needed_replicas.json")


if __name__ == "__main__":
    main()
