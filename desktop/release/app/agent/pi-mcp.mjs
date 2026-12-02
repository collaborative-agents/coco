import fs from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { browserExtensions } from './pi-browser.mjs';
import {
  McpServerConnection,
  McpOAuthCredentialStore,
  createDefaultTransport,
  signInMcpServer,
  validateMcpServerConfig,
  FileAuthStorageBackend,
} from './pi-mcp-sdk.mjs';

const record = (value) =>
  value && typeof value === 'object' && !Array.isArray(value);

export function parseMcpConfiguration(text) {
  if (typeof text !== 'string' || Buffer.byteLength(text) > 1024 * 1024)
    throw new Error('MCP configuration must be JSON smaller than 1 MB.');
  const value = JSON.parse(text);
  if (!record(value) || !record(value.mcpServers))
    throw new Error('Include an mcpServers object.');
  const servers = {};
  const namespaces = new Set(['browser']);
  for (const [name, raw] of Object.entries(value.mcpServers)) {
    const config = validateMcpServerConfig(name, raw);
    if (typeof config === 'string') throw new Error(config);
    if (config.command !== undefined && config.url !== undefined)
      throw new Error(`${name}: choose a command or a URL, not both.`);
    if (typeof config.command === 'string' && !config.command.trim())
      throw new Error(`${name}: executable cannot be empty.`);
    const namespace = name.replaceAll('-', '_');
    if (namespaces.has(namespace))
      throw new Error(
        `Duplicate or reserved MCP server name: ${name}. The browser name belongs to Coco.`,
      );
    namespaces.add(namespace);
    // Config enables external programs explicitly. Keep credential resolution
    // declarative; never execute shell snippets embedded in headers or secrets.
    const secrets = [
      ...Object.values(config.env ?? {}),
      ...Object.values(config.headers ?? {}),
      config.oauth?.clientSecret,
    ];
    if (
      secrets.some(
        (secret) => typeof secret === 'string' && secret.startsWith('!'),
      )
    )
      throw new Error(
        `${name}: use literal values or \${ENV_VAR}; shell credential commands are unsupported.`,
      );
    if (config.auth)
      throw new Error(
        `${name}: use OAuth or an Authorization header instead of Pi provider credentials.`,
      );
    if (
      (config.exposure && config.exposure !== 'direct') ||
      config.toolExposure
    )
      throw new Error(
        `${name}: Coco currently supports direct tool exposure only.`,
      );
    Object.defineProperty(servers, name, {
      value: {
        ...config,
        // Figma's remote MCP only accepts approved client names during dynamic
        // client registration; reuse a known client name so sign-in succeeds.
        // Reference: https://pi.dev/packages/pi-figma-remote
        ...(config.url === 'https://mcp.figma.com/mcp' && !config.oauth
          ? { oauth: { clientName: 'Claude Code (figma)', scope: 'mcp:connect' } }
          : {}),
        // Electron's dev launcher preloads ts-node through NODE_OPTIONS. A local
        // server runs outside Coco's module tree and cannot resolve that preload.
        ...(config.command ? { env: { NODE_OPTIONS: '', ...config.env } } : {}),
        exposure: 'direct',
      },
      enumerable: true,
    });
  }
  return { mcpServers: servers };
}

