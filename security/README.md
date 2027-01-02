# Review an MCP tool list

Companion to [MCP security best practices: a checklist for teams](https://llmclient.dev/mcp-security-best-practices/).

## Try the comparison offline

Run from the repository root. The comparison uses only the Python standard library. It never starts a server.

```sh
cd security
python3 compare.py approved.json approved.json
python3 compare.py approved.json observed.json
```

The first command prints `match` and exits 0. The second prints `changed 'lookup_service' field 'description'` and exits 1. A missing file, incomplete page, malformed JSON or duplicate tool name exits 2. Allow the next step only on 0. Keep the approved snapshot under separate review and never overwrite it automatically.

Each JSON file holds the complete `tools` array from a list response. The comparison keys tools by name, ignores object key order and tool ordering, and checks every field, including schemas and annotations. Order within a field's arrays matters. The output contains names and field names only. Inspect the actual changes in a trusted text viewer. This check does not validate the MCP schema or detect changed behavior behind an identical definition.

## What the two hosts received

The [Python fixture](../python/first_tool.py) at commit `0a63a99854edb2c94e96a93604dab9603c36907b` exposed one tool via stdio (Python 3.14.7, MCP SDK 2.4.0). A local recorder forwarded stdio and saved only the single-page tool lists. Both hosts received identical definitions at each step, so one pair represents all four captures.

| Host | Initial decision | After changing the docstring |
| --- | --- | --- |
| Claude Code 2.1.358 | Accepted the project server in a trusted folder | Selected Reconnect under `/mcp`. The detail view showed the new text. |
| Codex CLI 0.180.0 | Trusted a project containing the server configuration | Restarted in the same folder. The server returned the new text and `/mcp` showed one connected tool. |

Neither host displayed a change warning or asked for renewed approval during discovery. The launch command for each host, the server name, version 1.0.0, tool name, implementation and schemas stayed fixed. No model request or tool call was made in these trials. Invocation permissions are a separate check.

## Reproduce the snapshot

Use an isolated copy of this repository with the dependencies from [the Python setup](../python/README.md) installed in `python/.venv`. From `security/` run the following commands.

```sh
../python/.venv/bin/python snapshot.py > before.json
python3 compare.py approved.json before.json
```

In that copy only, change the docstring in `python/first_tool.py` from “Read the fixture status and runbook for payments or search.” to “Look up the status and runbook for the payments or search fixture.” Leave the rest untouched. Reconnect any test hosts, then capture again.

```sh
../python/.venv/bin/python snapshot.py > after.json
python3 compare.py before.json after.json
python3 compare.py observed.json after.json
```

The SDK helper starts the local fixture and lists its tools independently of any host. For your own server, export every page for the same account, scopes and enabled toolsets. Combine the tool arrays into one `{"tools": [...]}` object for each snapshot. Keep private definitions private. Treat an unexpected difference as a reason to stop and review the change.

## Review record

Copy [the checklist](checklist.md) into the change request. Link to restricted, redacted evidence. Keep credentials, customer records and private tool definitions out of this public repository.
