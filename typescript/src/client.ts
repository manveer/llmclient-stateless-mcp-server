import { Client, StreamableHTTPClientTransport } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';

const client = new Client(
  { name: 'service-catalogue-check', version: '1.0.0' },
  { versionNegotiation: { mode: { pin: '2026-07-28' } } },
);
const transport = process.argv.includes('--http')
  ? new StreamableHTTPClientTransport(new URL(process.env.MCP_URL ?? 'http://127.0.0.1:8000/mcp'), {
      requestInit: { headers: { Authorization: `Bearer ${process.env.MCP_DEMO_TOKEN ?? ''}` } },
    })
  : new StdioClientTransport({ command: process.execPath, args: ['dist/server.js'] });
try {
  await client.connect(transport);
  console.log(JSON.stringify({ era: client.getProtocolEra(), tools: await client.listTools() }, null, 2));
  console.log(JSON.stringify(await client.callTool({ name: 'lookup_service', arguments: { service: 'payments' } }), null, 2));
} finally {
  await client.close();
}
