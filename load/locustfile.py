import json
import os
from pathlib import Path

from locust import HttpUser, task, constant, constant_throughput


PAYLOAD = json.loads(
    (Path(__file__).parent / "payload.json").read_text()
)

# Requests per second sent by ONE simulated user.
#   1 (default): each user sends at most 1 request/sec, so users ~= offered requests/sec.
#                This gives controlled load levels (a "light" baseline really is light).
#   0          : no think time. Every user sends back-to-back and keeps a pod's CPU
#                saturated (the saturation mode used in experiment 1).
USER_RPS = float(os.getenv("USER_RPS", "1"))


class InferenceUser(HttpUser):
    wait_time = constant_throughput(USER_RPS) if USER_RPS > 0 else constant(0)

    @task
    def predict(self):
        # Connection: close makes every request open a new connection, so Kubernetes
        # spreads requests across pods instead of pinning a client to one pod.
        self.client.post(
            "/predict",
            json=PAYLOAD,
            headers={"Connection": "close"},
            name="/predict"
        )
