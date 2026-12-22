# TypeScript twin: a stateless MCP service catalogue

This TypeScript companion implements the Python guide's four operations:
`lookup_service`, `save_check`, `get_check`, and `lookup_with_input`. It serves
stdio and stateless HTTP, stores explicit handles in SQLite, enforces record
ownership, and uses the SDK's input-required/retry mechanism. The service records
are fixtures; no production systems or model APIs are called.

## Versions

Pinned direct dependencies:

- `@modelcontextprotocol/server` 2.6.0
- `@modelcontextprotocol/client` 2.6.0
- `@modelcontextprotocol/node` 2.1.3
- `zod` 4.6.7
- `typescript` 7.1.2
- `@types/node` 26.0.0

The SDK requires Node.js 20 or newer, but this example requires **Node.js
22.13 or newer** for built-in `node:sqlite`. The recorded checks ran on Node.js
v26.7.0. Older supported releases may print an experimental SQLite warning.
`package-lock.json` pins transitive dependencies. Install without lifecycle scripts:

```sh
npm ci --ignore-scripts
npm run build
```

## Start locally over stdio

```sh
node dist/server.js
```

The default writes MCP messages only to stdout. A client starts the process and
keeps stdin open until the responses arrive. The companion client lists the
schema and calls the tool:

```sh
npm run client
```

`serveStdio(() => buildServer())` opts into modern serving while also accepting older
clients. A plain `server.connect(new StdioServerTransport())` does not make that
change automatically in TypeScript v2.

## Serve HTTP

Start the private local launcher from `typescript/`:

```sh
npm run start:local
```

It creates a private temporary directory, generates the fixture bearer and SDK
retry key, and starts one worker at `http://127.0.0.1:8000/mcp`. It prints the path
to an owner-only environment file. In a second terminal, enter `typescript/` and
load the exact printed path:

```sh
set -a
. /printed/private/path/runtime.env
set +a
npm run client -- --http --state --input
```

The client lists four schemas, calls the lookup, saves and reads a handle, and
completes the input-required flow. Its callback supplies `staging` automatically;
a real host must display the requested form and use the user's answer. The saved
handle and environment choice are passed explicitly rather than kept in an MCP
session. Ctrl-C in the launcher terminal stops the worker and deletes its private
environment file and database. A restart generates new values; reload the newly
printed environment file before reconnecting.

After loading that environment, an additional terminal can start a second worker:

```sh
PORT=8001 INSTANCE_ID=b node dist/server.js --http
```

Both workers must use the same `CHECK_DB` and `MCP_STATE_KEY`. The automated checks
below explicitly save on one worker and read on the other, then obtain an input
request from one worker and complete the retry on the other. The launcher runs
one worker; it is not a round-robin proxy.

Defaults for direct HTTP startup are `HOST=127.0.0.1`, `PORT=8000`, and
`INSTANCE_ID=local`. Direct startup requires `MCP_DEMO_TOKEN` and `MCP_STATE_KEY`;
`MCP_STATE_KEY` must contain 64 hexadecimal characters, representing 32 shared
bytes. Set `CHECK_DB` to a private local database file when saving records. An
optional `MCP_DEMO_OTHER_TOKEN` maps to a second fixture identity for owner tests.
`GET /healthz` is unauthenticated; `/mcp` requires the bearer credential. Host and
Origin guards default to loopback hostnames. A container deployment must explicitly
set its bind address and the hostnames allowed by `ALLOWED_HOSTS`.

The HTTP opt-in is `createMcpHandler(() => buildServer(settings))`, adapted once
with `toNodeHandler` for Node. The factory creates a server for each request. Its
`legacy: 'stateless'` option is shown explicitly here; it is also the default. That
option serves older requests through the legacy stateless transport on the same
endpoint. It does not remove an older client's initialize exchange.

