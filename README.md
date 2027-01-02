# Stateless MCP server: Python and TypeScript

Working examples for [How to Build an MCP Server on the Stateless 2026 Spec](https://llmclient.dev/build-an-mcp-server/).

The main Python example moves from one local tool to authenticated Streamable HTTP, two local workers, explicit application-state handles and an input-required retry. The TypeScript twin implements the same four tools over stdio and HTTP, with shared saved records and input retries checked across separate workers. Both use the `2026-07-28` protocol and retain an explicitly tested legacy path.

The service data is a fixture: `payments` and `search` in staging or production. Runbook URLs use `example.com`. No production service is queried or changed.

## Start here

```sh
git clone https://github.com/manveer/llmclient-stateless-mcp-server.git
cd llmclient-stateless-mcp-server/python
```

- [Python setup, local tool, HTTP, client and two-worker checks](python/README.md)
- [Elicitation: selection, confirmation, URL mode and protected retries](python/elicitation/README.md)
- [MCP security checklist, tool snapshots and offline comparison](security/README.md)
- [TypeScript setup and HTTP/client checks](typescript/README.md)
- [Container and Render deployment configuration](DEPLOYMENT.md)

Python requires 3.11 or later. The local Python checks used CPython 3.11.3 and official `mcp[cli]==2.4.0`. The container checks used Python 3.13.14 with the same MCP release. The TypeScript example requires Node 22.13 or later for built-in SQLite; its checks used Node 26.7.0 and server/client packages 2.6.0. Inspector checks used Node 26.12.1 and Inspector 2.20.0. Dependencies are pinned in the supplied lock files.

Run child README commands from their respective `python/` or `typescript/` directory. Docker commands run from the repository root. Container checks require a running Docker engine. Inspector 2.20.0 requires a patched Node release: `^22.23.4`, `^24.22.1` or `>=26.12.1`.

## What was verified

| Check | Recorded result |
| --- | --- |
| Python local stdio | Schema listing and tool execution passed. |
| Python cold HTTP | First POST was `tools/call`; no initialization request or session header. |
| Python round-robin | Four requests alternated B, A, B, A. |
| Explicit application state | Worker B saved a handle; worker A read the record; another user was refused. |
| Missing input | Worker A returned `input_required`; worker B completed the retry with shared retry-key configuration. |
| Older clients | Plain `2025-11-25` calls passed on the same endpoint. Legacy interactive calls passed with legacy sessions enabled. |
| MCP Inspector | Modern-era `tools/list` and `tools/call` passed through the two-worker proxy. |
| TypeScript | Cold HTTP, schemas, validation, modern/legacy SDK clients, stdio, authentication and Host/Origin checks passed; separate workers shared saved records and completed an input retry. |
| Container | Non-root startup, readiness, cold authenticated call, missing-auth rejection and Render hostname simulation passed locally. |

See [Python captures](evidence/python/summary.json), [TypeScript checks](evidence/typescript/wire-and-client-checks.json), [TypeScript cross-worker captures](evidence/typescript/cross-worker-state-and-input.json), [Inspector output](evidence/inspector/) and [container results](evidence/container/smoke-results.json). Captures omit or redact generated credentials. These are correctness checks, not performance or security benchmarks.

## Boundaries

Python v2 selects the July HTTP handler automatically from the request version. `stateless_http=True` applies to the legacy path; it is not a July enable switch. The TypeScript companion explicitly uses `createMcpHandler` for the modern path.

The local round-robin proxy handles bounded JSON responses for this reproduction. It is not a production streaming proxy. Both workers share a SQLite file locally. Separate hosts need a shared application datastore. Input retries across workers also need shared SDK retry-protection keys. Python also tests interactive legacy calls with sessions enabled; the TypeScript twin serves ordinary legacy calls and records the interactive error from its stateless legacy fallback.

The bearer verifier is a private-development fixture, not OAuth sign-in. Replace it with a verifier for the intended issuer, audience and scopes before giving other users access. Do not commit tokens, retry keys, environment files or databases.

The Render Blueprint selects one free demonstration instance. Container testing was completed locally. Free-tier storage is ephemeral and the instance sleeps when idle. The hosting notes distinguish this from the two-worker local proof.
