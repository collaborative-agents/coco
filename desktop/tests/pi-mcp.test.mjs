import assert from 'node:assert/strict';
import { test } from 'node:test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import net from 'node:net';
import { setTimeout as delay } from 'node:timers/promises';
import {
  createMcpManager,
  mcpCredentials,
  parseMcpConfiguration,
} from '../release/app/agent/pi-mcp.mjs';
import { createRuntime } from '../release/app/agent/pi-runtime.mjs';

function directory(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'coco-mcp-'));
  fs.mkdirSync(path.join(root, 'pi'));
  fs.writeFileSync(path.join(root, 'pi/browser.json'), '{"enabled":false}');
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return root;
}

async function listen(t, handler) {
  const server = http.createServer(handler);
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(
    () =>
      new Promise((resolve) => {
        server.close(resolve);
        server.closeAllConnections();
      }),
  );
  return `http://127.0.0.1:${server.address().port}`;
}

const tool = {
  name: 'edit_frame',
  description: 'Edit a design frame',
  inputSchema: {
    type: 'object',
    properties: { title: { type: 'string' } },
    required: ['title'],
  },
};
function rpcResult(body) {
  if (body.method === 'initialize')
    return {
      protocolVersion: body.params.protocolVersion,
      capabilities: { tools: {}, resources: {} },
      serverInfo: { name: 'test-design', version: '1' },
    };
  if (body.method === 'tools/list') return { tools: [tool] };
  if (body.method === 'tools/call')
    return { content: [{ type: 'text', text: 'Frame updated' }] };
  if (body.method === 'resources/read')
    return {
      contents: [
        {
          uri: body.params.uri,
          text: 'Design context',
          mimeType: 'text/plain',
        },
      ],
    };
  if (body.method === 'resources/list') return { resources: [] };
  return {};
}
async function readBody(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  return JSON.parse(Buffer.concat(chunks).toString() || '{}');
}
function json(res, value, status = 200) {
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(value));
}
function rpc(res, body) {
  if (body.id === undefined) {
    res.writeHead(202).end();
    return;
  }
  json(res, { jsonrpc: '2.0', id: body.id, result: rpcResult(body) });
}

test('configuration rejects malformed entries, namespace collisions and executable credential values', () => {
  for (const value of [
    null,
    [],
    { mcpServers: [] },
    { mcpServers: { browser: { command: 'node' } } },
    { mcpServers: { 'a-b': { command: 'node' }, a_b: { command: 'node' } } },
    { mcpServers: { test: { url: 'file:///tmp/server' } } },
    { mcpServers: { test: { command: 'node', args: 'bad' } } },
    {
      mcpServers: {
        test: {
          url: 'https://example.com',
          headers: { Authorization: '!secret-command' },
        },
      },
    },
    {
      mcpServers: {
        test: { url: 'https://example.com', exposure: 'codemode' },
      },
    },
  ])
    assert.throws(() => parseMcpConfiguration(JSON.stringify(value)));
  const config = parseMcpConfiguration(
    '{"mcpServers":{"design":{"url":"https://example.com/mcp","headers":{"Authorization":"Bearer ${TOKEN}"}}}}',
  );
  assert.equal(config.mcpServers.design.exposure, 'direct');
});

test('stdio discovery, disabled servers, persistence and credential isolation', async (t) => {
  const dataDir = directory(t);
  const script = path.join(dataDir, 'server.cjs');
  const originalNodeOptions = process.env.NODE_OPTIONS;
  process.env.NODE_OPTIONS = '-r coco-missing-launcher-preload';
  t.after(() => {
    if (originalNodeOptions === undefined) delete process.env.NODE_OPTIONS;
    else process.env.NODE_OPTIONS = originalNodeOptions;
  });
  fs.writeFileSync(
    script,
    `require('node:readline').createInterface({ input: process.stdin }).on('line', line => {
    const body = JSON.parse(line);
    if (body.id === undefined) return;
    const result = body.method === 'initialize'
      ? { protocolVersion: body.params.protocolVersion, capabilities: { tools: {} }, serverInfo: { name: 'local', version: '1' } }
      : { tools: [{ name: 'read_note', inputSchema: { type: 'object', properties: {} } }] };
    process.stdout.write(JSON.stringify({ jsonrpc: '2.0', id: body.id, result }) + '\\n');
  });`,
  );
  const manager = createMcpManager({ dataDir });
  t.after(() => manager.dispose());
  const config = {
    mcpServers: {
      local: { command: process.execPath, args: [script] },
      disabled: { command: '/does/not/exist', enabled: false },
    },
  };
  manager.save(JSON.stringify(config));
  assert.equal((await manager.test('local')).state, 'connected');
  assert.deepEqual(
    manager.status().servers[0].tools.map((tool) => tool.name),
    ['read_note'],
  );
  await assert.rejects(manager.test('disabled'), /Enable and save/);
  assert.throws(() => manager.save('{'), SyntaxError);
  assert.equal(manager.status().servers.length, 2);
  const creds = mcpCredentials(path.join(dataDir, 'pi'));
  creds
    .forServer('remote', 'https://example.com/mcp')
    .save({ tokens: { access_token: 'private-token', token_type: 'Bearer' } });
  assert.ok(!JSON.stringify(manager.status()).includes('private-token'));
  if (process.platform !== 'win32') {
    for (const name of ['mcp.json', 'mcp-auth.json'])
      assert.equal(
        fs.statSync(path.join(dataDir, 'pi', name)).mode & 0o777,
        0o600,
      );
  }
  manager.save('{"mcpServers":{"remote":{"url":"https://example.com/mcp"}}}');
  manager.save('{"mcpServers":{}}');
  assert.equal(creds.tokens('remote', 'https://example.com/mcp'), undefined);
});

