"""Keep two local workers and a round-robin proxy running for Inspector checks.

Ctrl-C stops the three children. Credentials are generated for this run and
written with owner-only permissions outside the source/evidence directories.
"""

import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import time

import httpx2

HERE = Path(__file__).resolve().parent
runtime_directory = tempfile.TemporaryDirectory(prefix="llmclient-stateless-")
runtime_path = Path(runtime_directory.name)
RUNTIME = runtime_path / "runtime.env"
environment = {
    "MCP_DEMO_TOKEN": secrets.token_urlsafe(32),
    "MCP_STATE_KEY": secrets.token_hex(32),
    "PUBLIC_MCP_URL": "http://127.0.0.1:18000/mcp",
    "MCP_URL": "http://127.0.0.1:18000/mcp",
    "CHECK_DB": str(runtime_path / "checks.sqlite3"),
}
descriptor = os.open(RUNTIME, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
os.fchmod(descriptor, 0o600)
with os.fdopen(descriptor, "w") as output:
    output.write("\n".join(f"{name}={value}" for name, value in environment.items()) + "\n")

processes = []
logs = []


def stop(signum=None, frame=None):
    raise KeyboardInterrupt


signal.signal(signal.SIGTERM, stop)

try:
    for port, instance in ((18011, "a"), (18012, "b")):
        log = (runtime_path / f"worker-{instance}.log").open("w")
        logs.append(log)
        processes.append(subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=HERE, env=os.environ | environment | {"INSTANCE_ID": instance}, stdout=log, stderr=log,
        ))
        for _ in range(100):
            try:
                if httpx2.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
                    break
            except httpx2.RequestError:
                time.sleep(0.05)
        else:
            raise RuntimeError(f"Worker {instance} failed to start")
    processes.append(subprocess.Popen([sys.executable, "round_robin.py"], cwd=HERE, env=os.environ | environment))
    print(f"MCP endpoint: {environment['MCP_URL']}", flush=True)
    print(f"Private local environment file: {RUNTIME}", flush=True)
    while all(process.poll() is None for process in processes):
        time.sleep(1)
except KeyboardInterrupt:
    pass
finally:
    for process in reversed(processes):
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    for log in logs:
        log.close()
    runtime_directory.cleanup()
