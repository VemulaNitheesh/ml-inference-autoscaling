import json
import os
from pathlib import Path

from locust import HttpUser, task, constant, constant_throughput


PAYLOAD = json.loads(
    (Path(__file__).parent / "payload.json").read_text()
)

# Requests per second sent by ONE simulated user.
#   1 (default): each user sends at most 1 request/sec, so users ~= offered requests/sec.
#   0          : no think time. Every user sends back-to-back and keeps a pod's CPU busy
#                (saturation mode, LOAD_MODEL=saturation in the test harness).
USER_RPS = float(os.getenv("USER_RPS", "1"))

# Client timeouts (connect, read) in seconds. Without them a request sent to a pod that is
# being removed can hang for minutes and distort the latency tail; with them it is recorded
# as a failure after at most CONNECT_TIMEOUT + READ_TIMEOUT seconds.
CONNECT_TIMEOUT = float(os.getenv("CONNECT_TIMEOUT_S", "5"))
READ_TIMEOUT = float(os.getenv("READ_TIMEOUT_S", "30"))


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
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            name="/predict"
        )
