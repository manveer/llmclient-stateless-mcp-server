import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';

const client = new Client(
  { name: 'service-catalogue-check', version: '1.0.0' },
  {
    capabilities: { elicitation: { form: {} } },
    versionNegotiation: { mode: process.argv.includes('--legacy') ? 'legacy' : { pin: '2026-07-28' } },
  },
);
// A real host shows the requested form and returns the user's choice.
client.setRequestHandler('elicitation/create', async () => ({ action: 'accept', content: { environment: 'staging' } }));
const transport = process.argv.includes('--http')
  ? new StreamableHTTPClientTransport(new URL(process.env.MCP_URL ?? 'http://127.0.0.1:8000/mcp'), {
      requestInit: { headers: { Authorization: `Bearer ${process.env.MCP_DEMO_TOKEN ?? ''}` } },
    })
  : new StdioClientTransport({ command: process.execPath, args: ['dist/server.js'] });
try {
  await client.connect(transport);
  console.log(JSON.stringify({ era: client.getProtocolEra(), tools: await client.listTools() }, null, 2));
  console.log(JSON.stringify(await client.callTool({ name: 'lookup_service', arguments: { service: 'payments' } }), null, 2));
  if (process.argv.includes('--state')) {
    const saved = await client.callTool({ name: 'save_check', arguments: { service: 'payments' } });
    console.log(JSON.stringify(saved, null, 2));
    const handle = (saved.structuredContent as Record<string, unknown>).check_id;
    console.log(JSON.stringify(await client.callTool({ name: 'get_check', arguments: { check_id: handle } }), null, 2));
  }
  if (process.argv.includes('--input')) {
    console.log(JSON.stringify(await client.callTool({ name: 'lookup_with_input', arguments: { service: 'payments' } }), null, 2));
  }
} finally { await client.close(); }
