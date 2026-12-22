# TypeScript twin: a stateless MCP service catalogue

This is the smaller TypeScript companion to the Python build guide. It implements
`lookup_service`, HTTP and stdio serving, a development bearer check, and checks
for both the 2026-07-28 and 2025-11-25 protocol revisions. The Python example adds
persisted check handles and the input-required round trip; those are not claimed
as TypeScript features of this example.

## Versions

Pinned direct dependencies:

- `@modelcontextprotocol/server` 2.6.0
- `@modelcontextprotocol/client` 2.6.0
- `@modelcontextprotocol/node` 2.1.3
- `zod` 4.6.7
- `typescript` 7.1.2
- `@types/node` 26.0.0

The SDK requires Node.js 20 or newer. The recorded checks ran on Node.js v26.7.0.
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

`serveStdio(buildServer)` opts into modern serving while also accepting older
clients. A plain `server.connect(new StdioServerTransport())` does not make that
change automatically in TypeScript v2.

## Serve HTTP

Set a development-only credential in the shell, then start the server:

```sh
export MCP_DEMO_TOKEN="$(node -e 'process.stdout.write(require("node:crypto").randomBytes(32).toString("base64url"))')"
node dist/server.js --http
```

Defaults: `HOST=127.0.0.1`, `PORT=8000`, `INSTANCE_ID=local`.
`GET /healthz` is unauthenticated; `/mcp` requires the bearer credential. Host and
Origin guards default to loopback hostnames. A container deployment must explicitly
set its bind address and the hostnames allowed by `ALLOWED_HOSTS`.

The HTTP opt-in is `createMcpHandler(buildServer)`, adapted once with
`toNodeHandler` for Node. The factory creates a server for each request. Its
`legacy: 'stateless'` option is shown explicitly here; it is also the default. That
option serves older requests through the legacy stateless transport on the same
endpoint. It does not remove an older client's initialize exchange.

The bearer value is a reproducibility aid, not an OAuth authorization server or
per-user access model. Use TLS and validate audience, expiry and required scopes
with an established authorization integration before exposing real data. This
example does not forward the inbound credential anywhere and makes no outbound
API calls. Its service records are fixtures.

Run the modern HTTP client in another terminal with the same development value:

Set `MCP_DEMO_TOKEN` in that terminal to the same value using a local credential
manager or a private environment file. Shell exports do not propagate between
terminals; do not commit the value or paste it into an issue.

```sh
npm run client -- --http
```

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
EVIDENCE_PATH=../evidence/typescript/wire-and-client-checks.json npm test
```

Checks cover a first-request tool call, schemas, invalid environment, unknown
service, routing-header mismatch, missing bearer, rejected Origin, modern and
legacy HTTP clients, and a modern stdio client. The wire evidence redacts the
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
