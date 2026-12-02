// Pi 1.5.0 exports the extension but not its management APIs. Keep access to
// those pinned SDK internals here, shared by Settings and the chat runtime.
const sdk = import.meta.resolve('@earendil-works/pi-coding-agent');
const [runtime, config, storage] = await Promise.all([
  import(new URL('./extensions/mcp/runtime.js', sdk).href),
  import(new URL('./core/mcp-servers.js', sdk).href),
  import(new URL('./core/auth-storage.js', sdk).href),
]);

// Pi 1.5.0's callback close() waits for every browser socket to end. Browsers
// can leave speculative TCP connections open without sending an HTTP request;
// server.close() does not reap those, even after tokens have been saved. Bound
// teardown of this one-use local server, allowing the success page to flush
// first. Keep the SDK's callback, state, PKCE, and token validation intact.
const { OAuthCallbackServer } = await import('@earendil-works/pi-mcp/oauth');
const closeCallbackServer = OAuthCallbackServer.prototype.close;
OAuthCallbackServer.prototype.close = async function close() {
  const timer = setTimeout(() => this.server.closeAllConnections(), 250);
  timer.unref();
  try {
    return await closeCallbackServer.call(this);
  } finally {
    clearTimeout(timer);
  }
};

export const {
  McpServerConnection,
  McpOAuthCredentialStore,
  createDefaultTransport,
  signInMcpServer,
} = runtime;
export const { validateMcpServerConfig } = config;
export const { FileAuthStorageBackend } = storage;
