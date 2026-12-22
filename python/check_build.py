"""Functional verification and sanitized evidence; no model, no external services."""

import asyncio
import importlib.metadata
import itertools
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

import httpx2
from mcp import Client, StdioServerParameters
from mcp.client import ClientRequestContext
from mcp.types import ElicitRequestParams, ElicitResult

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE.parent / "evidence" / "python"
EVIDENCE.mkdir(parents=True, exist_ok=True)
TOKEN = secrets.token_urlsafe(32)
OTHER_TOKEN = secrets.token_urlsafe(32)
ENV = os.environ | {
    "MCP_DEMO_TOKEN": TOKEN,
    "MCP_DEMO_OTHER_TOKEN": OTHER_TOKEN,
    "MCP_STATE_KEY": secrets.token_hex(32),
    "PUBLIC_MCP_URL": "http://127.0.0.1:18000/mcp",
    "CHECK_DB": str(EVIDENCE / "checks.sqlite3"),
}
PROCESSES = []
REQUEST_IDS = itertools.count(1)
CAPABILITIES = {"elicitation": {"form": {}}}
META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": CAPABILITIES,
}
results = {"python": sys.version.split()[0], "mcp": importlib.metadata.version("mcp"), "checks": {}}


def start(arguments, extra):
    name = extra.get("INSTANCE_ID", "proxy")
    log = (EVIDENCE / f"{name}.log").open("w")
    process = subprocess.Popen([sys.executable, *arguments], cwd=HERE, env=ENV | extra, stdout=log, stderr=log)
    PROCESSES.append((process, log))


def wait_ready(port):
    for _ in range(100):
        try:
            if httpx2.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
                return
        except Exception:
            time.sleep(0.05)
    raise RuntimeError(f"Server on {port} did not start")


def post(method="tools/call", params=None, url="http://127.0.0.1:18000/mcp", headers=None, token=TOKEN):
    params = {"name": "lookup_service", "arguments": {"service": "payments"}} if params is None else params
    payload = {"jsonrpc": "2.0", "id": next(REQUEST_IDS), "method": method, "params": {**params, "_meta": META}}
    request_headers = {
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method,
    }
    if "name" in params:
        request_headers["Mcp-Name"] = params["name"]
    if token is not None:
        request_headers["Authorization"] = f"Bearer {token}"
    request_headers.update(headers or {})
    response = httpx2.post(url, json=payload, headers=request_headers, timeout=20)
    return payload, response