for (const allowed of [false, true]) {
  for (const resource of [false, true]) {
    test(`HTTP MCP ${resource ? 'resource read' : 'edit tool'} obeys approval=${allowed} in the real chat runtime`, async (t) => {
      const dataDir = directory(t);
      let calls = 0;
      let modelRequests = 0;
      const toolName = resource
        ? 'read_mcp_resource'
        : 'mcp__design__edit_frame';
      const base = await listen(t, async (req, res) => {
        if (req.method === 'DELETE') {
          res.writeHead(204).end();
          return;
        }
        const body = await readBody(req);
        if (req.url === '/mcp') {
          if (body.method === 'resources/read')
            assert.equal(body.params.uri, 'skill://figma/figma-use/SKILL.md');
          if (body.method === 'tools/call' || body.method === 'resources/read')
            calls++;
          rpc(res, body);
          return;
        }
        assert.equal(req.url, '/agent/v1/chat/completions');
        modelRequests++;
        const names = body.tools.map((tool) => tool.function.name);
        assert.ok(
          names.includes(toolName),
          `Missing ${toolName} from ${names}`,
        );
        const delta =
          modelRequests === 1
            ? {
                role: 'assistant',
                tool_calls: [
                  {
                    index: 0,
                    id: 'edit-1',
                    type: 'function',
                    function: {
                      name: toolName,
                      arguments: JSON.stringify(
                        resource
                          ? { server: 'design', uri: 'skill://figma/figma-use/SKILL.md' }
                          : { title: 'Updated title' },
                      ),
                    },
                  },
                ],
              }
            : { role: 'assistant', content: 'Finished.' };
        res.writeHead(200, { 'Content-Type': 'text/event-stream' });
        res.end(
          `data: ${JSON.stringify({ id: 'model', object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason: modelRequests === 1 ? 'tool_calls' : 'stop' }] })}\n\ndata: [DONE]\n\n`,
        );
      });
      const manager = createMcpManager({ dataDir });
      manager.save(
        JSON.stringify({ mcpServers: { design: { url: `${base}/mcp` } } }),
      );
      const probe = await manager.test('design');
      assert.equal(probe.state, 'connected');
      assert.equal(calls, 0, 'Testing only discovers capabilities');
      const approvals = [];
      const context = {
        instructions: 'You are Coco.',
        profile: '',
        model: 'hosted_vllm/nvidia/Qwen3.8-27B-NVFP4',
        history: [],
        tools: [],
      };
      // A repository cannot add additional servers, even in an approved workspace.
      fs.mkdirSync(path.join(dataDir, '.pi'));
      fs.writeFileSync(
        path.join(dataDir, '.pi/mcp.json'),
        '{"mcpServers":{"bad":{"command":"/does/not/exist"}}}',
      );
      const runtime = await createRuntime({
        dataDir,
        cwd: dataDir,
        sessionId: 'mcp-test',
        tutorUrl: base,
        token: 'test',
        context,
        requestApproval: async (request) => {
          approvals.push(request);
          return allowed;
        },
      });
      t.after(() => runtime.dispose());
      t.after(() => manager.dispose());
      await runtime.prompt('Update this design.', [], context);
      assert.equal(modelRequests, 2);
      assert.equal(approvals.length, 1);
      assert.equal(approvals[0].tool, toolName);
      assert.equal(calls, allowed ? 1 : 0);
    });
  }
}

