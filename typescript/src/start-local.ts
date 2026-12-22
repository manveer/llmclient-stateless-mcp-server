import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { chmod, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const runtime = await mkdtemp(join(tmpdir(), 'llmclient-ts-local-'));
await chmod(runtime, 0o700);
const port = Number(process.env.PORT ?? 8000);
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Choose PORT between 1 and 65535.');
const settings = {
  MCP_DEMO_TOKEN: randomBytes(24).toString('hex'),
  MCP_DEMO_OTHER_TOKEN: randomBytes(24).toString('hex'),
  MCP_STATE_KEY: randomBytes(32).toString('hex'),
  CHECK_DB: join(runtime, 'checks.sqlite3'),
  MCP_URL: `http://127.0.0.1:${port}/mcp`,
};
const shellQuote = (value: string) => `'${value.replaceAll("'", "'\\''")}'`;
const environmentPath = join(runtime, 'runtime.env');
await writeFile(environmentPath, Object.entries(settings).map(([key, value]) => `${key}=${shellQuote(value)}`).join('\n') + '\n', { mode: 0o600 });
const child = spawn(process.execPath, ['dist/server.js', '--http'], { env: { ...process.env, ...settings, HOST: '127.0.0.1', PORT: String(port) }, stdio: 'inherit' });
console.log(`MCP endpoint: ${settings.MCP_URL}`);
console.log(`Private local environment file: ${environmentPath}`);
let stopping = false;
function stop() {
  if (!stopping) { stopping = true; child.kill('SIGTERM'); }
}
process.on('SIGINT', stop);
process.on('SIGTERM', stop);
child.once('error', async (error) => { console.error(error); await rm(runtime, { recursive: true, force: true }); process.exitCode = 1; });
child.once('exit', async (code) => {
  await rm(runtime, { recursive: true, force: true });
  process.exitCode = stopping ? 0 : code ?? 1;
});
