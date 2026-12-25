#!/usr/bin/env python3
"""Logs the two request-rate signals every 5 s into results/v4/signals.csv, for the whole experiment:
   pod_rate_1m / pod_rate_15s      : requests counted INSIDE the pods (inference_requests_total, what KEDA 'keda' reads)
   ingress_rate_1m / ingress_rate_15s : requests counted at the ingress controller, in front of the pods (empty if no ingress)
   ready_pods                       : ready replicas
    python scripts/signal_logger_v4.py --parent <pid>      # stops when the parent process ends
"""
import argparse
import csv
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROM = os.environ.get("PROM_URL", "http://localhost:9090")


def q(expr):
    try:
        with urllib.request.urlopen(f"{PROM}/api/v1/query?query={urllib.parse.quote(expr)}", timeout=4) as r:
            res = json.load(r)["data"]["result"]
        return float(res[0]["value"][1]) if res else ""
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parent", type=int, default=0)
    a = ap.parse_args()
    out = ROOT / "results" / "v4" / "signals.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    new = not out.exists()
    qi = ""
    try:
        qi = json.loads((ROOT / "results" / "v4" / "ingress_query.json").read_text())["query"]
    except Exception:
        pass
    with open(out, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["epoch", "pod_rate_1m", "pod_rate_15s", "ingress_rate_1m", "ingress_rate_15s", "ready_pods"])
        while True:
            if a.parent and not Path(f"/proc/{a.parent}").exists():
                break
            t = time.time()
            pod1 = q('sum(rate(inference_requests_total{job="ml-inference"}[1m]))')
            pod15 = q('sum(rate(inference_requests_total{job="ml-inference"}[15s]))')
            if qi:
                ing1, ing15 = q(qi), q(qi.replace("[1m]", "[15s]"))
            else:
                ing1 = ing15 = ""
            ready = q('sum(kube_deployment_status_replicas_ready{deployment="ml-inference"})')
            w.writerow([f"{t:.1f}", pod1, pod15, ing1, ing15, ready])
            f.flush()
            time.sleep(max(0.0, 5 - (time.time() - t)))


if __name__ == "__main__":
    main()
