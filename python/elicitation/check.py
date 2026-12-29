"""Reproduce finite HTTP MRTR checks on two workers; no model or external service."""
from __future__ import annotations
import concurrent.futures
import hashlib
import importlib.metadata
import itertools
import json
import os
from pathlib import Path
import platform
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx2

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE.parents[1] / "evidence" / "elicitation"
EVIDENCE.mkdir(parents=True, exist_ok=True)
BASE = "http://127.0.0.1:18100"
IDS = itertools.count(1)
CAPS = {"elicitation": {"form": {}, "url": {}}}
CHECKS = {}
PROCESSES = []
SECRETS = {k: secrets.token_urlsafe(32) for k in ["MCP_ALICE_TOKEN", "MCP_BOB_TOKEN", "BROWSER_ALICE_PASSWORD", "BROWSER_BOB_PASSWORD", "PROVIDER_ALICE_PASSWORD", "PROVIDER_BOB_PASSWORD"]}
ENV = os.environ | SECRETS | {"MCP_STATE_KEY": secrets.token_hex(32), "ELICITATION_BASE": BASE}


def expect(name, condition, detail=""):
    if not condition:
        raise AssertionError(name + ": " + str(detail))
    CHECKS[name] = {"passed": True, "detail": detail}


def start(args, extra, runtime):
    log = (runtime / (extra.get("INSTANCE_ID", "proxy") + ".log")).open("w")
    process = subprocess.Popen([sys.executable, *args], cwd=HERE, env=ENV | extra, stdout=log, stderr=log)
    PROCESSES.append((process, log))


def wait(port):
    for _ in range(100):
        try:
            if httpx2.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
                return
        except Exception:
            time.sleep(.05)
    logs = "\n".join(p.read_text()[-4000:] for p in runtime.glob("*.log"))
    raise RuntimeError(f"Port {port} not ready. {logs}")


def call(args=None, *, name="archive_project", state=None, answer=None, caps=CAPS, who="alice", port=18100, capture=None):
    params = {"name": name, "arguments": {"query": "Atlas"} if args is None else args,
              "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": caps,
                        "io.modelcontextprotocol/clientInfo": {"name": "llmclient-local-test", "version": "1.0.0"}}}
    if state is not None:
        params["requestState"] = state
    if answer is not None:
        params["inputResponses"] = answer
    payload = {"jsonrpc": "2.0", "id": next(IDS), "method": "tools/call", "params": params}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/call", "Mcp-Name": name,
               "Authorization": "Bearer " + SECRETS["MCP_" + who.upper() + "_TOKEN"]}
    response = httpx2.post(f"http://127.0.0.1:{port}/mcp", json=payload, headers=headers, timeout=20)
    body = response.json()
    if capture:
        redacted = headers | {"Authorization": "Bearer <redacted>"}
        (EVIDENCE / f"{capture}.json").write_text(json.dumps({"request": {"method": "POST", "url": BASE + "/mcp", "headers": redacted, "body": payload}, "response": {"status": response.status_code, "headers": dict(response.headers), "body": body}}, indent=2) + "\n")
    return body.get("result", body), response


def selected(**kwargs):
    first, _ = call(**kwargs)
    assert first.get("resultType") == "input_required", first
    second, _ = call(state=first["requestState"], answer={"choose_project": {"action": "accept", "content": {"project_id": "atlas-api"}}}, **kwargs)
    assert second.get("resultType") == "input_required", second
    return first, second


def confirm(second, action="accept", content=None, **kwargs):
    return call(state=second["requestState"], answer={"confirm_archive": {"action": action, **({"content": {"confirm": True} if content is None else content} if action == "accept" else {})}}, **kwargs)


def reset(dbpath):
    with sqlite3.connect(dbpath) as db:
        db.executescript("UPDATE projects SET archived=0,version=1; UPDATE permissions SET can_archive=1; DELETE FROM continuations; DELETE FROM archive_events; DELETE FROM connections; DELETE FROM oauth_states; DELETE FROM provider_codes;")


def count(dbpath):
    with sqlite3.connect(dbpath) as db:
        return db.execute("SELECT count(*) FROM archive_events").fetchone()[0]


def result(body):
    return body.get("structuredContent", {})


def browser(url, who="alice", provider=False):
    key = ("PROVIDER_" if provider else "BROWSER_") + who.upper() + "_PASSWORD"
    return httpx2.get(url, auth=(who, SECRETS[key]), follow_redirects=False, timeout=20)


def url_start(capture=None):
    body, _ = call({}, name="connect_account", capture=capture)
    return body, body["inputRequests"]["connect_account"]["params"]["url"]


