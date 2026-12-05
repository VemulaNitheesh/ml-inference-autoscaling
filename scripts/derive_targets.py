#!/usr/bin/env python3
"""Derive CPU and request-rate autoscaling targets from calibration."""

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def derive(calib, fraction=0.8, max_replicas=10, window="1m"):
    cpu_at_c = float(calib["cpu_pct_at_C"])
    capacity = float(calib["C_RPS"])

    cpu_target = int(round(fraction * cpu_at_c / 5.0) * 5)
    cpu_target = min(100, max(10, cpu_target))

    request_rate_target = round(fraction * capacity, 2)

    return {
        "C_RPS": capacity,
        "target_fraction": fraction,
        "max_replicas": max_replicas,
        "window": window,
        "cpu_pct_at_C": cpu_at_c,
        "cpu_target_pct": cpu_target,
        "request_rate_target": request_rate_target,
        "request_rate_threshold_str": f"{request_rate_target:g}",
        "notes": [],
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
    print(f"Request-rate target: {targets['request_rate_target']} req/s per pod")
    print(f"Maximum replicas: {targets['max_replicas']}")
    print("Generated manifests in k8s/generated/")


if __name__ == "__main__":
    main()
