// Pi 1.5.0 exports the extension but not its management APIs. Keep access to
// those pinned SDK internals here, shared by Settings and the chat runtime.
const sdk = import.meta.resolve('@earendil-works/pi-coding-agent');
const [runtime, config, storage] = await Promise.all([
  import(new URL('./extensions/mcp/runtime.js', sdk).href),
  import(new URL('./core/mcp-servers.js', sdk).href),
  import(new URL('./core/auth-storage.js', sdk).href),
]);

export const {
  McpServerConnection,
  McpOAuthCredentialStore,
  createDefaultTransport,
  signInMcpServer,
} = runtime;
export const { validateMcpServerConfig } = config;
export const { FileAuthStorageBackend } = storage;
