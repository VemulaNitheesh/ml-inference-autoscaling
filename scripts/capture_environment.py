#!/usr/bin/env python3
"""Record the hardware and software environment of an experiment (environment.json).

Captures the LOAD GENERATOR host (the machine running this script and Locust), the cluster nodes,
component versions (Kubernetes, Helm charts, container images) and whether the load generator and
the cluster appear to share a host. Called automatically by the test harness; can also be run alone:

    python scripts/capture_environment.py results/exp3_calibrated/environment.json
"""
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse


def _run(*cmd, timeout=30):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _json(*cmd):
    out = _run(*cmd)
    try:
        return json.loads(out) if out else None
    except ValueError:
        return None


def _cpu_model():
    try:
        for line in open("/proc/cpuinfo"):
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _mem_gib():
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal"):
                return round(int(line.split()[1]) / 1024 / 1024, 1)
    except OSError:
        pass
    return None


def _governor():
    p = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    return p.read_text().strip() if p.exists() else None


def _same_host(url):
    """Heuristic: does the route to the target go over a local/loopback/docker interface?"""
    host = urlparse(url).hostname if url else None
    if not host:
        return None
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    route = _run("ip", "route", "get", host)
    if not route:
        return None
    return bool(re.search(r"dev (lo|docker0|br-\S+|virbr\S+)", route))


def _service_url():
    if os.environ.get("URL"):
        return os.environ["URL"]
    ip = _run("minikube", "ip")
    return f"http://{ip}:30080" if ip else None


def collect():
    url = _service_url()
    nodes = _json("kubectl", "get", "nodes", "-o", "json") or {"items": []}
    node_info = []
    for n in nodes["items"]:
        ni, st = n["status"]["nodeInfo"], n["status"]
        node_info.append({
            "name": n["metadata"]["name"],
            "roles": [k.split("/")[-1] for k in n["metadata"].get("labels", {}) if k.startswith("node-role.kubernetes.io/")],
            "kubelet": ni["kubeletVersion"], "os_image": ni["osImage"], "kernel": ni["kernelVersion"],
            "container_runtime": ni["containerRuntimeVersion"],
            "capacity": st.get("capacity"), "allocatable": st.get("allocatable"),
        })
    images = {}
    for kind in ("deployments", "statefulsets", "daemonsets"):
        data = _json("kubectl", "get", kind, "-A", "-o", "json") or {"items": []}
        for it in data["items"]:
            name = it["metadata"]["name"]
            if re.search(r"keda|metrics-server|prometheus|adapter|ml-inference", name):
                imgs = [c["image"] for c in it["spec"]["template"]["spec"]["containers"]]
                images[f"{it['metadata']['namespace']}/{name}"] = imgs
    helm = _json("helm", "list", "-A", "-o", "json") or []
    app = _json("kubectl", "get", "deployment", "ml-inference", "-o", "json")
    app_spec = None
    if app:
        c = app["spec"]["template"]["spec"]["containers"][0]
        app_spec = {"image": c["image"], "resources": c.get("resources"), "env": c.get("env"),
                    "lifecycle": c.get("lifecycle"),
                    "terminationGracePeriodSeconds": app["spec"]["template"]["spec"].get("terminationGracePeriodSeconds")}
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "load_generator_host": {
            "hostname": socket.gethostname(), "os": platform.platform(), "kernel": platform.release(),
            "cpu_model": _cpu_model(), "logical_cores": os.cpu_count(), "memory_gib": _mem_gib(),
            "cpu_governor": _governor(), "python": platform.python_version(),
            "locust": _run(sys.executable, "-m", "locust", "--version"),
        },
        "target_url": url,
        "load_generator_shares_host_with_cluster": _same_host(url),
        "operator_note": os.environ.get("ENV_NOTE", ""),
        "cluster": {
            "kubectl_client": _run("kubectl", "version", "--client"),
            "server_version": (_json("kubectl", "version", "-o", "json") or {}).get("serverVersion"),
            "context": _run("kubectl", "config", "current-context"),
            "node_count": len(node_info), "nodes": node_info,
            "provisioner": {k: v for k, v in {
                "minikube": _run("minikube", "version", "--short"), "kind": _run("kind", "version"),
                "docker": _run("docker", "version", "--format", "{{.Server.Version}}"),
                "k3s": _run("k3s", "--version")}.items() if v},
        },
        "helm_releases": [{"name": h["name"], "namespace": h["namespace"], "chart": h["chart"],
                           "app_version": h.get("app_version")} for h in helm],
        "component_images": images,
        "application_deployment": app_spec,
    }


def write(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = collect()
    path.write_text(json.dumps(data, indent=2))
    if data.get("load_generator_shares_host_with_cluster"):
        print("  WARNING: the load generator appears to run on the same host as the cluster")
    return data


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "environment.json"
    d = write(out)
    print(json.dumps({k: d[k] for k in ("load_generator_host", "target_url", "load_generator_shares_host_with_cluster")}, indent=2))
    print("nodes:", [(n["name"], n["capacity"]["cpu"], n["capacity"]["memory"]) for n in d["cluster"]["nodes"]])
