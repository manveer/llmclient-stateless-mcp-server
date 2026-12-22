import { randomBytes, randomUUID } from 'node:crypto';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { acceptedContent, createRequestStateCodec, inputRequired, McpServer, type CallToolResult, type ServerContext } from '@modelcontextprotocol/server';
import * as z from 'zod/v4';

const Environment = z.enum(['staging', 'production']);
const ServiceInput = z.object({
  service: z.string().describe('Service name: payments or search.'),
  environment: Environment.default('production'),
});
const EnvironmentChoice = z.object({ environment: Environment });
const ServiceOutput = z.object({
  service: z.string(),
  environment: Environment,
  status: z.enum(['degraded', 'operational']),
  runbook_url: z.string().url(),
});
type ServiceRecord = z.infer<typeof ServiceOutput>;
type RetryState = { phase: 'environment'; service: string };
export type ToolSettings = { dbPath: string; stateKey: Uint8Array };

export function settingsFromEnvironment(): ToolSettings {
  const key = process.env.MCP_STATE_KEY;
  if (key && !/^[a-fA-F0-9]{64}$/.test(key)) throw new Error('MCP_STATE_KEY must be 64 hexadecimal characters.');
  return {
    dbPath: process.env.CHECK_DB ?? join(tmpdir(), 'service-checks-typescript.sqlite3'),
    // A stdio process may use one ephemeral key; HTTP requires an operator-supplied shared key.
    stateKey: key ? Buffer.from(key, 'hex') : randomBytes(32),
  };
}

function principal(ctx: ServerContext): string {
  if (!ctx.http) return 'local-stdio-user';
  const subject = ctx.http.authInfo?.extra?.subject;
  if (typeof subject !== 'string' || !subject) throw new Error('Authenticated user identity required.');
  return subject;
}

function lookupService(service: string, environment: z.infer<typeof Environment>): ServiceRecord | undefined {
  if (!['payments', 'search'].includes(service)) return undefined;
  return { service, environment, status: service === 'payments' && environment === 'production' ? 'degraded' : 'operational', runbook_url: `https://example.com/runbooks/${service}` };
}
function complete(record: Record<string, unknown>): CallToolResult {
  return { structuredContent: record, content: [{ type: 'text', text: JSON.stringify(record) }] };
}
function toolError(message: string): CallToolResult {
  return { content: [{ type: 'text', text: message }], isError: true };
}
function withDatabase<T>(path: string, action: (database: DatabaseSync) => T): T {
  const database = new DatabaseSync(path);
  try {
    database.exec('PRAGMA busy_timeout=5000');
    database.exec('CREATE TABLE IF NOT EXISTS checks (check_id TEXT PRIMARY KEY, owner TEXT NOT NULL, payload TEXT NOT NULL)');
    return action(database);
  } finally { database.close(); }
}

export function buildServer(settings: ToolSettings = settingsFromEnvironment()): McpServer {
  // The SDK supplies the state codec. The payload contains no secrets.
  const stateCodec = createRequestStateCodec<RetryState>({
    key: settings.stateKey,
    ttlSeconds: 600,
    bind: (ctx) => `${ctx.mcpReq.method}\0${principal(ctx)}`,
  });
  const server = new McpServer(
    { name: 'service-catalogue', version: '1.0.0' },
    { requestState: { verify: stateCodec.verify } },
  );
  server.registerTool('lookup_service', {
    description: 'Look up a service status and runbook in the selected environment.',
    inputSchema: ServiceInput,
    outputSchema: ServiceOutput,
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  }, async ({ service, environment }) => {
    const result = lookupService(service, environment);
    return result ? complete(result) : toolError('Unknown service. Choose payments or search.');
  });
  server.registerTool('save_check', {
    description: 'Save a service-status snapshot and return its explicit handle.',
    inputSchema: ServiceInput,
    outputSchema: z.object({ check_id: z.string().uuid() }),
    annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
  }, async ({ service, environment }, ctx) => {
    const owner = principal(ctx);
    const result = lookupService(service, environment);
    if (!result) return toolError('Unknown service. Choose payments or search.');
    const checkId = randomUUID();
    withDatabase(settings.dbPath, (database) => {
      database.prepare('INSERT INTO checks VALUES (?, ?, ?)').run(checkId, owner, JSON.stringify(result));
    });
    return complete({ check_id: checkId });
  });
  server.registerTool('get_check', {
    description: 'Read a saved snapshot owned by the authenticated user.',
    inputSchema: z.object({ check_id: z.string().uuid() }),
    outputSchema: ServiceOutput,
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  }, async ({ check_id }, ctx) => {
    const owner = principal(ctx);
    const row = withDatabase(settings.dbPath, (database) => database.prepare('SELECT payload FROM checks WHERE check_id = ? AND owner = ?').get(check_id, owner));
    if (!row || typeof row.payload !== 'string') return toolError('Check not found for this user.');
    return complete(ServiceOutput.parse(JSON.parse(row.payload)));
  });
  server.registerTool('lookup_with_input', {
    description: 'Read service status after the user chooses staging or production.',
    inputSchema: z.object({ service: z.string() }),
    outputSchema: ServiceOutput,
    annotations: { readOnlyHint: true, destructiveHint: false, openWorldHint: false },
  }, async ({ service }, ctx) => {
    if (!lookupService(service, 'production')) return toolError('Unknown service. Choose payments or search.');
    const state = ctx.mcpReq.requestState<RetryState>();
    if (!state) {
      return inputRequired({
        inputRequests: {
          environment: inputRequired.elicit({ message: 'Which environment should be checked?', requestedSchema: EnvironmentChoice }),
        },
        requestState: await stateCodec.mint({ phase: 'environment', service }, ctx),
      });
    }
    if (state.phase !== 'environment' || state.service !== service) return toolError('Retry arguments do not match the requested check.');
    const choice = acceptedContent(ctx.mcpReq.inputResponses, 'environment', EnvironmentChoice);
    if (!choice) return toolError('No environment selected; no check was performed.');
    return complete(lookupService(service, choice.environment)!);
  });
  return server;
}
