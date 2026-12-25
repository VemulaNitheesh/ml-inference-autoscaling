#!/usr/bin/env python3
"""Replicas needed with the OPEN-loop generator (reviewer point 2).

Same rule as scripts/needed_replicas.py (smallest k of static replicas, no autoscaler, with p95 <= 500 ms, no failed request
and throughput >= 85% of the offered rate, passed twice in a row), but the load is a fixed request rate from load/openloop.py
(offered rate = round(amplitude x C) req/s) instead of Locust users. Writes results/v4/needed_replicas_open.json.

    python scripts/needed_replicas_open.py --amps 2 3        # about 25-45 min per amplitude
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import v4_common as C  # noqa: E402
from needed_replicas import evaluate, search  # noqa: E402

H = C.H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--amps", nargs="+", type=float, default=[2, 3])
    ap.add_argument("--seconds", type=int, default=180)
    ap.add_argument("--url", default=None, help="address of the load (default: the service address)")
    a = ap.parse_args()
    capacity = H.C_RPS
    if not capacity:
        sys.exit("results/calibration.json not found")
    path = C.OUT / "needed_replicas_open.json"
    result = json.loads(path.read_text()) if path.exists() else {"amps": {}}
    result.update({"C_RPS": capacity, "slo_ms": 500, "seconds": a.seconds, "generator": "open loop (load/openloop.py)",
                   "rule": "p95 <= 500 ms, no failed request, throughput >= 85% of offered rate, passed twice in a row"})
    for amp in a.amps:
        rate = max(1, round(amp * capacity))
        n_test = [0]

        def run_k(k, rate=rate, amp=amp, n_test=n_test):
            n_test[0] += 1
            out_dir = C.OUT / "needed_open" / f"amp{amp:g}C_k{k}_t{n_test[0]}"
            C.settle(k)
            C.run_generator("open", out_dir, [(a.seconds, rate)], a.url)
            ts, lat, ok = H.read_requests(out_dir)
            r = evaluate(ts, lat, ok, rate)
            print(f"  {amp:g}C ({rate} req/s), {k} replicas: p95 {r['p95_ms']} ms, failures {r['fail_rate']}, "
                  f"throughput {r['rps']}/s -> {'PASS' if r['passed'] else 'fail'}", flush=True)
            return r

        print(f"\n=== {amp:g}C = {rate} req/s offered (calibrated capacity {capacity} req/s per pod)", flush=True)
        needed, tests = search(rate, capacity, run_k)
        result["amps"][f"{amp:g}"] = {"rate": rate, "needed": needed if needed is not None else ">10", "tests": tests}
        print(f"  replicas needed at {amp:g}C (open loop): {needed if needed is not None else 'more than 10'}", flush=True)
        path.write_text(json.dumps(result, indent=2))
    C.settle(1)
    print(f"\nSaved {path.relative_to(C.ROOT)}")


if __name__ == "__main__":
    main()