The bearer verifier is a reproducibility aid, not an OAuth authorization server
or a real multi-user identity system. It maps the two fixture bearer values to
separate subjects, passes validated identity through `request.auth`, and checks
that identity when reading saved records. Use TLS and validate audience, expiry
and required scopes with an established authorization integration before exposing
real data. The example does not forward incoming credentials or make downstream
API calls.

## Explicit state and input retries

`save_check` returns a UUID `check_id`; `get_check` retrieves that snapshot only
for its owner. The SQLite query includes both the handle and authenticated
subject. A handle is not an access credential. SQLite is a fixture store shared
by local worker processes; separate machines need a database reachable from all
workers. Separate container-local files do not share writes. The synchronous
SQLite implementation is intended for a small example, not a throughput claim.

`lookup_with_input` returns `input_required` with an `environment` request and
`requestState`. The retry sends the same tool arguments, the exact returned
state, and the answer under `inputResponses.environment`. The SDK's
`createRequestStateCodec` supplies protection and expiry; the server installs its
`verify` hook, binds state to the authenticated subject and method, and checks
that the service argument matches. `acceptedContent(..., EnvironmentChoice)`
validates the returned choice. The shared key lets a different worker validate
the retry. The SDK codec signs rather than encrypts the payload, which contains
only phase and service; do not put secrets into it. Local stdio uses a
process-local retry key when none is configured and a local-process owner.

Modern clients can fulfill the request through their registered elicitation
handler. Plain `2025-11-25` calls also work on the same HTTP endpoint, but its
legacy stateless transport has no back-channel for an interactive callback. Run
`npm run client -- --http --legacy --input` to inspect the resulting tool error.
It includes `per-request legacy serving cannot receive server-to-client requests`.
This example does not add a sessionful legacy router. The Python example's
sessionful legacy configuration and exact error text are different.

## Make a cold call

No `initialize`, initialized notification, discovery request or session ID precedes
this request:

```sh
curl http://127.0.0.1:8000/mcp \
  -H "Authorization: Bearer $MCP_DEMO_TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H 'Mcp-Protocol-Version: 2026-07-28' \
  -H 'Mcp-Method: tools/call' \
  -H 'Mcp-Name: lookup_service' \
  --data '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"lookup_service","arguments":{"service":"payments"},"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientInfo":{"name":"curl-check","version":"1.0.0"},"io.modelcontextprotocol/clientCapabilities":{}}}}'
```

The result is `resultType: "complete"`, with the `payments` production status
`degraded`. The response contains `X-Instance-Id` and no `Mcp-Session-Id`.

## Check and record

```sh
npm test
EVIDENCE_PATH=../evidence/typescript/wire-and-client-checks.json \
PARITY_EVIDENCE_PATH=../evidence/typescript/cross-worker-state-and-input.json \
npm test
```

Checks cover a first-request tool call, schemas, invalid environment, unknown
service, routing-header mismatch, missing bearer, rejected Origin, modern and
legacy HTTP clients, and a modern stdio client. Separate worker processes verify shared saved handles,
owner rejection, cross-worker input retry, retry subject/argument checks, and
schema validation of the user's answer. Checks use temporary loopback ports and
remove their temporary database and generated credentials. They do not require
the manual launcher to be running. The wire evidence redacts the
local test bearer. It includes actual error bodies rather than reconstructed
examples. These are interoperability checks, not a performance benchmark.

The invalid service returns `Unknown service. Choose payments or search.` with
`isError: true`. A routing method/header mismatch returns HTTP 400 and JSON-RPC
code `-32020`. Missing bearer returns HTTP 401 with `{"error":"Unauthorized"}`
before protocol dispatch.

## Official references

- [v2 serving and protocol migration](https://github.com/modelcontextprotocol/typescript-sdk/blob/main/docs/migration/support-2026-07-28.md)
- [TypeScript SDK v2](https://ts.sdk.modelcontextprotocol.io/v2/)
- [2026-07-28 Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports)
