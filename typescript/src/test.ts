import assert from 'node:assert/strict';
import { once } from 'node:events';
import { writeFile } from 'node:fs/promises';
import { test } from 'node:test';
import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';
import { startHttp } from './server.js';

const evidence: unknown[] = [];
const meta = {
  'io.modelcontextprotocol/protocolVersion': '2026-07-28',
  'io.modelcontextprotocol/clientInfo': { name: 'wire-check', version: '1.0.0' },
  'io.modelcontextprotocol/clientCapabilities': {},
};

test('TypeScript twin: cold HTTP, errors and both protocol eras', async (t) => {
  process.env.MCP_DEMO_TOKEN = 'local-test-only';
  process.env.MCP_STATE_KEY = 'ab'.repeat(32);
  process.env.PORT = '0';
  process.env.INSTANCE_ID = 'typescript-a';
  const http = startHttp();
  await once(http, 'listening');
  const address = http.address();
  assert(address && typeof address !== 'string');
  const base = `http://127.0.0.1:${address.port}`;
  const url = `${base}/mcp`;
  let id = 0;

  async function post(method: string, args: Record<string, unknown> = {}, extraHeaders: Record<string, string> = {}) {
    const request = {
      jsonrpc: '2.0', id: ++id, method,
      params: { ...args, _meta: meta },
    };
    const headers: Record<string, string> = {
      Authorization: 'Bearer local-test-only',
      'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream',
      'Mcp-Protocol-Version': '2026-07-28',
      'Mcp-Method': method,
      ...(method === 'tools/call' ? { 'Mcp-Name': String(args.name) } : {}),
      ...extraHeaders,
    };
    const response = await fetch(url, { method: 'POST', headers, body: JSON.stringify(request) });
    const body = await response.json() as Record<string, any>;
    const safeHeaders = { ...headers, Authorization: 'Bearer [LOCAL_TEST_VALUE_REDACTED]' };
    evidence.push({ label: method, request: { headers: safeHeaders, body: request }, response: { status: response.status, headers: Object.fromEntries(response.headers), body } });
    return { response, body };
  }

  try {
    // Deliberately first: no discover, initialize, or initialized notification.
    await t.test('a complete tools/call is the first MCP request', async () => {
      const { response, body } = await post('tools/call', { name: 'lookup_service', arguments: { service: 'payments' } });
      assert.equal(response.status, 200);
      assert.equal(response.headers.get('mcp-session-id'), null);
      assert.equal(response.headers.get('x-instance-id'), 'typescript-a');
      assert.equal(body.result.resultType, 'complete');
      assert.deepEqual(body.result.structuredContent, { service: 'payments', environment: 'production', status: 'degraded', runbook_url: 'https://example.com/runbooks/payments' });
    });
    await t.test('list returns the input and output schemas', async () => {
      const { response, body } = await post('tools/list');
      assert.equal(response.status, 200);
      assert.equal(body.result.tools[0].name, 'lookup_service');
      assert.equal(body.result.tools[0].inputSchema.properties.environment.default, 'production');
      assert(body.result.tools[0].outputSchema);
    });
    await t.test('invalid tool input produces a real error', async () => {
      const { body } = await post('tools/call', { name: 'lookup_service', arguments: { service: 'payments', environment: 'development' } });
      assert.equal(body.result.isError, true);
      assert.match(body.result.content[0].text, /environment/);
    });
    await t.test('unknown service produces an actionable tool error', async () => {
      const { body } = await post('tools/call', { name: 'lookup_service', arguments: { service: 'billing' } });
      assert.equal(body.result.isError, true);
      assert.equal(body.result.content[0].text, 'Unknown service. Choose payments or search.');
    });
    await t.test('routing header disagreement is rejected', async () => {
      const { response, body } = await post('tools/list', {}, { 'Mcp-Method': 'tools/call' });
      assert.equal(response.status, 400);
      assert.equal(body.error.code, -32020);
    });
    await t.test('missing bearer fails before MCP dispatch', async () => {
      const response = await fetch(url, { method: 'POST', body: '{}' });
      const body = await response.json();
      evidence.push({ label: 'missing-bearer', response: { status: response.status, body } });
      assert.equal(response.status, 401);
      assert.deepEqual(body, { error: 'Unauthorized' });
    });
    await t.test('a disallowed Origin is rejected', async () => {
      const response = await fetch(url, { method: 'POST', headers: { Origin: 'https://attacker.example', Authorization: 'Bearer local-test-only' }, body: '{}' });
      const body = await response.json();
      evidence.push({ label: 'disallowed-origin', response: { status: response.status, body } });
      assert.equal(response.status, 403);
    });
    for (const mode of ['modern', 'legacy'] as const) {
      await t.test(`SDK ${mode} client can list and call the same endpoint`, async () => {
        const client = new Client({ name: `${mode}-check`, version: '1.0.0' }, {
          versionNegotiation: { mode: mode === 'modern' ? { pin: '2026-07-28' } : 'legacy' },
          ...(mode === 'legacy' ? { supportedProtocolVersions: ['2025-11-25'] } : {}),
        });
        const transport = new StreamableHTTPClientTransport(new URL(url), { requestInit: { headers: { Authorization: 'Bearer local-test-only' } } });
        try {
          await client.connect(transport);
          assert.equal(client.getProtocolEra(), mode);
          const tools = await client.listTools();
          const result = await client.callTool({ name: 'lookup_service', arguments: { service: 'search', environment: 'staging' } });
          assert.equal(tools.tools.length, 4);
          assert.equal((result.structuredContent as Record<string, unknown>)?.status, 'operational');
          assert.equal(transport.sessionId, undefined);
          evidence.push({ label: `sdk-${mode}-client`, era: client.getProtocolEra(), tools, result, sessionId: transport.sessionId ?? null });
        } finally { await client.close(); }
      });
    }
    await t.test('SDK modern stdio client sees the same schema and default', async () => {
      const client = new Client({ name: 'stdio-check', version: '1.0.0' }, { versionNegotiation: { mode: { pin: '2026-07-28' } } });
      const transport = new StdioClientTransport({ command: process.execPath, args: ['dist/server.js'] });
      try {
        await client.connect(transport);
        const tools = await client.listTools();
        const result = await client.callTool({ name: 'lookup_service', arguments: { service: 'payments' } });
        assert.equal(client.getProtocolEra(), 'modern');
        assert.equal(tools.tools.length, 4);
        assert.equal((result.structuredContent as Record<string, unknown>)?.environment, 'production');
        evidence.push({ label: 'sdk-modern-stdio-client', era: client.getProtocolEra(), tools, result });
      } finally { await client.close(); }
    });
  } finally {
    await new Promise<void>((resolve, reject) => http.close((error) => error ? reject(error) : resolve()));
    if (process.env.EVIDENCE_PATH) await writeFile(process.env.EVIDENCE_PATH, JSON.stringify({ runtime: process.version, evidence }, null, 2) + '\n');
  }
});