with tempfile.TemporaryDirectory(prefix="llmclient-elicitation-") as directory:
    runtime = Path(directory)
    dbpath = runtime / "projects.sqlite3"
    ENV["ELICITATION_DB"] = str(dbpath)
    try:
        for port, worker in [(18111, "A"), (18112, "B"), (18113, "expiry")]:
            extra = {"INSTANCE_ID": worker}
            if worker == "expiry": extra["ELICITATION_TTL"] = "2"
            start(["-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(port)], extra, runtime)
            wait(port)
        start(["proxy.py"], {}, runtime)
        wait(18100)
        # Cold request, selection and explicit confirmation on alternating workers.
        a, ar = call(capture="01-selection-required")
        b, br = call(state=a["requestState"], answer={"choose_project": {"action": "accept", "content": {"project_id": "atlas-api"}}}, capture="02-selection-answer-confirmation-required")
        c, cr = confirm(b, capture="03-confirmed-archive")
        expect("accept_archives_once", result(c).get("status") == "archived" and count(dbpath) == 1)
        expect("cross_worker_no_handshake", [ar.headers.get("x-instance-id"), br.headers.get("x-instance-id"), cr.headers.get("x-instance-id")] == ["B", "A", "B"] or len({ar.headers.get("x-instance-id"), br.headers.get("x-instance-id")}) == 2,
               "Three independent POSTs; no initialize or session header; workers alternate")
        expect("no_session_header", all("mcp-session-id" not in r.headers for r in [ar, br, cr]))
        d, _ = confirm(b, capture="04-duplicate-confirmation")
        expect("duplicate_confirmation_once", result(d).get("duplicate") is True and count(dbpath) == 1)
        reset(dbpath)
        _, b = selected()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(lambda port: confirm(b, port=port)[0], [18111, 18112]))
        expect("concurrent_confirmation_once", count(dbpath) == 1 and all(result(v).get("status") == "archived" for v in values))
        for action in ["decline", "cancel"]:
            for stage in ["selection", "confirmation"]:
                reset(dbpath)
                first, _ = call()
                state = first
                if stage == "confirmation": _, state = selected()
                key = "choose_project" if stage == "selection" else "confirm_archive"
                declined, _ = call(state=state["requestState"], answer={key: {"action": action}})
                late, _ = call(state=state["requestState"], answer={key: {"action": "accept", "content": {"project_id": "atlas-api"} if stage == "selection" else {"confirm": True}}})
                expect(f"{action}_{stage}_closes_late_accept", count(dbpath) == 0 and result(late).get("status") == action)
        reset(dbpath)
        a, b = selected()
        replay, _ = call(state=a["requestState"], answer={"choose_project": {"action": "accept", "content": {"project_id": "atlas-api"}}})
        expect("selection_replay_same_confirmation", replay.get("requestState") == b["requestState"] and count(dbpath) == 0)
        reset(dbpath)
        a, _ = call()
        expect("silence_does_not_archive", count(dbpath) == 0)
        missing, _ = call(state=a["requestState"])
        expect("missing_answer_reasks", missing.get("resultType") == "input_required" and missing["requestState"] == a["requestState"])
        missing_field, _ = call(state=a["requestState"], answer={"choose_project": {"action": "accept", "content": {}}})
        expect("missing_field_reasks", missing_field.get("resultType") == "input_required")
        invalid, _ = call(state=a["requestState"], answer={"choose_project": {"action": "accept", "content": {"project_id": "not-offered"}}})
        expect("invalid_choice_rejected", invalid.get("isError") is True and count(dbpath) == 0)
        forged, _ = call(state=a["requestState"] + "x", answer={"choose_project": {"action": "accept", "content": {"project_id": "atlas-api"}}}, capture="05-tampered-state")
        expect("tampered_state_rejected", forged.get("isError") is True and count(dbpath) == 0)
        malformed, _ = call(state="not-a-state")
        expect("malformed_state_rejected", malformed.get("isError") is True)
        other, _ = call(state=a["requestState"], who="bob")
        expect("other_user_state_rejected", other.get("isError") is True and count(dbpath) == 0)
        changed_args, _ = call({"query": "different"}, state=a["requestState"])
        expect("changed_arguments_rejected", changed_args.get("isError") is True and count(dbpath) == 0)
        wrong_tool, _ = call({}, name="connect_account", state=a["requestState"])
        expect("changed_tool_rejected", wrong_tool.get("isError") is True)
        wrong_kind, response = call(state=a["requestState"], answer={"choose_project": {"roots": []}})
        expect("wrong_result_type_rejected", response.status_code == 200 and wrong_kind.get("isError") is True and count(dbpath) == 0)
        fast, _ = call(port=18113)
        time.sleep(2.1)
        expired, _ = call(port=18113, state=fast["requestState"])
        expect("expired_state_rejected", expired.get("isError") is True and count(dbpath) == 0)
        reset(dbpath)
        _, confirmation = selected()
        empty, _ = confirm(confirmation, content={})
        expect("missing_confirmation_field_reasks", empty.get("resultType") == "input_required" and count(dbpath) == 0)
        wrong_boolean, _ = confirm(confirmation, content={"confirm": "yes"})
        expect("nonboolean_confirmation_rejected", wrong_boolean.get("isError") is True and count(dbpath) == 0)
        false_answer, _ = confirm(confirmation, content={"confirm": False})
        late_true, _ = confirm(confirmation)
        expect("false_confirmation_closes_flow", result(false_answer).get("status") == "not_confirmed" and result(late_true).get("status") == "not_confirmed" and count(dbpath) == 0)
        for changed in ["version", "permission", "archived"]:
            reset(dbpath)
            _, b = selected()
            with sqlite3.connect(dbpath) as db:
                if changed == "permission": db.execute("UPDATE permissions SET can_archive=0 WHERE subject='alice' AND project_id='atlas-api'")
                elif changed == "version": db.execute("UPDATE projects SET version=2 WHERE id='atlas-api'")
                else: db.execute("UPDATE projects SET archived=1 WHERE id='atlas-api'")
            denied, _ = confirm(b)
            expect(f"changed_{changed}_rechecked", denied.get("isError") is True and count(dbpath) == 0)
        reset(dbpath)
        _, confirmation = selected()
        with sqlite3.connect(dbpath) as db:
            db.execute("UPDATE projects SET name='Renamed project' WHERE id='atlas-api'")
        renamed, _ = confirm(confirmation)
        expect("changed_name_rechecked", renamed.get("isError") is True and count(dbpath) == 0)
        with sqlite3.connect(dbpath) as db:
            db.execute("UPDATE projects SET name='Atlas API' WHERE id='atlas-api'")
        reset(dbpath)
        for label, caps in [("none", {}), ("url_only", {"elicitation": {"url": {}}})]:
            body, _ = call(caps=caps, capture="06-no-form-fallback" if label == "none" else None)
            expect(label + "_form_not_requested", body.get("isError") is True and "project_id" in str(body) and "confirm" in str(body))
        body, _ = call(caps={"elicitation": {}})
        expect("empty_elicitation_means_form", body.get("resultType") == "input_required" and body["inputRequests"]["choose_project"]["params"]["mode"] == "form")
        body, _ = call(caps={"elicitation": {"form": {}}})
        expect("form_only_client_gets_form", body.get("resultType") == "input_required" and body["inputRequests"]["choose_project"]["params"]["mode"] == "form")
        a, _ = call()
        body, _ = call(state=a["requestState"], caps={})
        expect("capabilities_rechecked_each_retry", body.get("isError") is True)
        for label, caps in [("none", {}), ("form", {"elicitation": {"form": {}}}), ("empty", {"elicitation": {}})]:
            body, _ = call({}, name="connect_account", caps=caps)
            expect(label + "_url_not_requested", body.get("isError") is True)
        reset(dbpath)
        args = {"query": "Atlas", "project_id": "atlas-api", "confirm": True}
        first, _ = call(args, caps={})
        expect("explicit_fallback_still_previews", result(first).get("status") == "confirmation_required" and count(dbpath) == 0)
        final, _ = call(args, caps={}, state=result(first)["requestState"])
        expect("explicit_fallback_retry_archives", result(final).get("status") == "archived" and count(dbpath) == 1)
        # Local browser-auth/provider-code fixture, no real SaaS account or browser UI.
        reset(dbpath)
        u, url = url_start(capture="07-url-required")
        early, _ = call({}, name="connect_account", state=u["requestState"], answer={"connect_account": {"action": "accept"}}, capture="08-url-accept-not-complete")
        expect("url_accept_not_completion", early.get("resultType") == "input_required")
        expect("url_contains_no_identity", "alice" not in url and "requestState" not in url and "flow=" in url)
        noauth = httpx2.get(url, follow_redirects=False)
        expect("browser_independent_auth_required", noauth.status_code == 401)
        bob = browser(url, "bob")
        expect("wrong_browser_identity_rejected", bob.status_code == 403)
        start_response = browser(url)
        provider_url = start_response.headers["location"]
        expect("provider_login_required", httpx2.get(provider_url, follow_redirects=False).status_code == 401)
        provider = browser(provider_url, provider=True)
        callback_url = provider.headers["location"]
        forged_callback = browser(callback_url, "bob")
        expect("callback_wrong_browser_rejected", forged_callback.status_code == 403)
        parsed = urlparse(callback_url)
        values = parse_qs(parsed.query)
        forged_values = {k: v[0] for k, v in values.items()} | {"code": "forged-code"}
        forged_url = urlunparse(parsed._replace(query=urlencode(forged_values)))
        expect("forged_provider_code_rejected", browser(forged_url).status_code == 403)
        callback = browser(callback_url)
        expect("same_user_callback_completes", callback.status_code == 200)
        repeated = browser(callback_url)
        expect("callback_replay_rejected", repeated.status_code == 403)
        finished, _ = call({}, name="connect_account", state=u["requestState"], answer={"connect_account": {"action": "accept"}}, capture="09-url-completion-verified")
        expect("url_server_verifies_completion", result(finished).get("status") == "connected")
        late_decline, _ = call({}, name="connect_account", state=u["requestState"], answer={"connect_account": {"action": "decline"}})
        expect("late_url_decline_reports_existing_connection", result(late_decline).get("status") == "connected")
        reset(dbpath)
        u, url = url_start()
        purl = browser(url).headers["location"]
        curl = browser(purl, provider=True).headers["location"]
        cancelled, _ = call({}, name="connect_account", state=u["requestState"], answer={"connect_account": {"action": "cancel"}})
        expect("cancelled_url_callback_rejected", browser(curl).status_code == 403)
        late, _ = call({}, name="connect_account", state=u["requestState"], answer={"connect_account": {"action": "accept"}})
        expect("cancelled_url_retry_stays_closed", result(late).get("status") == "cancelled")
        expect("cancelled_url_start_rejected", browser(url).status_code == 403)
        reset(dbpath)
        u, url = url_start()
        purl = browser(url).headers["location"]
        wrong_provider_callback = browser(purl, "bob", provider=True).headers["location"]
        expect("wrong_provider_identity_rejected", browser(wrong_provider_callback).status_code == 403)
        reset(dbpath)
        u, url = url_start()
        purl = browser(url).headers["location"]
        parsed = urlparse(purl)
        values = {k: v[0] for k, v in parse_qs(parsed.query).items()} | {"code_challenge": "wrong-challenge"}
        changed_url = urlunparse(parsed._replace(query=urlencode(values)))
        mismatched_code = browser(changed_url, provider=True).headers["location"]
        expect("pkce_mismatch_rejected", browser(mismatched_code).status_code == 403)
        published_capture_text = "\n".join(path.read_text() for path in EVIDENCE.glob("[0-9]*.json"))
        expect("credentials_and_key_absent_from_captures", all(value not in published_capture_text for value in [*SECRETS.values(), ENV["MCP_STATE_KEY"]]))
        summary = {"captured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "python": platform.python_version(), "mcp": importlib.metadata.version("mcp"), "protocol": "2026-07-28", "passed": len(CHECKS), "failed": 0, "checks": CHECKS,
                   "scope": "Loopback fixture, two workers, shared SQLite, synthetic projects and accounts; no LLM, third-party SaaS, product client UI, browser UI automation, remote deployment or performance benchmark.",
                   "url_fixture_boundary": "Separate HTTP Basic credentials authenticate application browser and local provider identities. Provider code, redirect URI, PKCE challenge, state and expiry are verified locally in one SQLite transaction; no actual external HTTPS token exchange or production OAuth implementation.",
                   "approval_boundary": "Client accept and explicit confirm are reported intent, not proof a human reviewed a trusted UI. HMAC authenticates continuation state only. At-most-once fixture write covers this shared SQLite database, not arbitrary external API side effects."}
        summary["source_sha256"] = {str(path.relative_to(HERE.parents[1])): hashlib.sha256(path.read_bytes()).hexdigest() for path in [HERE / "server.py", HERE / "proxy.py", HERE / "check.py"]}
        (EVIDENCE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        cases = "# Elicitation verification cases\n\n" + summary["scope"] + "\n\n| Case | Result |\n| --- | --- |\n" + "".join(f"| {name} | PASS |\n" for name in CHECKS)
        (EVIDENCE / "cases.md").write_text(cases)
        print(json.dumps({"passed": len(CHECKS), "failed": 0, "python": summary["python"], "mcp": summary["mcp"], "evidence": str(EVIDENCE)}, indent=2))
    finally:
        for process, log in reversed(PROCESSES):
            process.terminate()
            try: process.wait(timeout=5)
            except subprocess.TimeoutExpired: process.kill(); process.wait()
            log.close()
