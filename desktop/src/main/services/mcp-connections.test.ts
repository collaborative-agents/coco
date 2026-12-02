/** @jest-environment node */
import { ipcMain } from 'electron';
import { loadPiRuntime } from './pi-runtime-loader';
import { registerMcpConnections } from './mcp-connections';

jest.mock('electron', () => ({
  app: {
    getPath: () => '/tmp/coco-mcp-host',
    getAppPath: () => '/app',
    on: jest.fn(),
  },
  ipcMain: { handle: jest.fn() },
  shell: { openExternal: jest.fn() },
}));
jest.mock('./pi-runtime-loader', () => ({ loadPiRuntime: jest.fn() }));

test('busy runs block connection mutations and probes; saving and sign-out close idle runtimes', async () => {
  const client = {
    status: jest.fn(() => ({ servers: [] })),
    save: jest.fn(() => ({ servers: [] })),
    test: jest.fn(),
    logout: jest.fn(),
    login: jest.fn(),
    cancel: jest.fn(),
    completeRedirect: jest.fn(),
  };
  jest
    .mocked(loadPiRuntime)
    .mockResolvedValue({ createMcpManager: () => client });
  let busy = true;
  const reset = jest.fn(async () => {});
  registerMcpConnections(() => busy, reset);
  const handle = jest.mocked(ipcMain.handle).mock.calls.at(-1)![1];
  const event = { sender: { id: 1, once: jest.fn() } } as any;
  await expect(handle(event, 'status')).resolves.toEqual({ servers: [] });
  for (const action of ['save', 'test', 'login', 'logout'])
    await expect(handle(event, action, { name: 'design' })).rejects.toThrow(
      'Stop active agent runs',
    );
  expect(client.save).not.toHaveBeenCalled();
  expect(client.test).not.toHaveBeenCalled();
  busy = false;
  await handle(event, 'save', { configuration: '{"mcpServers":{}}' });
  await handle(event, 'logout', { name: 'design' });
  expect(reset).toHaveBeenCalledTimes(2);
  await handle(event, 'login', { name: 'design' });
  await expect(
    handle({ sender: { id: 2 } } as any, 'complete-redirect', {
      url: 'private',
    }),
  ).rejects.toThrow('another window');
  await handle(event, 'complete-redirect', { url: 'private' });
  expect(client.completeRedirect).toHaveBeenCalledWith('private');
  await expect(handle({ sender: { id: 2 } } as any, 'cancel')).rejects.toThrow(
    'another window',
  );
  await handle(event, 'cancel');
  expect(client.cancel).toHaveBeenCalledTimes(1);
});
