#!/usr/bin/env python3
"""Measure C: the requests/sec ONE pod sustains with p95 under the SLO and no failures.

Removes every autoscaler, pins the Deployment to 1 replica, then steps the load up
(+2 users every 20 s, ~1 request/sec per user) for 10 minutes. Writes
results/calibration.json, which the experiment harness reads automatically.

    python tests/calibrate_c.py
"""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_scaler_runs as H  # reuses helpers and the request logger

STEP_S, STEP_USERS, STEPS, SKIP_S = 20, 2, 30, 6


def main():
    out_dir = H.ROOT / "results" / "calibration"
    out_dir.mkdir(parents=True, exist_ok=True)

    print("Removing autoscalers and pinning to 1 replica ...")
    for name in ("ml-inference-cpu", "ml-inference-inflight"):
        H.sh("kubectl", "delete", "hpa", name, "--ignore-not-found")
    H.sh("kubectl", "delete", "scaledobject", H.SCALEDOBJECT_NAME, "--ignore-not-found")
    H.sh("kubectl", "scale", "deployment", H.DEPLOYMENT, "--replicas=1")
    H.sh("kubectl", "rollout", "status", f"deployment/{H.DEPLOYMENT}", "--timeout=300s", timeout=330)
    time.sleep(30)
    for _ in range(30):  # warm-up
        H.http_predict()

    stages = [((k + 1) * STEP_S, STEP_USERS * (k + 1)) for k in range(STEPS)]
    (out_dir / "request_logger.py").write_text(H.REQUEST_LOGGER)
    (out_dir / "shape.py").write_text(
        H.SHAPE_TEMPLATE.replace("__STAGES__", repr(stages)).replace("__SPAWN__", "50"))
    files = [H.ROOT / "load" / "locustfile.py", out_dir / "request_logger.py", out_dir / "shape.py"]
    cmd = [sys.executable, "-m", "locust", "-f", ",".join(map(str, files)), "--headless",
           "-H", H.service_url(), "--logfile", str(out_dir / "locust.log"), "--exit-code-on-error", "0"]
    print(f"Stepping load for {STEPS * STEP_S // 60} minutes ...")
    env = {**__import__("os").environ, "RUN_DIR": str(out_dir)}
    with open(out_dir / "locust.stdout", "w") as log:
        subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=STEPS * STEP_S + 180)

    ts, lat, ok = H.read_requests(out_dir)
    t0 = min(ts)
    table = []
    for k in range(STEPS):
        lo, hi = k * STEP_S + SKIP_S, (k + 1) * STEP_S
        rows = [(l, o) for t, l, o in zip(ts, lat, ok) if lo <= t - t0 < hi]
        if not rows:
            continue
        lats = [l for l, _ in rows]
        table.append({"users": STEP_USERS * (k + 1),
                      "rps": round(len(rows) / (hi - lo), 1),
                      "p95_ms": round(H.pct(lats, 95)),
                      "fail_rate": round(1 - sum(o for _, o in rows) / len(rows), 4)})

    c = None
    for row in table:  # last step before the first one that breaks the SLO
        if row["p95_ms"] <= H.SLO_MS and row["fail_rate"] == 0:
            c = row["rps"]
        else:
            break
    print(f"\n{'users':>6} {'rps':>7} {'p95_ms':>8} {'fail':>7}")
    for r in table:
        print(f"{r['users']:>6} {r['rps']:>7} {r['p95_ms']:>8} {r['fail_rate']:>7}")
    if not c:
        sys.exit("Could not determine C (SLO broken at the first step). Check the deployment.")

    (H.ROOT / "results").mkdir(exist_ok=True)
    (H.ROOT / "results" / "calibration.json").write_text(
        json.dumps({"C_RPS": c, "slo_ms": H.SLO_MS, "table": table}, indent=2))
    print(f"\nC = {c} requests/sec per pod (p95 <= {H.SLO_MS} ms, no failures)")
    u = lambda m: max(1, round(m * c))
    print("Planned loads (users ~ requests/sec):")
    print(f"  normal : {u(H.MULT['normal'])} users steady")
    print(f"  bursty : {u(H.MULT['bursty_base'])} users baseline -> {u(H.MULT['bursty_spike'])} users spikes")
    print(f"  heavy  : ramp to {u(H.MULT['heavy'])} users, then hold")
    print("Saved results/calibration.json")


if __name__ == "__main__":
    main()
