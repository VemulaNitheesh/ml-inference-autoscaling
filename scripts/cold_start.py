#!/usr/bin/env python3
"""Measure pod cold start and model load time on the real Deployment (no app change needed).

Repeatedly deletes the single pod and, for each replacement, decomposes the time to Ready using Kubernetes
timestamps and uvicorn's log lines (kubectl logs --timestamps):

  python_boot_s    container started  -> uvicorn 'Waiting for application startup'
  model_load_s     'Waiting for application startup' -> 'Application startup complete'   (the model is loaded in this window)
  readiness_wait_s 'Application startup complete' -> pod Ready                         (readiness probe period)
  scheduling_s     pod created -> container started
  total_cold_start_s pod created -> Ready
Kubernetes timestamps have 1-second resolution (log lines are finer), so treat sums with +-1 s.

    python scripts/cold_start.py --reps 15        # about 6 minutes; writes results/cold_start/cold_start.csv
"""
import argparse
import csv
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def k(*args, timeout=90):
    return subprocess.run(["kubectl", *args], capture_output=True, text=True, timeout=timeout).stdout


def epoch(s):
    s = s.strip().rstrip("Z")
    if "." in s:
        base, frac = s.split(".")
        s = f"{base}.{(frac + '000000')[:6]}"
        fmt = "%Y-%m-%dT%H:%M:%S.%f"
    else:
        fmt = "%Y-%m-%dT%H:%M:%S"
    return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).timestamp()


def parse_logs(text):
    """Times (epoch) of uvicorn lifecycle lines from `kubectl logs --timestamps` output."""
    ev = {}
    for line in text.splitlines():
        m = re.match(r"(\d{4}-\S+)\s+(.*)", line)
        if not m:
            continue
        t, msg = epoch(m.group(1)), m.group(2)
        if "Waiting for application startup" in msg:
            ev.setdefault("startup_begin", t)
        elif "Application startup complete" in msg:
            ev.setdefault("startup_complete", t)
    return ev


def decompose(created, started, ready, ev):
    out = {"scheduling_s": started - created, "total_cold_start_s": ready - created}
    if "startup_begin" in ev and "startup_complete" in ev:
        out["python_boot_s"] = ev["startup_begin"] - started
        out["model_load_s"] = ev["startup_complete"] - ev["startup_begin"]
        out["readiness_wait_s"] = ready - ev["startup_complete"]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=15)
    a = ap.parse_args()
    for n in ("ml-inference-cpu", "ml-inference-inflight"):
        k("delete", "hpa", n, "--ignore-not-found")
    k("delete", "scaledobject", "ml-inference-keda", "--ignore-not-found")
    k("scale", "deployment", "ml-inference", "--replicas=1")
    k("rollout", "status", "deployment/ml-inference", "--timeout=300s")
    rows = []
    for i in range(a.reps):
        import json
        old = json.loads(k("get", "pods", "-l", "app=ml-inference", "-o", "json"))["items"]
        old_names = {p["metadata"]["name"] for p in old}
        k("delete", "pod", *old_names, "--wait=false")
        pod = None
        deadline = time.time() + 180
        while time.time() < deadline:
            items = json.loads(k("get", "pods", "-l", "app=ml-inference", "-o", "json"))["items"]
            new = [p for p in items if p["metadata"]["name"] not in old_names and "deletionTimestamp" not in p["metadata"]]
            if new:
                ready = [c for c in new[0]["status"].get("conditions", []) if c["type"] == "Ready" and c["status"] == "True"]
                started = (new[0]["status"].get("containerStatuses") or [{}])[0].get("state", {}).get("running", {}).get("startedAt")
                if ready and started:
                    pod = (new[0], ready[0]["lastTransitionTime"], started)
                    break
            time.sleep(1)
        if not pod:
            print(f"  rep {i + 1}: replacement pod did not become Ready in 180 s")
            continue
        p, ready_t, started_t = pod
        logs = k("logs", p["metadata"]["name"], "--timestamps")
        d = decompose(epoch(p["metadata"]["creationTimestamp"]), epoch(started_t), epoch(ready_t), parse_logs(logs))
        rows.append(d)
        print(f"  rep {i + 1:2d}: " + "  ".join(f"{k_}={v:.1f}" for k_, v in d.items()))
        time.sleep(10)
    if not rows:
        sys.exit("no successful repetitions")
    out = ROOT / "results" / "cold_start"
    out.mkdir(parents=True, exist_ok=True)
    cols = sorted({c for r in rows for c in r})
    with open(out / "cold_start.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"\n{len(rows)} cold starts (seconds): median [min-max]")
    for c in ("scheduling_s", "python_boot_s", "model_load_s", "readiness_wait_s", "total_cold_start_s"):
        v = [r[c] for r in rows if c in r]
        if v:
            print(f"  {c:20s} {statistics.median(v):5.1f}  [{min(v):.1f}-{max(v):.1f}]")
    print(f"wrote {out / 'cold_start.csv'}")


if __name__ == "__main__":
    main()
