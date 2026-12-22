import { createServer, type IncomingMessage } from 'node:http';
import { pathToFileURL } from 'node:url';
import { createMcpHandler, type AuthInfo } from '@modelcontextprotocol/server';
import { serveStdio } from '@modelcontextprotocol/server/stdio';
import { hostHeaderValidation, originValidation, toNodeHandler } from '@modelcontextprotocol/node';
import { buildServer, settingsFromEnvironment } from './tools.js';

export function startHttp() {
  const token = process.env.MCP_DEMO_TOKEN;
  if (!token) throw new Error('Set MCP_DEMO_TOKEN before starting HTTP mode.');
  if (!process.env.MCP_STATE_KEY) throw new Error('Set the same MCP_STATE_KEY on every HTTP worker.');
  const settings = settingsFromEnvironment();
  const otherToken = process.env.MCP_DEMO_OTHER_TOKEN;
  const instanceId = process.env.INSTANCE_ID ?? 'local';
  const allowed = (process.env.ALLOWED_HOSTS ?? 'localhost,127.0.0.1,[::1]').split(',');
  const validHost = hostHeaderValidation(allowed);
  const validOrigin = originValidation(allowed);
  // This entry opts into 2026-07-28. Fresh server instances also serve old clients.
  const handler = createMcpHandler(() => buildServer(settings), { legacy: 'stateless' });
  const mcp = toNodeHandler(handler);
  const http = createServer(async (request, response) => {
    response.setHeader('X-Instance-Id', instanceId);
    if (!validHost(request, response) || !validOrigin(request, response)) return;
    if (request.url === '/healthz' && request.method === 'GET') {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ status: 'ok', instance: instanceId }));
      return;
    }
    if (request.url !== '/mcp') {
      response.writeHead(404, { 'Content-Type': 'text/plain' });
      response.end('Not found');
      return;
    }
    // Development credential only. Replace with audience/scope validation for public deployments.
    const bearer = request.headers.authorization;
    const subject = bearer === `Bearer ${token}` ? 'demo-user' : otherToken && bearer === `Bearer ${otherToken}` ? 'other-user' : undefined;
    if (!subject) {
      response.writeHead(401, { 'WWW-Authenticate': 'Bearer', 'Content-Type': 'application/json' });
      response.end(JSON.stringify({ error: 'Unauthorized' }));
      return;
    }
    (request as IncomingMessage & { auth: AuthInfo }).auth = {
      token: subject === 'demo-user' ? token : otherToken!,
      clientId: 'demo-client',
      scopes: ['service:read'],
      extra: { subject },
    };
    try {
      await mcp(request, response);
    } catch (error) {
      console.error(error);
      if (!response.headersSent) response.writeHead(500, { 'Content-Type': 'text/plain' });
      if (!response.writableEnded) response.end('Internal server error');
    }
  });
  http.on('close', () => { void handler.close(); });
  http.listen(Number(process.env.PORT ?? 8000), process.env.HOST ?? '127.0.0.1', () => {
    const address = http.address();
    console.error(`MCP HTTP instance ${instanceId} listening on ${typeof address === 'object' ? address?.port : address}`);
  });
  return http;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (process.argv.includes('--http')) startHttp();
  else serveStdio(() => buildServer(), { onerror: (error) => console.error(error) });
}
