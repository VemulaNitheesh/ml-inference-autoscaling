#!/usr/bin/env python3
"""Decide, BEFORE committing to a 20-hour experiment, whether the machine holds its speed under sustained load.

Alternates a sustained burn (about 80% of one pod's calibrated capacity for BURN_S seconds, which heats the
machine like a real run) with an idle probe, for --minutes minutes, and compares every probe with the reference.

    python scripts/stability_check.py --minutes 60
Verdict STABLE only if every probe is within --factor (default 1.25x) of the reference AND the last third of the
probes is not slower than the first third by more than 15%. Exit code 0 = stable, 1 = unstable.
Use --no-cluster to skip the kubectl reset (testing only).
"""
import argparse
import json
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import platform_probe as P  # noqa: E402


def burn(url, body, rps, seconds):
    stop = time.time() + seconds
    errors = [0]

    def worker():
        while time.time() < stop:
            t = time.time()
            try:
                P._post(url, body, 10)
            except Exception:
                errors[0] += 1
            time.sleep(max(0.0, 1.0 - (time.time() - t)))
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, int(rps)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors[0]


def reset_cluster():
    k = lambda *a: subprocess.run(["kubectl", *a], capture_output=True, text=True)
    for n in ("ml-inference-cpu", "ml-inference-inflight"):
        k("delete", "hpa", n, "--ignore-not-found")
    k("delete", "scaledobject", "ml-inference-keda", "--ignore-not-found")
    k("scale", "deployment", "ml-inference", "--replicas=1")
    k("rollout", "status", "deployment/ml-inference", "--timeout=300s")
    time.sleep(30)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--burn-s", type=float, default=180)
    ap.add_argument("--burn-rps", type=float, default=None)
    ap.add_argument("--factor", type=float, default=1.25)
    ap.add_argument("--warmup-s", type=float, default=60, help="warm-up burn before measuring (not counted)")
    ap.add_argument("--no-cluster", action="store_true")
    a = ap.parse_args()
    ref = P.load_reference()
    if not ref:
        sys.exit("no reference: run `python scripts/platform_probe.py --set-reference` first")
    cal = P.ROOT / "results" / "calibration.json"
    c = json.loads(cal.read_text())["C_RPS"] if cal.exists() else 15
    rps = a.burn_rps or 0.8 * c
    url = P.service_url()
    if not a.no_cluster:
        reset_cluster()
    body = P.PAYLOAD.read_bytes()
    print(f"reference {ref['reference_ms']:.1f} ms | burn {rps:.0f} req/s for {a.burn_s:.0f} s, then probe; {a.minutes:.0f} min")
    print(f"warm-up: {a.warmup_s:.0f} s of load before measuring (a cold pod right after the reset is slower; not counted)")
    burn(url, body, rps, a.warmup_s)
    time.sleep(5)
    w = P.gate(url, ref, a.factor + 1, n=30)
    print(f"  warm-up probe {w['probe_ms']:.1f} ms = {w['ratio']:.2f}x the reference (not counted)")
    ratios, start = [], time.time()
    while time.time() - start < a.minutes * 60:
        err = burn(url, body, rps, a.burn_s)
        time.sleep(5)
        g = P.gate(url, ref, a.factor + 1, n=60)
        ratios.append(g["ratio"])
        print(f"  t={(time.time() - start) / 60:5.1f} min  probe {g['probe_ms']:6.1f} ms  ratio {g['ratio']:.2f}x  burn errors {err}")
    k = max(1, len(ratios) // 3)
    first, last = statistics.median(ratios[:k]), statistics.median(ratios[-k:])
    worst, trend = max(ratios), last / first
    ok = worst <= a.factor and trend <= 1.15
    print(f"\nprobes: {len(ratios)}  worst ratio {worst:.2f}x  trend (last third / first third) {trend:.2f}")
    print("VERDICT:", "STABLE - safe to start the experiment" if ok else
          "UNSTABLE - do NOT start; fix the machine (power mode, CPU governor, cooling, background load) and repeat")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
