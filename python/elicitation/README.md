# MCP elicitation and protected MRTR retries

This companion extends the existing build guide without changing its server.
It uses the official Python `mcp==2.4.0` low-level `Server(on_call_tool=...)`
API and the `2026-07-28` protocol. The executed checks used CPython 3.14.7.
All projects, users and outside accounts are local fixtures.

## Run the checks

From the repository root:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r python/requirements.lock
.venv/bin/python python/elicitation/check.py
```

The test starts workers A and B on `127.0.0.1:18111` and `:18112` with a
round-robin endpoint on `:18100`. A third worker on `:18113` uses a two-second
state lifetime for the expiry case. All processes stop when the check ends.
The harness creates independent random bearer credentials, browser passwords,
provider passwords, a shared HMAC key and a shared SQLite database in a private
temporary directory. It removes that directory and does not print the secrets.
Do not run another copy using these ports at the same time.

The command writes sanitized [captures and results](../../evidence/elicitation/).
It makes real HTTP requests; it does not invoke an LLM, use a product client's
form UI, automate a browser, connect a third-party SaaS account or deploy remotely.

## The form exchange

1. `archive_project({"query":"Atlas"})` returns `input_required` with three
   allowed project IDs and an opaque `requestState`. No project changes.
2. The next `tools/call` repeats its arguments and supplies that state plus
   `inputResponses.choose_project`. An accepted valid selection returns another
   `input_required`: an exact project/version preview and a boolean confirmation.
3. The third call supplies `inputResponses.confirm_archive`. Only accepted
   `{"confirm":true}` can reach the archive transaction, after permissions,
   resource version, expiry and the pending continuation are checked again.

Each request has its own JSON-RPC ID, protocol version, client capabilities and
bearer credential. No initialization exchange or MCP session header is used.
The workers share the signing key and application database, not an in-memory
MCP session. `stateless_http=True` additionally disables sessions for the legacy
transport; request metadata selects the `2026-07-28` handler.

The HMAC covers the authenticated subject, method, tool, exact argument digest,
stage, selected project/version, original issue/expiry times, flow and random
nonce. Advancing to confirmation does not restart the lifetime. It is a standard
stdlib HMAC-SHA256 integrity check, not encryption. Clients must treat the state
as opaque, and the server must treat returned state as untrusted.

A signature does not enforce single use. The shared database stores continuation
status and the authoritative outcome. Selection consumption and the next
confirmation state are committed together, so replaying a selection returns
the same confirmation. Decline, cancel and false confirmation close the step;
a later accept cannot reopen it. Confirmation consumption, the fixture archive
and its audit row use one `BEGIN IMMEDIATE` SQLite transaction. Concurrent or
repeated accepted confirmation writes once and returns the recorded outcome.
This guarantee covers this database, not arbitrary external API side effects.

A client can invent an `accept` answer. Neither HMAC nor a boolean proves a human
reviewed an interface. High-stakes approval needs a trusted UI or approval service
that authenticates the reviewer and binds approval to the exact action.

## Clients without form support

Absent elicitation and URL-only capabilities receive an actionable tool error
naming `project_id` and `confirm`. An empty `elicitation:{}` means form support.
Capabilities are checked again on every retry.

For the explicit fallback, call with all arguments first:

```json
{"query":"Atlas","project_id":"atlas-api","confirm":true}
```

That first call only returns a preview and `structuredContent.requestState`.
Retry the **same arguments** with that state as the `tools/call` parameter
`requestState`. Confirmation remains reported intent; it does not bypass
preview binding, resource-version checks or current server authorization.
Changing arguments requires requesting a new preview. A trusted application
can show that preview before deciding whether to make the retry.

## URL mode and the local account fixture

`connect_account({})` requires declared URL support. It returns a URL carrying
only a random flow handle. The handle is not authentication. The browser must
independently sign in to the fixture application; Bob cannot open Alice's flow.
The local provider then requires a separate provider credential and returns a
short-lived authorization code to the exact registered callback.

The callback checks the independently authenticated application identity,
single-use OAuth state, expected redirect URI, code expiry, PKCE S256 challenge
and single-use provider code. This fixture also requires its provider username
to match its application username. It commits the verified connection only if
the flow is still open. Cancelled flows cannot finish through an old URL or
callback. A late decline after a completed connection reports the actual
connected outcome rather than pretending the account was disconnected.

The provider's code verification runs locally in the same SQLite transaction.
There is **no external token endpoint**, third-party provider or production
OAuth implementation. HTTP Basic on loopback is only the independently
verified browser-login fixture. Production deployments need HTTPS, established
OAuth/OIDC client and server libraries, secure browser sessions, actual token
exchange and the intended account-linking policy.

The MCP retry checks the completed connection in storage. An `accept` answer
merely says the client agreed to open the URL; it never proves sign-in finished.
Passwords, bearer tokens and provider credentials never travel through a form
answer or published evidence, and no MCP access token is forwarded to a provider.

## Boundaries

The demo intentionally exposes only the modern interactive path. It returns a
clear error for an older interactive client; the original `python/server.py`
retains the separate tested legacy configuration from the build guide.
These checks verify local behavior and regressions, not a complete security
audit, performance benchmark or client compatibility certification. For
multiple hosts, use a shared transactional datastore rather than separate
copies of a SQLite file. Manage and rotate signing keys as deployment secrets.
