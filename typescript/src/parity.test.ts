import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { spawn, type ChildProcess } from 'node:child_process';
import { chmod, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';

// Functional parity checks only. Each worker is a separate operating-system process.
test('TypeScript parity: explicit state and input retries across independent workers', async (t) => {
  const runtime = await mkdtemp(join(tmpdir(), 'llmclient-ts-parity-'));
  await chmod(runtime, 0o700);
  const token = randomBytes(24).toString('hex');
  const otherToken = randomBytes(24).toString('hex');
  const retryKey = randomBytes(32).toString('hex');
  const workers: ChildProcess[] = [];
  const evidence: Record<string, any> = { runtime: process.version, independent_worker_processes: true, checks: {}, exchanges: [] };
  let nextId = 0;
  const environment = {
    ...process.env,
    MCP_DEMO_TOKEN: token,
    MCP_DEMO_OTHER_TOKEN: otherToken,
    MCP_STATE_KEY: retryKey,
    CHECK_DB: join(runtime, 'checks.sqlite3'),
    HOST: '127.0.0.1', PORT: '0',
  };
  async function worker(instance: string): Promise<string> {
    const child = spawn(process.execPath, ['dist/server.js', '--http'], { env: { ...environment, INSTANCE_ID: instance }, stdio: ['ignore', 'ignore', 'pipe'] });
    workers.push(child);
    return await new Promise((resolve, reject) => {
      let log = '';
      const timer = setTimeout(() => reject(new Error(`Worker ${instance} did not start: ${log}`)), 10000);
      child.stderr!.on('data', (chunk) => {
        log += chunk.toString();
        const match = /listening on (\d+)/.exec(log);
        if (match) { clearTimeout(timer); resolve(`http://127.0.0.1:${match[1]}/mcp`); }
      });
      child.once('error', (error) => { clearTimeout(timer); reject(error); });
      child.once('exit', (code) => { clearTimeout(timer); reject(new Error(`Worker ${instance} exited ${code}: ${log}`)); });
    });
  }
  async function post(url: string, name: string, args: Record<string, unknown>, retry: Record<string, unknown> = {}, identity = token) {
    const body = { jsonrpc: '2.0', id: ++nextId, method: 'tools/call', params: {
      name, arguments: args, ...retry,
      _meta: {
        'io.modelcontextprotocol/protocolVersion': '2026-07-28',
        'io.modelcontextprotocol/clientInfo': { name: 'parity-check', version: '1.0.0' },
        'io.modelcontextprotocol/clientCapabilities': { elicitation: { form: {} } },
      },
    } };
    const headers = {
      Authorization: `Bearer ${identity}`, 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream',
      'Mcp-Protocol-Version': '2026-07-28', 'Mcp-Method': 'tools/call', 'Mcp-Name': name,
    };
    const response = await fetch(url, { method: 'POST', headers, body: JSON.stringify(body) });
    const result = await response.json() as Record<string, any>;
    evidence.exchanges.push({ request: { body, headers: { ...headers, Authorization: 'Bearer <redacted>' }, identity: identity === token ? 'demo-user' : 'other-user' }, response: { status: response.status, headers: Object.fromEntries(response.headers), body: result } });
    assert.equal(response.headers.get('mcp-session-id'), null);
    return { status: response.status, instance: response.headers.get('x-instance-id'), body: result };
  }
  try {
    const a = await worker('typescript-a');
    const b = await worker('typescript-b');
    await t.test('save on A, retrieve on B using the same SQLite store', async () => {
      const saved = await post(a, 'save_check', { service: 'payments' });
      const handle = saved.body.result.structuredContent.check_id;
      assert.equal(typeof handle, 'string');
      const loaded = await post(b, 'get_check', { check_id: handle });
      assert.notEqual(saved.instance, loaded.instance);
      assert.equal(loaded.body.result.structuredContent.status, 'degraded');
      evidence.checks.shared_handle = { saved_by: saved.instance, loaded_by: loaded.instance };
      const denied = await post(b, 'get_check', { check_id: handle }, {}, otherToken);
      assert.equal(denied.body.result.isError, true);
      assert.equal(denied.body.result.content[0].text, 'Check not found for this user.');
      evidence.checks.owner_enforced = true;
    });
    await t.test('input_required on A, complete retry on B with a shared SDK key', async () => {
      const first = await post(a, 'lookup_with_input', { service: 'payments' });
      assert.equal(first.body.result.resultType, 'input_required');
      assert(first.body.result.inputRequests.environment);
      const retry = {
        requestState: first.body.result.requestState,
        inputResponses: { environment: { action: 'accept', content: { environment: 'staging' } } },
      };
      const done = await post(b, 'lookup_with_input', { service: 'payments' }, retry);
      assert.notEqual(first.instance, done.instance);
      assert.equal(done.body.result.resultType, 'complete');
      assert.equal(done.body.result.structuredContent.environment, 'staging');
      evidence.checks.input_retry = { asked_by: first.instance, answered_by: done.instance, environment: 'staging', first_id: evidence.exchanges.at(-2).request.body.id, retry_id: evidence.exchanges.at(-1).request.body.id };
      const wrongOwner = await post(b, 'lookup_with_input', { service: 'payments' }, retry, otherToken);
      assert.equal(wrongOwner.body.error.code, -32602);
      evidence.checks.retry_principal_enforced = true;
      const changedArgs = await post(b, 'lookup_with_input', { service: 'search' }, retry);
      assert.equal(changedArgs.body.result.isError, true);
      assert.equal(changedArgs.body.result.content[0].text, 'Retry arguments do not match the requested check.');
      evidence.checks.retry_arguments_enforced = true;
      const invalidChoice = await post(b, 'lookup_with_input', { service: 'payments' }, {
        ...retry, inputResponses: { environment: { action: 'accept', content: { environment: 'development' } } },
      });
      assert.equal(invalidChoice.body.result.isError, true);
      assert.equal(invalidChoice.body.result.content[0].text, 'No environment selected; no check was performed.');
      evidence.checks.input_schema_enforced = true;
    });
    for (const era of ['modern', 'legacy'] as const) {
      await t.test(`${era} SDK client on the same endpoint: ordinary and input tool behavior`, async () => {
        const client = new Client({ name: `${era}-parity`, version: '1.0.0' }, {
          capabilities: { elicitation: { form: {} } },
          versionNegotiation: { mode: era === 'modern' ? { pin: '2026-07-28' } : 'legacy' },
          ...(era === 'legacy' ? { supportedProtocolVersions: ['2025-11-25'] } : {}),
        });
        client.setRequestHandler('elicitation/create', async () => ({ action: 'accept', content: { environment: 'staging' } }));
        const transport = new StreamableHTTPClientTransport(new URL(a), { requestInit: { headers: { Authorization: `Bearer ${token}` } } });
        try {
          await client.connect(transport);
          const ordinary = await client.callTool({ name: 'lookup_service', arguments: { service: 'search' } });
          assert.equal((ordinary.structuredContent as Record<string, unknown>).status, 'operational');
          const interactive = await client.callTool({ name: 'lookup_with_input', arguments: { service: 'payments' } });
          if (era === 'modern') assert.equal((interactive.structuredContent as Record<string, unknown>).environment, 'staging');
          else {
            assert.equal(interactive.isError, true);
            assert.match(interactive.content[0].type === 'text' ? interactive.content[0].text : '', /per-request legacy serving cannot receive server-to-client requests/);
          }
          evidence.checks[`${era}_sdk_client`] = { era: client.getProtocolEra(), ordinary, interactive };
        } finally { await client.close(); }
      });
    }
    const captured = JSON.stringify(evidence, null, 2) + '\n';
    for (const secret of [token, otherToken, retryKey]) assert(!captured.includes(secret), 'evidence must not contain credentials or retry keys');
    if (process.env.PARITY_EVIDENCE_PATH) await writeFile(process.env.PARITY_EVIDENCE_PATH, captured);
  } finally {
    await Promise.all(workers.map((child) => new Promise<void>((resolve) => {
      if (child.exitCode !== null) return resolve();
      child.once('exit', () => resolve());
      child.kill('SIGTERM');
    })));
    await rm(runtime, { recursive: true, force: true });
  }
});