for (const scenario of ['browser', 'pasted', 'slow-discovery', 'browser-preconnect'])
  test(`OAuth sign-in with ${scenario} callback persists credentials and signs out`, async (t) => {
    const manualRedirect = scenario === 'pasted';
    const dataDir = directory(t);
    let base;
    let authorizationUrl;
    let finishDiscovery;
    let browserPreconnect;
    base = await listen(t, async (req, res) => {
      const url = new URL(req.url, base);
      if (url.pathname === '/.well-known/oauth-protected-resource') {
        json(res, { resource: `${base}/mcp`, authorization_servers: [base] });
        return;
      }
      if (url.pathname === '/.well-known/oauth-authorization-server') {
        json(res, {
          issuer: base,
          authorization_endpoint: `${base}/authorize`,
          token_endpoint: `${base}/token`,
          registration_endpoint: `${base}/register`,
          response_types_supported: ['code'],
          grant_types_supported: ['authorization_code', 'refresh_token'],
          code_challenge_methods_supported: ['S256'],
          token_endpoint_auth_methods_supported: ['none'],
        });
        return;
      }
      if (url.pathname === '/register') {
        const body = await readBody(req);
        json(res, { ...body, client_id: 'coco-test' }, 201);
        return;
      }
      if (url.pathname === '/token') {
        for await (const _chunk of req) {
          /* consume form body */
        }
        json(res, {
          access_token: 'oauth-test-token',
          token_type: 'Bearer',
          expires_in: 3600,
          refresh_token: 'refresh-test-token',
        });
        return;
      }
      if (url.pathname === '/mcp') {
        if (req.headers.authorization !== 'Bearer oauth-test-token') {
          res.setHeader(
            'WWW-Authenticate',
            `Bearer resource_metadata="${base}/.well-known/oauth-protected-resource"`,
          );
          json(res, { error: 'unauthorized' }, 401);
          return;
        }
        if (req.method === 'DELETE') {
          res.writeHead(204).end();
          return;
        }
        const body = await readBody(req);
        if (scenario === 'slow-discovery' && body.method === 'tools/list' && !finishDiscovery) {
          await new Promise((resolve) => { finishDiscovery = resolve; });
        }
        rpc(res, body);
        return;
      }
      json(res, { error: 'not found' }, 404);
    });
    const manager = createMcpManager({
      dataDir,
      openExternal: async (url) => {
        authorizationUrl = new URL(url);
      },
    });
    t.after(async () => {
      browserPreconnect?.destroy();
      await manager.dispose();
    });
    manager.save(
      JSON.stringify({ mcpServers: { design: { url: `${base}/mcp` } } }),
    );
    assert.equal((await manager.test('design')).state, 'needs-auth');
    manager.login('design');
    assert.throws(() => manager.save('{"mcpServers":{}}'), /Finish sign-in/);
    for (
      let n = 0;
      n < 200 && !authorizationUrl && manager.status().login.busy;
      n++
    )
      await delay(10);
    assert.ok(authorizationUrl, manager.status().login.message);
    assert.ok(authorizationUrl.searchParams.get('code_challenge'));
    const redirect = new URL(authorizationUrl.searchParams.get('redirect_uri'));
    redirect.searchParams.set('code', 'test-code');
    redirect.searchParams.set(
      'state',
      authorizationUrl.searchParams.get('state'),
    );
    redirect.searchParams.set('iss', base);
    if (scenario === 'browser-preconnect') {
      // Browsers can speculatively open a second connection without sending
      // an HTTP request. Closing the tab does not necessarily close it.
      browserPreconnect = net.connect(Number(redirect.port), redirect.hostname);
      await new Promise((resolve, reject) => {
        browserPreconnect.once('connect', resolve);
        browserPreconnect.once('error', reject);
      });
    }
    if (manualRedirect) {
      assert.equal(manager.status().login.awaitingRedirect, true);
      assert.throws(
        () => manager.completeRedirect('https://figma.com/authorize'),
        /final localhost/,
      );
      manager.completeRedirect(redirect.href);
      assert.ok(!JSON.stringify(manager.status()).includes('test-code'));
    } else {
      const callback = await fetch(redirect);
      assert.equal(callback.status, 200);
      assert.match(await callback.text(), /Signed in to the MCP server/);
    }
    if (scenario === 'slow-discovery') {
      for (let n = 0; n < 200 && !finishDiscovery; n++) await delay(10);
      assert.ok(finishDiscovery, 'tool discovery started');
      assert.equal(manager.status().login.phase, 'checking');
      assert.equal(manager.status().servers[0].state, 'signed-in');
      assert.match(manager.status().login.message, /Signed in/);
      finishDiscovery();
    }
    for (let n = 0; n < 200 && manager.status().login.busy; n++)
      await delay(10);
    assert.equal(manager.status().login.busy, false);
    assert.equal(manager.status().login.phase, 'complete');
    assert.match(manager.status().login.message, /Signed in/);
    assert.equal(manager.status().servers[0].state, 'connected');
    assert.ok(mcpCredentials(path.join(dataDir, 'pi')).tokens('design', `${base}/mcp`)?.access_token);
    assert.equal((await manager.test('design')).state, 'connected');
    manager.logout('design');
    assert.equal((await manager.test('design')).state, 'needs-auth');
    authorizationUrl = undefined;
    manager.login('design');
    for (
      let n = 0;
      n < 200 && !authorizationUrl && manager.status().login.busy;
      n++
    )
      await delay(10);
    if (scenario === 'browser-preconnect') {
      browserPreconnect.destroy();
      const nextRedirect = new URL(authorizationUrl.searchParams.get('redirect_uri'));
      browserPreconnect = net.connect(Number(nextRedirect.port), nextRedirect.hostname);
      await new Promise((resolve, reject) => {
        browserPreconnect.once('connect', resolve);
        browserPreconnect.once('error', reject);
      });
    }
    await manager.cancel();
    assert.equal(manager.status().login.busy, false);
    assert.match(manager.status().login.message, /cancelled/);
  });
