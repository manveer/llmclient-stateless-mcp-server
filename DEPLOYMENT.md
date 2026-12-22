# Deploy the Python demonstration

The container runs the Python server on `0.0.0.0:$PORT`, exposes `/mcp`, and serves an unauthenticated `/healthz` readiness response. It requires a bearer token on MCP requests. This fixed-token gate is for a private demonstration; it is not an OAuth sign-in implementation for other users.

## Local container

From this repository's root:

```sh
docker build -t llmclient-stateless-mcp:guide .
export MCP_DEMO_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export MCP_STATE_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
docker run --rm -p 127.0.0.1:8000:8000 \
  -e MCP_DEMO_TOKEN -e MCP_STATE_KEY \
  llmclient-stateless-mcp:guide
```

Keep those generated values local. `MCP_STATE_KEY` must be 64 hexadecimal characters representing 32 bytes. Use the same value on instances that need to accept each other's input-request retries. An ordinary restart preserves neither this container's local database nor an unrecorded generated key.

In another terminal, `curl http://127.0.0.1:8000/healthz` checks readiness. The Python and Inspector client examples need the same bearer token in their environment.

## Render Blueprint

1. Put this bundle in a Git repository and select **New → Blueprint** in Render. Connect that repository and its intended branch; use the root `render.yaml`.
2. The plan creates **one free Docker web service**. Enter fresh values for `MCP_DEMO_TOKEN` and `MCP_STATE_KEY` when prompted. Do not commit them. The key must use the hexadecimal format above; Render's `generateValue` produces base64 and cannot substitute for it.
3. Deploy. The container's start script derives `PUBLIC_MCP_URL`, `ALLOWED_HOSTS`, and `ALLOWED_ORIGINS` from Render's actual `RENDER_EXTERNAL_URL` and `RENDER_EXTERNAL_HOSTNAME`; no guessed subdomain or YAML interpolation is required. MCP requests use the resulting `https://<assigned-host>.onrender.com/mcp`. The health check uses `/healthz`.
4. Check `/healthz`, then call the read-only `lookup_service` tool using a client that sends `MCP-Protocol-Version: 2026-07-28` and the required matching metadata. Supply the bearer privately. A successful health check alone does not test MCP or authorization.
5. Auto-deploy is disabled in this demonstration Blueprint. Trigger later deploys deliberately after validating changes. `sync: false` prompts only during initial creation; update secrets through the service's Environment settings afterward.

For a custom domain, override all three settings consistently: `PUBLIC_MCP_URL=https://mcp.example.com/mcp`, `ALLOWED_HOSTS=mcp.example.com,mcp.example.com:*`, and `ALLOWED_ORIGINS=https://<approved-browser-client-origin>`. Add only the actual browser origins needed; command-line clients and the local Inspector proxy do not need a browser origin added. An SDK Host allowlist entry is independent of a DNS or Render custom-domain configuration.

## State and costs

The hosted smoke check is read-only. The `save_check`/`get_check` pair demonstrates explicit handles backed by SQLite at `CHECK_DB`. Render Free's filesystem is ephemeral: saved checks disappear on restart, redeploy or idle spin-down. A handle does not make the underlying record durable. This database is not shared across separately hosted instances. For a real multi-host application, replace it with a shared datastore and retain the owner check; do not assume a local SQLite path is a distributed backend.

The two-instance round-robin proof in the guide runs locally and is separate from this one-instance hosting recipe. Render Free cannot scale beyond one instance. It sleeps after 15 idle minutes, and waking takes about one minute, so the first MCP request after idle can time out. This is a deployment cold start, independent of MCP's removed initialization handshake.

As checked on December 21, 2026, Free has no base compute charge and shares 750 instance-hours per workspace per month. Paid always-on compute starts at **$7/month for one `0.5c-512mb` instance** on a $0 Hobby workspace; two instances start at $14/month in base compute. Databases and usage beyond included allowances add charges. These are published prices, not measured spending for this guide.

## Verification scope

Local container results are recorded under `evidence/container/`. They establish that this container starts, uses the declared runtime/dependencies, answers health checks, and serves an authenticated cold July request locally. They do not establish that a Render service has been created or deployed. Record a separate remote result before calling the Render deployment tested.

## Primary references

- [Blueprint fields and validation](https://render.com/docs/blueprint-spec)
- [Default public hostname and URL environment variables](https://render.com/docs/environment-variables)
- [Docker deployment](https://render.com/docs/docker)
- [Free limits](https://render.com/docs/free)
- [API hosting prices](https://render.com/hosting/apis)
- [Compute IDs](https://render.com/docs/compute-plans)
