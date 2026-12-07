#!/usr/bin/env python3
"""Platform speed probe and gate.

The probe sends requests ONE AT A TIME to an idle single-replica service, so there is no queueing: the median
latency is the per-request service time, which is proportional to how fast the machine is right now. The
experiment targets (CPU %, request rate per pod) were calibrated at one platform speed, so a run is only
comparable if the platform is still close to that speed.

    python scripts/platform_probe.py                   # one probe, compared with the reference
    python scripts/platform_probe.py --set-reference   # store the reference (run right after calibration,
                                                       #   on a machine in its normal fast state)
Environment: URL (service URL; default http://<minikube ip>:30080).
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REF_FILE = ROOT / "results" / "probe_reference.json"
PAYLOAD = ROOT / "load" / "payload.json"


def service_url():
    if os.environ.get("URL"):
        return os.environ["URL"].rstrip("/")
    ip = subprocess.run(["minikube", "ip"], capture_output=True, text=True).stdout.strip()
    if not ip:
        sys.exit("set URL=http://<host>:30080 (could not determine it from minikube)")
    return f"http://{ip}:30080"


def _post(url, body, timeout):
    req = urllib.request.Request(url + "/predict", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Connection": "close"})
    t = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read()
        status = r.status
    return status, (time.perf_counter() - t) * 1000


def probe(url, payload_path=PAYLOAD, n=150, warmup=20, timeout=10):
    body = Path(payload_path).read_bytes()
    for _ in range(warmup):
        _post(url, body, timeout)
    lat = []
    for _ in range(n):
        status, ms = _post(url, body, timeout)
        if status != 200:
            raise RuntimeError(f"/predict returned HTTP {status}")
        lat.append(ms)
    lat.sort()
    return {"median_ms": statistics.median(lat), "p90_ms": lat[max(0, int(0.9 * len(lat)) - 1)], "n": n}


def load_reference(path=REF_FILE):
    return json.loads(Path(path).read_text()) if Path(path).exists() else None


def set_reference(url, repeats=5, gap_s=20, path=REF_FILE, payload_path=PAYLOAD):
    vals = []
    for i in range(repeats):
        vals.append(probe(url, payload_path)["median_ms"])
        print(f"  reference probe {i + 1}/{repeats}: {vals[-1]:.1f} ms")
        if i < repeats - 1:
            time.sleep(gap_s)
    med = statistics.median(vals)
    ref = {"reference_ms": med, "samples_ms": vals, "relative_spread": (max(vals) - min(vals)) / med,
           "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(ref, indent=2))
    return ref


def gate(url, ref, factor=1.5, n=100, payload_path=PAYLOAD):
    """ok if the platform is within [1/factor, factor] of the reference speed."""
    r = probe(url, payload_path, n=n)
    ratio = r["median_ms"] / ref["reference_ms"]
    return {"ok": (1 / factor) <= ratio <= factor, "ratio": ratio, "probe_ms": r["median_ms"],
            "reference_ms": ref["reference_ms"], "factor": factor,
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--set-reference", action="store_true")
    ap.add_argument("--factor", type=float, default=1.5)
    a = ap.parse_args()
    url = service_url()
    if a.set_reference:
        ref = set_reference(url)
        print(f"reference = {ref['reference_ms']:.1f} ms per request (spread {100 * ref['relative_spread']:.0f}%)")
        if ref["relative_spread"] > 0.15:
            print("WARNING: the reference itself is unstable (>15% spread). Fix the machine before using it.")
    else:
        ref = load_reference()
        if not ref:
            sys.exit("no reference yet: run with --set-reference on a machine in its normal state")
        g = gate(url, ref, a.factor)
        print(f"probe {g['probe_ms']:.1f} ms vs reference {g['reference_ms']:.1f} ms -> {g['ratio']:.2f}x  "
              f"{'OK' if g['ok'] else 'OUT OF RANGE'} (allowed {1 / a.factor:.2f}x to {a.factor:.2f}x)")
        sys.exit(0 if g["ok"] else 1)