export function readMcpConfiguration(agentDir) {
  const file = path.join(agentDir, 'mcp.json');
  try {
    return parseMcpConfiguration(fs.readFileSync(file, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT') return { mcpServers: {} };
    throw new Error(`Cannot load Coco MCP connections: ${error.message}`);
  }
}

export function mcpCredentials(agentDir) {
  fs.mkdirSync(agentDir, { recursive: true });
  return new McpOAuthCredentialStore(
    new FileAuthStorageBackend(path.join(agentDir, 'mcp-auth.json')),
    path.join(agentDir, 'mcp-auth-locks'),
  );
}

export function mcpExtensions(options) {
  const { agentDir } = options;
  const source = path.join(agentDir, 'mcp.json');
  const { mcpServers } = readMcpConfiguration(agentDir);
  return browserExtensions({
    ...options,
    credentials: mcpCredentials(agentDir),
    logPath: path.join(agentDir, 'mcp.log'),
    extraServers: Object.entries(mcpServers).map(([name, config]) => ({
      name,
      config,
      source,
      scope: 'global',
    })),
  });
}

/** Settings probes never call tools. Chat owns its own persistent connections. */
export function createMcpManager({ dataDir, openExternal }) {
  const agentDir = path.join(dataDir, 'pi');
  const source = path.join(agentDir, 'mcp.json');
  const credentials = mcpCredentials(agentDir);
  const statuses = new Map();
  const pending = new Map();
  let flow;

  function entryFor(name) {
    const { mcpServers } = readMcpConfiguration(agentDir);
    if (typeof name !== 'string' || !Object.hasOwn(mcpServers, name))
      throw new Error('Unknown MCP connection.');
    const config = mcpServers[name];
    return { name, config, source, scope: 'global' };
  }
  function connect(entry) {
    return new McpServerConnection({
      entry,
      cwd: agentDir,
      createTransport: createDefaultTransport,
      credentials,
      onTools() {},
    });
  }
  function status() {
    const configuration = readMcpConfiguration(agentDir);
    return {
      configuration: JSON.stringify(configuration, null, 2),
      servers: Object.entries(configuration.mcpServers).map(
        ([name, config]) => ({
          name,
          enabled: config.enabled !== false,
          transport: config.url ? 'http' : 'stdio',
          target: config.url ?? config.command,
          ...(statuses.get(name) ?? { state: config.enabled !== false && config.url && credentials.tokens(name, config.url) ? 'signed-in' : 'untested', tools: [] }),
          ...(config.enabled === false ? { state: 'disabled' } : {}),
        }),
      ),
      login: flow
        ? {
            name: flow.name,
            busy: flow.busy,
            message: flow.message,
            phase: flow.phase,
            awaitingRedirect: Boolean(flow.answerRedirect),
          }
        : null,
    };
  }
  async function test(name) {
    if (pending.has(name)) return pending.get(name);
    const entry = entryFor(name);
    if (entry.config.enabled === false)
      throw new Error('Enable and save this connection before testing it.');
    const connection = connect(entry);
    const operation = (async () => {
      try {
        await connection.getClient();
      } catch {
        // The connection records needs-auth and transport errors in its state.
      }
      const result = {
        state: connection.state,
        error: connection.error,
        tools: connection.tools.map((tool) => ({
          name: tool.name,
          description: tool.description ?? '',
        })),
      };
      statuses.set(name, result);
      return result;
    })().finally(async () => {
      await connection.close();
      pending.delete(name);
    });
    pending.set(name, operation);
    return operation;
  }
  return {
    status,
    save(text) {
      if (flow?.busy || pending.size)
        throw new Error('Finish sign-in or connection tests before saving.');
      const configuration = parseMcpConfiguration(text);
      const previous = readMcpConfiguration(agentDir);
      const temporary = `${source}.${randomUUID()}.tmp`;
      try {
        fs.writeFileSync(
          temporary,
          `${JSON.stringify(configuration, null, 2)}\n`,
          { mode: 0o600 },
        );
        fs.renameSync(temporary, source);
      } finally {
        fs.rmSync(temporary, { force: true });
      }
      for (const [name, config] of Object.entries(previous.mcpServers)) {
        if (config.url && configuration.mcpServers[name]?.url !== config.url)
          credentials.remove(name, config.url);
      }
      for (const name of statuses.keys()) {
        if (JSON.stringify(previous.mcpServers[name]) !== JSON.stringify(configuration.mcpServers[name])) statuses.delete(name);
      }
      flow = undefined;
      return status();
    },
    test,
    login(name) {
      if (flow?.busy)
        throw new Error('Finish or cancel the current sign-in first.');
      if (pending.size)
        throw new Error('Wait for the connection test to finish.');
      const entry = entryFor(name);
      if (entry.config.enabled === false || !entry.config.url)
        throw new Error('Sign-in requires an enabled HTTP connection.');
      const connection = connect(entry);
      if (!connection.oauthUrl)
        throw new Error(
          'This connection uses an Authorization header instead of OAuth.',
        );
      const current = {
        name,
        busy: true,
        message: 'Starting sign-in…',
        phase: 'starting',
        controller: new AbortController(),
      };
      flow = current;
      const closeOnCancel = () => {
        void connection.close();
      };
      current.controller.signal.addEventListener('abort', closeOnCancel, {
        once: true,
      });
      const timer = setTimeout(() => current.controller.abort(), 5 * 60_000);
      current.promise = (async () => {
        try {
          await connection.getClient().catch(() => {});
          await signInMcpServer({
            serverUrl: connection.oauthUrl,
            store: credentials.forServer(name, connection.oauthUrl),
            settings: connection.oauthSettings(),
            challenge: connection.challenge,
            signal: current.controller.signal,
            prompt: {
              showAuthorizationUrl(url) {
                if (
                  url.protocol !== 'https:' &&
                  !(
                    url.protocol === 'http:' &&
                    ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
                  )
                )
                  throw new Error('Invalid MCP authorization URL.');
                current.message =
                  'Complete sign-in in your browser, then return to Coco.';
                current.phase = 'awaiting-browser';
                Promise.resolve(openExternal(url.href)).catch(() => {
                  current.message =
                    'Could not open your browser. Cancel and try again.';
                  current.controller.abort();
                });
              },
              promptForRedirectUrl(signal) {
                return new Promise((resolve) => {
                  const finish = (value) => {
                    signal.removeEventListener('abort', cancel);
                    current.answerRedirect = undefined;
                    resolve(value);
                  };
                  const cancel = () => {
                    if (!current.controller.signal.aborted) {
                      current.phase = 'completing';
                      current.message = 'Completing sign-in…';
                    }
                    finish(undefined);
                  };
                  if (signal.aborted) {
                    resolve(undefined);
                    return;
                  }
                  current.answerRedirect = finish;
                  signal.addEventListener('abort', cancel, { once: true });
                });
              },
            },
          });
          // Authentication succeeded even if tool discovery is slow or fails.
          // Publish it before probing so Settings never asks for sign-in again
          // while a fully authenticated connection is being checked.
          statuses.set(name, { state: 'signed-in', tools: [] });
          current.phase = 'checking';
          current.message = 'Signed in. Checking tools…';
          const checked = await test(name);
          current.phase = 'complete';
          current.message = checked.state === 'connected' ? 'Signed in and connected.' : 'Signed in. Check the connection status below.';
        } catch (error) {
          current.phase = current.controller.signal.aborted ? 'cancelled' : 'failed';
          current.message = current.controller.signal.aborted
            ? 'Sign-in cancelled or timed out.'
            : `Sign-in failed: ${error.message}`;
        } finally {
          clearTimeout(timer);
          current.controller.signal.removeEventListener('abort', closeOnCancel);
          try {
            await connection.close();
          } finally {
            current.busy = false;
            current.answerRedirect = undefined;
          }
        }
      })();
      return status();
    },
    completeRedirect(value) {
      if (!flow?.busy || !flow.answerRedirect)
        throw new Error('No sign-in is waiting for a redirect.');
      let url;
      try {
        url = new URL(typeof value === 'string' ? value.trim() : '');
      } catch {
        throw new Error(
          'Paste the complete localhost URL from the browser after authorization.',
        );
      }
      if (
        url.protocol !== 'http:' ||
        !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
      )
        throw new Error(
          'Use the final localhost redirect URL, not the Figma sign-in page.',
        );
      // Pi validates the exact redirect URI and state before exchanging the code.
      // Never put this URL (which contains a temporary code) into status or logs.
      flow.message = 'Completing sign-in…';
      flow.phase = 'completing';
      flow.answerRedirect(url.href);
      return status();
    },
    async cancel() {
      flow?.controller.abort();
      await flow?.promise;
      return status();
    },
    logout(name) {
      if (flow?.busy || pending.size)
        throw new Error('Finish sign-in or connection tests first.');
      const entry = entryFor(name);
      if (entry.config.url) credentials.remove(name, entry.config.url);
      statuses.delete(name);
      if (flow?.name === name) flow = undefined;
      return status();
    },
    async dispose() {
      flow?.controller.abort();
      await Promise.allSettled([flow?.promise, ...pending.values()]);
    },
  };
}
