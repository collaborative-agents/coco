import fs from 'fs';
import path from 'path';
import { createHash } from 'crypto';
import { app, ipcMain, shell } from 'electron';
import { loadPiRuntime } from './pi-runtime-loader';

/** Also invalidates existing chat runtimes after credentials change. */
export function mcpRevision(dataDir: string): string {
  const hash = createHash('sha256');
  for (const name of ['mcp.json', 'mcp-auth.json']) {
    hash.update(name);
    try {
      hash.update(fs.readFileSync(path.join(dataDir, 'pi', name)));
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
    }
  }
  return hash.digest('hex');
}

export function registerMcpConnections(
  busy: () => boolean,
  reset: () => Promise<void>,
) {
  let manager: Promise<any> | undefined;
  let owner: number | undefined;
  const getManager = () => {
    manager ??= (async () => {
      const file = path.join(
        app.getAppPath(),
        ...(app.isPackaged ? [] : ['release', 'app']),
        'agent',
        'pi-mcp.mjs',
      );
      const mod = await loadPiRuntime(file);
      return mod.createMcpManager({
        dataDir: app.getPath('userData'),
        openExternal: (url: string) => shell.openExternal(url),
      });
    })().catch((error) => {
      manager = undefined;
      throw error;
    });
    return manager;
  };
  ipcMain.handle('mcp-connections', async (event, action, payload = {}) => {
    const client = await getManager();
    if (action === 'status') return client.status();
    if (action === 'cancel' || action === 'complete-redirect') {
      if (owner !== event.sender.id)
        throw new Error('Sign-in belongs to another window.');
      return action === 'cancel'
        ? client.cancel()
        : client.completeRedirect(payload.url);
    }
    if (busy())
      throw new Error(
        'Stop active agent runs before changing or testing MCP connections.',
      );
    if (action === 'save') {
      const result = client.save(payload.configuration);
      await reset();
      return result;
    }
    if (action === 'test') {
      await client.test(payload.name);
      return client.status();
    }
    if (action === 'logout') {
      const result = client.logout(payload.name);
      await reset();
      return result;
    }
    if (action === 'login') {
      const result = client.login(payload.name);
      const sender = event.sender.id;
      if (owner !== sender)
        event.sender.once('destroyed', () => {
          if (owner === sender) {
            owner = undefined;
            void client.cancel();
          }
        });
      owner = sender;
      return result;
    }
    throw new Error('Unknown MCP connection action.');
  });
  app.on('before-quit', () => {
    if (manager) void manager.then((client) => client.dispose());
  });
}
