#!/usr/bin/env python3
"""Prepare the repository for the v3 experiment (idempotent; every changed file is backed up as <file>.bak_before_v3).

  * tests/test_scaler_runs.py : adds the scaler "keda-cpu" (KEDA with its built-in CPU trigger)
  * scripts/derive_targets.py : the CPU target is read from the measured calibration curve at the request-rate target
                                (so both scalers trigger at the same per-pod load), and the keda-cpu manifest is generated
  * scripts/analyze_stats.py, scripts/make_figures.py : know the name "keda-cpu" (cosmetic)
All edits are computed first and written only if every anchor was found, so a mismatch changes nothing.
    python scripts/apply_v3_patch.py
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
edits, problems = {}, []


def load(rel):
    p = ROOT / rel
    return p, p.read_text() if p.exists() else None


def sub(s, old, new, label):
    if s.count(old) != 1:
        problems.append(f"{label}: anchor found {s.count(old)} times (expected 1)")
        return s
    return s.replace(old, new, 1)


def block(s, start, end, new, label):
    i = s.find(start)
    j = s.find(end, i + 1) if i >= 0 else -1
    if i < 0 or j < 0 or s.count(start) != 1:
        problems.append(f"{label}: block not found")
        return s
    return s[:i] + new + s[j + len(end):]


# ------------------------------------------------------------------ the harness
p, s = load("tests/test_scaler_runs.py")
if s is None:
    problems.append("tests/test_scaler_runs.py not found")
elif '"keda-cpu"' in s:
    print("harness: already supports keda-cpu")
else:
    s = sub(s, '    "keda": {"hpa": "ml-inference-keda", "manifest": GENERATED / "scaledobject-keda.yaml"},\n',
            '    "keda": {"hpa": "ml-inference-keda", "manifest": GENERATED / "scaledobject-keda.yaml"},\n'
            '    "keda-cpu": {"hpa": "ml-inference-keda-cpu", "manifest": GENERATED / "scaledobject-keda-cpu.yaml"},\n', "harness/settings")
    s = sub(s, 'SCALEDOBJECT_NAME = os.environ.get("SCALEDOBJECT_NAME", "ml-inference-keda")',
            'SCALEDOBJECT_NAME = os.environ.get("SCALEDOBJECT_NAME", "ml-inference-keda-cpu" if SCALER == "keda-cpu" else "ml-inference-keda")', "harness/name")
    s = sub(s, "                out.append(f\"KEDA HPA target is {v}, expected {TARGETS['request_rate_target']}\")\n    return out\n",
            "                out.append(f\"KEDA HPA target is {v}, expected {TARGETS['request_rate_target']}\")\n"
            "        if SCALER == \"keda-cpu\" and m.get(\"type\") == \"Resource\":\n"
            "            v = m[\"resource\"][\"target\"].get(\"averageUtilization\")\n"
            "            if v != TARGETS[\"cpu_target_pct\"]:\n"
            "                out.append(f\"KEDA CPU target is {v}%, expected {TARGETS['cpu_target_pct']}%\")\n"
            "    return out\n", "harness/check_targets")
    s = block(s, '    if SCALER == "keda":\n        so = kube_json("get", "scaledobject", SCALEDOBJECT_NAME)',
              'problems.append("KEDA HPA has no External metric")\n',
              '    if SCALER in ("keda", "keda-cpu"):\n'
              '        so = kube_json("get", "scaledobject", SCALEDOBJECT_NAME)\n'
              '        if not so:\n'
              '            problems.append(f"ScaledObject {SCALEDOBJECT_NAME} not found")\n'
              '        else:\n'
              '            conditions = {c["type"]: c["status"] for c in so.get("status", {}).get("conditions", [])}\n'
              '            if conditions.get("Ready") != "True":\n'
              '                problems.append(f"ScaledObject is not Ready: {conditions}")\n'
              '            want = "cpu" if SCALER == "keda-cpu" else "prometheus"\n'
              '            trig = next((t for t in so.get("spec", {}).get("triggers", []) if t.get("type") == want), None)\n'
              '            if not trig:\n'
              '                problems.append(f"ScaledObject has no {want} trigger")\n'
              '            elif SCALER == "keda" and TARGETS and trig.get("metadata", {}).get("threshold") != TARGETS["request_rate_threshold_str"]:\n'
              '                problems.append(f"KEDA threshold is {trig.get(\'metadata\', {}).get(\'threshold\')}, "\n'
              '                                f"expected {TARGETS[\'request_rate_threshold_str\']}")\n'
              '            elif SCALER == "keda-cpu" and TARGETS and str(trig.get("metadata", {}).get("value")) != str(TARGETS["cpu_target_pct"]):\n'
              '                problems.append(f"KEDA CPU value is {trig.get(\'metadata\', {}).get(\'value\')}, expected {TARGETS[\'cpu_target_pct\']}")\n'
              '        wanted_type = "Resource" if SCALER == "keda-cpu" else "External"\n'
              '        if not [m for m in spec.get("metrics", []) if m.get("type") == wanted_type]:\n'
              '            problems.append(f"KEDA HPA has no {wanted_type} metric")\n', "harness/check_cluster")
    s = sub(s, '    sh("kubectl", "delete", "scaledobject", SCALEDOBJECT_NAME, "--ignore-not-found")  # also removes KEDA\'s HPA\n',
            '    for _so in ("ml-inference-keda", "ml-inference-keda-cpu"):   # also removes KEDA\'s HPA\n'
            '        sh("kubectl", "delete", "scaledobject", _so, "--ignore-not-found")\n', "harness/activate")
    edits[p] = s

# ------------------------------------------------------------------ target derivation
p, s = load("scripts/derive_targets.py")
if s is None:
    problems.append("scripts/derive_targets.py not found")
elif "_cpu_model" in s:
    print("derive_targets: already updated")
else:
    s = sub(s, "import json\nimport os\nfrom pathlib import Path\n", "import json\nimport os\nimport statistics\nfrom pathlib import Path\n", "derive/import")
    s = sub(s, "def derive(calib, fraction=0.8, max_replicas=10, window=\"1m\"):\n",
            '''def _cpu_model(rate_target, slo_ms=500):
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
''', "derive/def")
    s = sub(s, '''    cpu_target = int(round(fraction * cpu_at_c / 5.0) * 5)
    cpu_target = min(100, max(10, cpu_target))

    request_rate_target = round(fraction * capacity, 2)
''', '''    request_rate_target = round(fraction * capacity, 2)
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
''', "derive/cpu")
    s = sub(s, '        "notes": [],\n    }\n', '        "notes": notes,\n        "cpu_model": model[1] if model else None,\n    }\n', "derive/notes")
    s = sub(s, '        ("scaledobject-keda.yaml.tpl", "scaledobject-keda.yaml"),\n',
            '        ("scaledobject-keda.yaml.tpl", "scaledobject-keda.yaml"),\n        ("scaledobject-keda-cpu.yaml.tpl", "scaledobject-keda-cpu.yaml"),\n', "derive/templates")
    s = sub(s, '    print(f"CPU target: {targets[\'cpu_target_pct\']}%")\n', '    print(f"CPU target: {targets[\'cpu_target_pct\']}%")\n    for note in targets["notes"]:\n        print(f"  note: {note}")\n', "derive/print")
    edits[p] = s

# ------------------------------------------------------------------ cosmetic: names in the analysis scripts
p, s = load("scripts/analyze_stats.py")
if s is not None and '"keda-cpu"' not in s:
    s = s.replace('SCALERS = ["cpu-hpa", "hpa-inflight", "keda"]', 'SCALERS = ["cpu-hpa", "hpa-inflight", "keda", "keda-cpu"]')
    s = s.replace('"keda": "KEDA", "static": "static"}', '"keda": "KEDA", "keda-cpu": "KEDA (CPU)", "static": "static"}')
    edits[p] = s
p, s = load("scripts/make_figures.py")
if s is not None and '"keda-cpu"' not in s:
    s = s.replace('"keda": "KEDA (in-flight)"}', '"keda": "KEDA (request rate)", "keda-cpu": "KEDA (CPU)"}')
    s = s.replace('"keda": "#55A868"}', '"keda": "#55A868", "keda-cpu": "#8172B3"}')
    edits[p] = s

if problems:
    print("PATCH NOT APPLIED (nothing was changed):")
    for q in problems:
        print("  -", q)
    sys.exit(1)
for path, text in edits.items():
    compile(text, str(path), "exec") if path.suffix == ".py" else None
for path, text in edits.items():
    shutil.copy(path, str(path) + ".bak_before_v3")
    path.write_text(text)
    print(f"patched {path.relative_to(ROOT)}")
tpl = ROOT / "k8s" / "templates" / "scaledobject-keda-cpu.yaml.tpl"
print("ok: v3 patch complete" + ("" if tpl.exists() else "  (WARNING: k8s/templates/scaledobject-keda-cpu.yaml.tpl is missing)"))
