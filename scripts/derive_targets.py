#!/usr/bin/env python3
"""Derive CPU and request-rate autoscaling targets from calibration."""

import json
import os
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _cpu_model(rate_target, slo_ms=500):
    """CPU (% of request) a pod uses at `rate_target` req/s, read from the calibration curve.

    For every calibration pass a straight line cpu% = a + b * rps is fitted through the steps that met the SLO
    (this includes the fixed per-pod overhead); the median prediction over the passes is returned, so that the
    CPU target and the request-rate target describe the SAME per-pod load. Returns (prediction, details) or None.
    """
    preds = []
    for table_path in sorted((ROOT / "results" / "calibration").glob("pass*/table.json")):
        rows = []
        for r in json.loads(table_path.read_text()):
            if r["p95_ms"] > slo_ms or r["fail_rate"] > 0 or r["rps"] < 0.85 * r["users"]:
                break
            if r.get("cpu_pct_of_request") is not None:
                rows.append((r["rps"], r["cpu_pct_of_request"]))
        if len(rows) >= 5:
            b, a = statistics.linear_regression([x for x, _ in rows], [y for _, y in rows])
            preds.append((a + b * rate_target, a, b))
    if not preds:
        return None
    mid = statistics.median(p[0] for p in preds)
    return mid, {"passes": len(preds), "intercept_pct": statistics.median(p[1] for p in preds),
                 "slope_pct_per_rps": statistics.median(p[2] for p in preds)}


def derive(calib, fraction=0.8, max_replicas=10, window="1m"):
    cpu_at_c = float(calib["cpu_pct_at_C"])
    capacity = float(calib["C_RPS"])

    request_rate_target = round(fraction * capacity, 2)
    notes = []
    model = _cpu_model(request_rate_target)
    if model is not None:
        cpu_target = int(round(model[0] / 5.0) * 5)
        notes.append(f"CPU target = measured pod CPU at the request-rate target ({request_rate_target} req/s): {model[0]:.1f}% of request")
    else:
        cpu_target = int(round(fraction * cpu_at_c / 5.0) * 5)
        notes.append("calibration tables not found: CPU target = fraction x CPU at C")
    if cpu_target > 100:
        notes.append("the CPU target is above 100% of the request: allowed, pods may use up to their limit")
    cpu_target = min(190, max(10, cpu_target))

    return {
        "C_RPS": capacity,
        "target_fraction": fraction,
        "max_replicas": max_replicas,
        "window": window,
        "cpu_pct_at_C": cpu_at_c,
        "cpu_target_pct": cpu_target,
        "request_rate_target": request_rate_target,
        "request_rate_threshold_str": f"{request_rate_target:g}",
        "notes": notes,
        "cpu_model": model[1] if model else None,
    }


def render(template, targets):
    replacements = {
        "@@MAX_REPLICAS@@": str(targets["max_replicas"]),
        "@@CPU_TARGET@@": str(targets["cpu_target_pct"]),
        "@@REQUEST_RATE_TARGET@@": targets["request_rate_threshold_str"],
        "@@WINDOW@@": targets["window"],
    }

    for old, new in replacements.items():
        template = template.replace(old, new)

    return template


def main():
    calibration_path = ROOT / "results" / "calibration.json"

    if not calibration_path.exists():
        raise SystemExit("Run python tests/calibrate_c.py first.")

    calibration = json.loads(calibration_path.read_text())

    fraction = float(os.environ.get("TARGET_FRACTION", "0.8"))
    max_replicas = int(os.environ.get("MAX_REPLICAS", "10"))
    window = os.environ.get("REQUEST_RATE_WINDOW", "1m")

    targets = derive(calibration, fraction, max_replicas, window)

    out = ROOT / "k8s" / "generated"
    out.mkdir(parents=True, exist_ok=True)

    templates = [
        ("hpa-cpu.yaml.tpl", "hpa-cpu.yaml"),
        ("hpa-inflight.yaml.tpl", "hpa-inflight.yaml"),
        ("scaledobject-keda.yaml.tpl", "scaledobject-keda.yaml"),
        ("scaledobject-keda-cpu.yaml.tpl", "scaledobject-keda-cpu.yaml"),
        ("prometheus-adapter-values.yaml.tpl", "prometheus-adapter-values.yaml"),
    ]

    for template_name, output_name in templates:
        source = ROOT / "k8s" / "templates" / template_name
        rendered = render(source.read_text(), targets)

        if "@@" in rendered:
            raise SystemExit(f"Unresolved placeholder in {output_name}")

        (out / output_name).write_text(rendered)

    (ROOT / "results" / "targets.json").write_text(
        json.dumps(targets, indent=2)
    )

    print(f"Measured capacity: {targets['C_RPS']} req/s per pod")
    print(f"CPU target: {targets['cpu_target_pct']}%")
    for note in targets["notes"]:
        print(f"  note: {note}")
    print(f"Request-rate target: {targets['request_rate_target']} req/s per pod")
    print(f"Maximum replicas: {targets['max_replicas']}")
    print("Generated manifests in k8s/generated/")


if __name__ == "__main__":
    main()
