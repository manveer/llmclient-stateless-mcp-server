# MCP server review record

Use one copy per server, access profile and environment. Record evidence alongside each check. For any inapplicable control, explain why.

- Owner, reviewer, task and review date —
- Approved users, host and environment —
- Publisher, source and pinned revision or exact endpoint —
- Approved tools, scopes, data boundary and snapshot reference —
- Decision, expiry or next review, and removal owner —

## Approve

- [ ] Reconcile project settings, user settings, hosted connections and vendor grants with the inventory. Assign every entry an owner.
- [ ] Verify the exact package or endpoint against a publisher-controlled source.
- [ ] Record the package version, locked dependencies or image digest. For hosted services record the endpoint and change review process.
- [ ] Compare all tool definitions against the reviewed snapshot. Attach the result.

## Connect

- [ ] Verify distinct user identities in the service log.
- [ ] Prove a permitted read succeeds and a test write fails for the expected reason. Check the record afterward.
- [ ] Scan configuration and source for credentials. Verify redaction in a sample trace.
- [ ] Test local isolation with a harmless file outside the allowed folder. Confirm the runtime denies access.

## Run

- [ ] Decline a proposed write after inspecting its destination and arguments. Confirm no change occurred.
- [ ] Inspect the task's available tools and test that an unrelated operation is denied.
- [ ] Trace an allowed call by user, time, server, tool, target, decision and result.

## Remove

- [ ] Disconnect all hosts, stop the process, revoke grants and remove stored secrets. Confirm refresh fails and the old access token is refused. Record any remaining validity window and how it is contained.

Attach a decision and a responsible owner for any failure. Reopen the review when the publisher, code, launch command, endpoint, tools or permissions change.
