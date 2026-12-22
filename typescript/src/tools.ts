import { McpServer } from '@modelcontextprotocol/server';
import * as z from 'zod/v4';

const ServiceInput = z.object({
  service: z.string().describe('Service name: payments or search.'),
  environment: z.enum(['staging', 'production']).default('production'),
});
const ServiceOutput = z.object({
  service: z.string(),
  environment: z.enum(['staging', 'production']),
  status: z.enum(['degraded', 'operational']),
  runbook_url: z.string().url(),
});

export function buildServer(): McpServer {
  const server = new McpServer({ name: 'service-catalogue', version: '1.0.0' });
  server.registerTool(
    'lookup_service',
    {
      description: 'Look up a service status and runbook in the selected environment.',
      inputSchema: ServiceInput,
      outputSchema: ServiceOutput,
      annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
    },
    async ({ service, environment }) => {
      if (!['payments', 'search'].includes(service)) {
        return { content: [{ type: 'text', text: 'Unknown service. Choose payments or search.' }], isError: true };
      }
      const result = {
        service,
        environment,
        status: service === 'payments' && environment === 'production' ? 'degraded' as const : 'operational' as const,
        runbook_url: `https://example.com/runbooks/${service}`,
      };
      return { structuredContent: result, content: [{ type: 'text', text: JSON.stringify(result) }] };
    },
  );
  return server;
}