def record(name, payload, response):
    data = {
        "request": {"method": "POST", "headers": {
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": payload["method"],
            **({"Mcp-Name": payload["params"]["name"]} if "name" in payload["params"] else {}),
            "Authorization": "Bearer <redacted>",
        }, "body": payload},
        "response": {"status": response.status_code, "headers": dict(response.headers), "body": response.json()},
    }
    # requestState is an opaque, short-lived SDK token, not an auth credential.
    (EVIDENCE / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


class BearerAuth(httpx2.Auth):
    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {TOKEN}"
        yield request


async def answer(context: ClientRequestContext, params: ElicitRequestParams) -> ElicitResult:
    return ElicitResult(action="accept", content={"environment": "staging"})


async def sdk_checks():
    async with Client(StdioServerParameters(command=sys.executable, args=[str(HERE / "first_tool.py")])) as client:
        tools = await client.list_tools()
        result = await client.call_tool("lookup_service", {"service": "payments"})
        assert result.structured_content["status"] == "degraded"
        results["checks"]["stdio"] = {"protocol_version": client.protocol_version, "tool_schema": tools.tools[0].model_dump(by_alias=True, exclude_none=True), "result": result.structured_content}
    async with Client("http://127.0.0.1:18011/mcp", auth=BearerAuth(), elicitation_callback=answer) as client:
        result = await client.call_tool("lookup_with_input", {"service": "payments"})
        assert result.structured_content["environment"] == "staging"
        results["checks"]["modern_sdk_client"] = {"protocol_version": client.protocol_version, "result": result.structured_content}
    async with Client("http://127.0.0.1:18013/mcp", mode="legacy", auth=BearerAuth(), elicitation_callback=answer) as client:
        result = await client.call_tool("lookup_with_input", {"service": "payments"})
        assert client.protocol_version == "2025-11-25"
        assert result.structured_content["environment"] == "staging"
        results["checks"]["legacy_sessionful_input"] = {"protocol_version": client.protocol_version, "result": result.structured_content}
    async with Client("http://127.0.0.1:18011/mcp", mode="legacy", auth=BearerAuth(), elicitation_callback=answer) as client:
        ordinary = await client.call_tool("lookup_service", {"service": "search"})
        assert ordinary.structured_content["status"] == "operational"
        try:
            await client.call_tool("lookup_with_input", {"service": "payments"})
        except Exception as exc:
            results["checks"]["legacy_stateless_input_error"] = {"class": type(exc).__name__, "message": str(exc)}
        else:
            raise AssertionError("Legacy stateless input should need an unavailable back-channel")
        results["checks"]["legacy_stateless_plain_call"] = {"protocol_version": client.protocol_version, "result": ordinary.structured_content}


try:
    for port, instance in ((18011, "a"), (18012, "b")):
        start(["-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(port)], {"INSTANCE_ID": instance})
        wait_ready(port)
    start(["-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", "18013"], {"INSTANCE_ID": "legacy", "LEGACY_STATELESS": "0", "JSON_RESPONSE": "0"})
    wait_ready(18013)
    start(["round_robin.py"], {})
    time.sleep(0.2)
    payload, response = post()
    assert response.status_code == 200, response.text
    assert "mcp-session-id" not in response.headers
    assert response.json()["result"]["structuredContent"]["status"] == "degraded"
    record("cold-call", payload, response)
    results["checks"]["cold_call"] = {"status": 200, "no_initialize": True, "no_session_header": True}
    alternating = []
    for _ in range(4):
        payload, response = post()
        assert response.status_code == 200
        alternating.append(response.headers["x-instance-id"])
    assert alternating == ["b", "a", "b", "a"], alternating
    results["checks"]["round_robin"] = alternating
    payload, saved = post(params={"name": "save_check", "arguments": {"service": "payments"}})
    check_id = saved.json()["result"]["structuredContent"]["check_id"]
    record("save-check", payload, saved)
    payload, loaded = post(params={"name": "get_check", "arguments": {"check_id": check_id}})
    assert loaded.headers["x-instance-id"] != saved.headers["x-instance-id"]
    assert loaded.json()["result"]["structuredContent"]["status"] == "degraded"
    record("load-check-other-instance", payload, loaded)
    results["checks"]["shared_handle"] = {"saved_by": saved.headers["x-instance-id"], "loaded_by": loaded.headers["x-instance-id"]}
    payload, denied = post(params={"name": "get_check", "arguments": {"check_id": check_id}}, token=OTHER_TOKEN)
    assert denied.json()["result"]["isError"] is True
    record("wrong-owner", payload, denied)
    results["checks"]["owner_enforced"] = True
    payload, question = post(params={"name": "lookup_with_input", "arguments": {"service": "payments"}})
    first = question.json()["result"]
    assert first["resultType"] == "input_required", first
    record("input-required", payload, question)
    responses = {key: {"action": "accept", "content": {"environment": "staging"}} for key in first["inputRequests"]}
    payload, retry = post(params={"name": "lookup_with_input", "arguments": {"service": "payments"}, "inputResponses": responses, "requestState": first["requestState"]})
    assert retry.headers["x-instance-id"] != question.headers["x-instance-id"]
    assert retry.json()["result"]["structuredContent"]["environment"] == "staging", retry.text
    record("input-retry-other-instance", payload, retry)
    results["checks"]["input_retry"] = {"asked_by": question.headers["x-instance-id"], "answered_by": retry.headers["x-instance-id"], "environment": "staging"}
    for name, kwargs in {
        "missing-auth": {"token": None},
        "mismatched-method": {"headers": {"Mcp-Method": "tools/list"}},
        "missing-argument": {"params": {"name": "lookup_service", "arguments": {}}},
        "unknown-service": {"params": {"name": "lookup_service", "arguments": {"service": "unknown"}}},
    }.items():
        payload, response = post(**kwargs)
        record(name, payload, response)
        results["checks"][name] = {"status": response.status_code, "body": response.json()}
    asyncio.run(sdk_checks())
    (EVIDENCE / "summary.json").write_text(json.dumps(results, indent=2) + "\n")
    for path in EVIDENCE.glob("*.json"):
        captured = path.read_text()
        assert all(secret not in captured for secret in (TOKEN, OTHER_TOKEN, ENV["MCP_STATE_KEY"])), path.name
    print(json.dumps(results, indent=2))
finally:
    for process, log in reversed(PROCESSES):
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        log.close()
    (EVIDENCE / "checks.sqlite3").unlink(missing_ok=True)
