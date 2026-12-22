"""Build and smoke-test the deployment image locally; never deploys to Render."""

import datetime
import json
import os
import pathlib
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "evidence" / "container"
IMAGE = "llmclient-stateless-mcp:guide"


def run(*args, **kwargs):
    return subprocess.run(args, text=True, check=True, **kwargs)


def exchange(url, *, headers=None, body=None):
    request = urllib.request.Request(
        url, data=None if body is None else json.dumps(body).encode(), headers=headers or {},
    )
    try:
        response = urllib.request.urlopen(request, timeout=10)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        raw = response.read().decode()
        try:
            result = json.loads(raw)
        except json.JSONDecodeError:
            result = raw
        return {"status": response.status, "headers": dict(response.headers), "body": result}


def case(render_simulation=False):
    token, state_key = secrets.token_urlsafe(32), secrets.token_hex(32)
    with socket.socket() as socket_probe:
        socket_probe.bind(("127.0.0.1", 0))
        port = socket_probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "MCP_DEMO_TOKEN": token, "MCP_STATE_KEY": state_key}
    args = ["docker", "run", "--detach", "--rm", "-p", f"127.0.0.1:{port}:8000",
            "-e", "MCP_DEMO_TOKEN", "-e", "MCP_STATE_KEY", "-e", "INSTANCE_ID=container-smoke"]
    host = f"127.0.0.1:{port}"
    if render_simulation:
        host = "llmclient-local-render-simulation.onrender.com"
        args += ["-e", f"RENDER_EXTERNAL_HOSTNAME={host}", "-e", f"RENDER_EXTERNAL_URL=https://{host}"]
    else:
        args += ["-e", f"PUBLIC_MCP_URL={url}/mcp"]
    args += [IMAGE]
    container = run(*args, env=env, stdout=subprocess.PIPE).stdout.strip()
    record = {"case": "render-environment-simulation" if render_simulation else "local-container",
              "remote_deployed": False, "render_simulation": render_simulation}
    try:
        health = None
        for _ in range(100):
            try:
                health = exchange(url + "/healthz", headers={"Host": host})
                if health["status"] == 200:
                    break
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                pass
            time.sleep(0.1)
        assert health is not None and health["status"] == 200, health
        record["health"] = health
        headers = {
            "Host": host,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2026-07-28",
            "Mcp-Method": "tools/call",
            "Mcp-Name": "lookup_service",
        }
        body = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {
                "name": "lookup_service", "arguments": {"service": "payments"},
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientInfo": {"name": "container-smoke", "version": "1.0.0"},
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        cold = exchange(url + "/mcp", headers=headers, body=body)
        assert cold["status"] == 200, cold
        assert cold["body"]["result"]["structuredContent"]["status"] == "degraded", cold
        assert not any(key.lower() == "mcp-session-id" for key in cold["headers"]), cold
        record["first_mcp_request"] = {
            "preceding_mcp_requests": 0, "headers": {**headers, "Authorization": "Bearer [REDACTED]"},
            "body": body, "response": cold,
        }
        no_auth = {key: value for key, value in headers.items() if key != "Authorization"}
        missing = exchange(url + "/mcp", headers=no_auth, body=body)
        assert missing["status"] == 401, missing
        record["missing_auth"] = missing
        if render_simulation:
            challenge = next(value for key, value in missing["headers"].items() if key.lower() == "www-authenticate")
            assert f"https://{host}/" in challenge, challenge
            bad_host = exchange(url + "/mcp", headers={**headers, "Host": "unapproved.example"}, body=body)
            assert bad_host["status"] == 421, bad_host
            record["unapproved_host"] = bad_host
        runtime = run("docker", "exec", container, "python", "-c",
                      "import importlib.metadata,json,os,platform; print(json.dumps({'python':platform.python_version(), 'mcp':importlib.metadata.version('mcp'), 'uvicorn':importlib.metadata.version('uvicorn'), 'starlette':importlib.metadata.version('starlette'), 'uid':os.getuid(), 'architecture':platform.machine()}))",
                      stdout=subprocess.PIPE).stdout
        record["runtime"] = json.loads(runtime)
        assert record["runtime"]["mcp"] == "2.4.0"
        assert record["runtime"]["uid"] == 10001
        record["passed"] = True
        return record
    finally:
        logs = subprocess.run(["docker", "logs", container], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout
        label = "render-environment-simulation" if render_simulation else "local-container"
        (OUT / f"{label}.log").write_text(logs.replace(token, "[REDACTED]").replace(state_key, "[REDACTED]"))
        subprocess.run(["docker", "stop", "--time", "5", container], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "build.log").open("w") as log:
        run("docker", "build", "--progress", "plain", "-t", IMAGE, str(ROOT), stdout=log, stderr=subprocess.STDOUT)
    image = json.loads(run("docker", "image", "inspect", IMAGE, "--format", "{{json .}}", stdout=subprocess.PIPE).stdout)
    records = [case(), case(render_simulation=True)]
    summary = {"checked_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
               "image_id": image["Id"], "base_image": "python:3.13.14-slim-bookworm@sha256:67a1e1f215ccda113cfc024e8639049257e88f273898f595b61476d128d387e8",
               "container_architecture": image["Architecture"], "remote_deployed": False,
               "tests": records, "passed": all(record["passed"] for record in records)}
    (OUT / "smoke-results.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"passed": summary["passed"], "image_id": summary["image_id"],
                      "cases": [record["case"] for record in records], "remote_deployed": False}, indent=2))


if __name__ == "__main__":
    main()
