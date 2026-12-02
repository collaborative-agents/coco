import ActionTooltip from './ActionTooltip';
import { presets } from './mcp-catalog';
import { useEffect, useState } from 'react';
import type { McpConnectionStatus } from '../../../shared/mcp';
import './McpSettings.css';

const emptyConfiguration = '{\n  "mcpServers": {}\n}';

const stateLabels: Record<string, string> = {
  connected: 'Connected',
  'needs-auth': 'Sign in required',
  failed: 'Connection failed',
  'signed-in': 'Signed in',
  untested: 'Not checked',
  disabled: 'Disabled',
};

const connectionIcons = {
  test: <path d="M2 12h5l3-8 4 16 3-8h5" />,
  signIn: (
    <>
      <path d="M14 14a6 6 0 1 0-4-4l-7 7v4h4v-3h3v-2Z" />
      <circle cx="16" cy="8" r="1" />
    </>
  ),
  signOut: (
    <path d="M10 4H5a1 1 0 0 0-1 1v14a1 1 0 0 0 1 1h5m5-13 5 5-5 5M9 12h11" />
  ),
  enabled: (
    <>
      <rect x="2" y="6" width="20" height="12" rx="6" />
      <circle cx="16" cy="12" r="3" fill="currentColor" />
    </>
  ),
  disabled: (
    <>
      <rect x="2" y="6" width="20" height="12" rx="6" />
      <circle cx="8" cy="12" r="3" />
    </>
  ),
  remove: <path d="M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7" />,
};

function ConnectionIcon({ name }: { name: keyof typeof connectionIcons }) {
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {connectionIcons[name]}
    </svg>
  );
}

function ConnectionTools({
  name,
  id,
  tools,
}: {
  name: string;
  id: string;
  tools: McpConnectionStatus['servers'][number]['tools'];
}) {
  return (
    <section className="mcp-tools" id={id} aria-label={`${name} tools`}>
      <div className="mcp-tools-header">
        <strong>Available tools</strong>
        <span role="status">
          {tools.length} {tools.length === 1 ? 'tool' : 'tools'}
        </span>
      </div>
      <div
        className="mcp-tools-list"
        role="region"
        aria-label="Tool descriptions"
        tabIndex={0}
      >
        {tools.map((tool) => (
          <details className="mcp-tool" key={tool.name}>
            <summary aria-label={tool.name}>
              <span className="mcp-tool-name">{tool.name}</span>
              <span className="mcp-tool-preview" aria-hidden="true">
                {tool.description || 'No description provided.'}
              </span>
            </summary>
            <p>{tool.description || 'No description provided.'}</p>
          </details>
        ))}
      </div>
    </section>
  );
}

export default function McpSettings() {
  const [status, setStatus] = useState<McpConnectionStatus | null>(null);
  const [draft, setDraft] = useState(emptyConfiguration);
  const [dirty, setDirty] = useState(false);
  const [jsonMode, setJsonMode] = useState(false);
  const [toolsFor, setToolsFor] = useState<string | null>(null);
  const [custom, setCustom] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [removedName, setRemovedName] = useState('');
  useEffect(() => {
    if (!removedName) return undefined;
    const timer = window.setTimeout(() => setRemovedName(''), 5000);
    return () => window.clearTimeout(timer);
  }, [removedName]);
  const [name, setName] = useState('');
  const [transport, setTransport] = useState('http');
  const [target, setTarget] = useState('');
  const [args, setArgs] = useState('[]');
  const [redirectUrl, setRedirectUrl] = useState('');

  const invoke = (action: string, payload = {}) =>
    window.electron.ipcRenderer.invoke(
      'mcp-connections',
      action,
      payload,
    ) as Promise<McpConnectionStatus>;

  useEffect(() => {
    let active = true;
    invoke('status')
      .then((next) => {
        if (!active) return;
        setStatus(next);
        setDraft(next.configuration);
      })
      .catch((reason) => {
        if (active) setError(reason.message);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    const refresh = () => {
      invoke('status')
        .then((next) => {
          if (active) setStatus(next);
        })
        .catch((reason) => {
          if (active) setError(reason.message);
        });
    };
    const timer = status?.login?.busy ? setInterval(refresh, 1000) : undefined;
    window.addEventListener('focus', refresh);
    return () => {
      active = false;
      clearInterval(timer);
      window.removeEventListener('focus', refresh);
    };
  }, [status?.login?.busy]);

  async function action(kind: string, payload = {}, success = '') {
    setBusy(true);
    setRemovedName('');
    setError('');
    setMessage('');
    try {
      const next = await invoke(kind, payload);
      setStatus(next);
      if (kind === 'save') {
        setDraft(next.configuration);
        setDirty(false);
      }
      setMessage(success);
      return true;
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : 'MCP connection action failed.',
      );
      return false;
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (!status?.login?.awaitingRedirect) setRedirectUrl('');
  }, [status?.login?.awaitingRedirect]);

  async function connectPreset(preset: (typeof presets)[number]) {
    if (!status || dirty) return;
    setBusy(true);
    setRemovedName('');
    setError('');
    setMessage(`Connecting to ${preset.title}…`);
    try {
      const config = JSON.parse(status.configuration);
      if (Object.hasOwn(config.mcpServers, preset.id))
        throw new Error('This name is already configured.');
      config.mcpServers[preset.id] = { url: preset.url };
      const saved = await invoke('save', {
        configuration: JSON.stringify(config),
      });
      setStatus(saved);
      setDraft(saved.configuration);
      const checked = await invoke('test', { name: preset.id });
      setStatus(checked);
      if (
        checked.servers.find((server) => server.name === preset.id)?.state ===
        'needs-auth'
      )
        setStatus(await invoke('login', { name: preset.id }));
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
      setMessage('');
    }
  }

  async function addConnection() {
    try {
      if (!/^[A-Za-z0-9_-]+$/.test(name) || name === 'browser')
        throw new Error(
          'Choose a server name using letters, numbers, underscores, or hyphens. The browser name is reserved.',
        );
      if (!target.trim()) throw new Error('Enter a server URL or executable.');
      const configuration = JSON.parse(draft);
      if (
        !configuration.mcpServers ||
        typeof configuration.mcpServers !== 'object' ||
        Array.isArray(configuration.mcpServers)
      )
        throw new Error('Include an mcpServers object.');
      if (Object.hasOwn(configuration.mcpServers, name))
        throw new Error('A connection with this name already exists.');
      const server =
        transport === 'http'
          ? { url: target.trim() }
          : { command: target.trim(), args: JSON.parse(args) };
      Object.defineProperty(configuration.mcpServers, name, {
        value: server,
        enumerable: true,
      });
      if (
        await action(
          'save',
          { configuration: JSON.stringify(configuration) },
          'Connection saved.',
        )
      ) {
        setName('');
        setTarget('');
        setArgs('[]');
        setCustom(false);
      }
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  const groups = new Map<string, typeof presets>();
  for (const preset of presets) {
    const group = groups.get(preset.category);
    if (group) group.push(preset);
    else groups.set(preset.category, [preset]);
  }
  const login = status?.login;
  const loginTarget = status?.servers.find(
    (server) => server.name === login?.name,
  )?.target;
  const loginPreset = presets.find((preset) => preset.url === loginTarget);
  const loginName = loginPreset?.title ?? login?.name;
  const signedIn = login?.phase === 'checking' || login?.phase === 'complete';
  const loginProgress =
    login?.phase === 'starting'
      ? 'Opening sign-in…'
      : login?.phase === 'completing'
        ? 'Completing sign-in…'
        : login?.phase === 'checking'
          ? 'Checking available tools…'
          : 'Waiting for sign-in';
  const figmaRegistrationDenied =
    loginTarget === 'https://mcp.figma.com/mcp' &&
    /dynamic client registration.*403/i.test(login?.message ?? '');
  const disabled = busy || Boolean(status?.login?.busy);
  return (
    <section
      className="workspace-settings-section local-settings mcp-settings"
      aria-labelledby="mcp-heading"
    >
      <header>
        <h2 id="mcp-heading">Connections</h2>
        <p className="settings-note">
          Manage the MCP servers available in Coco chat.
        </p>
      </header>
      {figmaRegistrationDenied ? (
        <div className="mcp-login-notice" role="alert">
          <strong>Figma declined this connection</strong>
          <p>
            Figma requires an approved MCP client. To use its remote tools now,
            open a client in the Figma MCP catalog.
          </p>
          <details>
            <summary>Technical details</summary>
            <p>{login?.message}</p>
          </details>
        </div>
      ) : login && (login.busy || signedIn) ? (
        <div className="mcp-auth-card" data-signed-in={signedIn}>
          <div className="mcp-auth-header">
            <span
              className="mcp-mark"
              data-service={loginPreset?.id}
              aria-hidden="true"
            >
              {loginName?.[0]}
            </span>
            <div className="mcp-auth-copy" role="status">
              <strong>
                {signedIn
                  ? `Signed in to ${loginName}`
                  : `Sign in to ${loginName}`}
              </strong>
              <p>
                {signedIn
                  ? 'You can close the browser tab. Your sign-in is saved.'
                  : 'Finish signing in in your browser, then return to Coco.'}
              </p>
              {login.busy ? (
                <span className="mcp-auth-status">
                  <span className="mcp-auth-spinner" aria-hidden="true" />
                  {loginProgress}
                </span>
              ) : (
                <span className="mcp-auth-status">{login.message}</span>
              )}
            </div>
            {!signedIn && (
              <button
                className="mcp-auth-button"
                type="button"
                disabled={busy}
                onClick={() => action('cancel')}
              >
                Cancel sign-in
              </button>
            )}
          </div>
          {!signedIn && login.awaitingRedirect && (
            <details className="mcp-auth-recovery">
              <summary>Having trouble returning to Coco?</summary>
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  const url = redirectUrl;
                  setRedirectUrl('');
                  void action('complete-redirect', { url });
                }}
              >
                <p id="mcp-redirect-help">
                  After authorizing, copy the final localhost URL from your
                  browser and paste it below. Keep this URL private.
                </p>
                <label htmlFor="mcp-redirect">Authorization callback URL</label>
                <input
                  id="mcp-redirect"
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  aria-describedby="mcp-redirect-help"
                  value={redirectUrl}
                  onChange={(event) => setRedirectUrl(event.target.value)}
                  disabled={busy}
                />
                <button
                  className="mcp-auth-button mcp-auth-primary"
                  type="submit"
                  disabled={busy || !redirectUrl.trim()}
                >
                  Complete sign-in
                </button>
              </form>
            </details>
          )}
        </div>
      ) : (
        login && (
          <p className="mcp-login-notice" role="status">
            {loginName}: {login.message}
          </p>
        )
      )}
      {!custom && message && <p role="status">{message}</p>}
      {!custom && error && (
        <p role="alert" className="settings-error">
          {error}
        </p>
      )}
      <div className="mcp-connections-heading">
        <h3 className="mcp-section-title">Your connections</h3>
        <span role="status" className="mcp-removal-status">
          {removedName && <><span aria-hidden="true">✓ </span>{removedName} removed</>}
        </span>
      </div>
      {!status && !error && <p role="status">Loading connections…</p>}
      {status?.servers.length === 0 && (
        <p className="mcp-empty">
          Your connected tools will appear here. Choose a service below to get
          started.
        </p>
      )}
      {status?.servers.map((server) => {
        const preset = presets.find((item) => item.url === server.target);
        return (
          <article className="mcp-connection" key={server.name}>
            <div className="mcp-row">
              <span
                className="mcp-mark"
                data-service={preset?.id}
                aria-hidden="true"
              >
                {preset?.title[0] ?? '⌘'}
              </span>
              <div className="mcp-copy">
                <strong>{preset?.title ?? server.name}</strong>
                <small>
                  {preset && server.name !== preset.id
                    ? server.name + ' · '
                    : ''}
                  {server.target}
                </small>
              </div>
              <div className="mcp-controls">
                <button
                  className="mcp-state"
                  type="button"
                  data-state={server.state}
                  disabled={!server.tools.length}
                  aria-expanded={
                    server.tools.length ? toolsFor === server.name : undefined
                  }
                  aria-controls={
                    server.tools.length ? `mcp-tools-${server.name}` : undefined
                  }
                  title={
                    server.tools.length
                      ? toolsFor === server.name
                        ? 'Hide available tools'
                        : 'Show available tools'
                      : 'Last connection check'
                  }
                  onClick={() =>
                    setToolsFor(toolsFor === server.name ? null : server.name)
                  }
                >
                  {stateLabels[server.state] ?? server.state}
                  {server.state === 'connected' &&
                    ` · ${server.tools.length} ${server.tools.length === 1 ? 'tool' : 'tools'}`}
                  {server.tools.length > 0 && (
                    <svg
                      className="mcp-tools-chevron"
                      width="12"
                      height="12"
                      viewBox="0 0 16 16"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.5"
                      aria-hidden="true"
                    >
                      <path d="m4 6 4 4 4-4" />
                    </svg>
                  )}
                </button>
                <div
                  className="mcp-row-actions"
                  role="group"
                  aria-label={`Actions for ${server.name}`}
                >
                  <ActionTooltip label="Test connection">
                    <button
                      aria-label="Test connection"
                      type="button"
                      disabled={disabled || dirty || !server.enabled}
                      onClick={() => action('test', { name: server.name })}
                    >
                      <ConnectionIcon name="test" />
                    </button>
                  </ActionTooltip>
                  {server.transport === 'http' && (
                    <>
                      <ActionTooltip label="Sign in to this connection">
                        <button
                          aria-label="Sign in"
                          type="button"
                          disabled={disabled || dirty || !server.enabled}
                          onClick={() => action('login', { name: server.name })}
                        >
                          <ConnectionIcon name="signIn" />
                        </button>
                      </ActionTooltip>
                      <ActionTooltip label="Sign out of this connection">
                        <button
                          aria-label="Sign out"
                          type="button"
                          disabled={disabled || dirty}
                          onClick={() =>
                            action(
                              'logout',
                              { name: server.name },
                              'Signed out. The next chat request will use the updated credentials.',
                            )
                          }
                        >
                          <ConnectionIcon name="signOut" />
                        </button>
                      </ActionTooltip>
                    </>
                  )}
                  <ActionTooltip
                    label={
                      server.enabled
                        ? 'Disable connection'
                        : 'Enable connection'
                    }
                  >
                    <button
                      aria-label={server.enabled ? 'Disable' : 'Enable'}
                      type="button"
                      disabled={disabled || dirty}
                      onClick={() => {
                        const configuration = JSON.parse(status.configuration);
                        configuration.mcpServers[server.name].enabled =
                          !server.enabled;
                        void action(
                          'save',
                          { configuration: JSON.stringify(configuration) },
                          'Connection updated for the next chat request.',
                        );
                      }}
                    >
                      <ConnectionIcon
                        name={server.enabled ? 'enabled' : 'disabled'}
                      />
                    </button>
                  </ActionTooltip>
                  <ActionTooltip label="Remove connection">
                    <button
                      aria-label="Remove"
                      type="button"
                      disabled={disabled || dirty}
                      onClick={async () => {
                        const configuration = JSON.parse(status.configuration);
                        delete configuration.mcpServers[server.name];
                        const saved = await action('save', {
                          configuration: JSON.stringify(configuration),
                        });
                        if (saved) setRemovedName(preset?.title ?? server.name);
                      }}
                    >
                      <ConnectionIcon name="remove" />
                    </button>
                  </ActionTooltip>
                </div>
              </div>
            </div>
            {server.error && <p className="settings-error">{server.error}</p>}
            {server.tools.length > 0 && toolsFor === server.name && (
              <ConnectionTools
                name={preset?.title ?? server.name}
                id={`mcp-tools-${server.name}`}
                tools={server.tools}
              />
            )}
          </article>
        );
      })}
      <h3 className="mcp-section-title">Available connections</h3>
      {Array.from(groups, ([category, entries]) => (
        <section
          className="mcp-catalog-group"
          key={category}
          aria-label={category}
        >
          <h4>{category}</h4>
          <div className="mcp-catalog">
            {entries.map((preset) => {
              const saved = status?.servers.some(
                (server) =>
                  server.target === preset.url || server.name === preset.id,
              );
              return (
                <div className="mcp-row" key={preset.id}>
                  <span
                    className="mcp-mark"
                    data-service={preset.id}
                    aria-hidden="true"
                  >
                    {preset.title[0]}
                  </span>
                  <div className="mcp-copy">
                    <strong>{preset.title}</strong>
                    <small>{preset.description}</small>
                  </div>
                  <button
                    className="mcp-connect"
                    type="button"
                    aria-label={`${saved ? 'Configured' : 'Connect'} ${preset.title}`}
                    disabled={!status || disabled || dirty || saved}
                    onClick={() => connectPreset(preset)}
                  >
                    {saved ? 'Added' : 'Connect'}
                  </button>
                </div>
              );
            })}
          </div>
        </section>
      ))}
      <div className="mcp-custom-card">
        <button
          className="mcp-custom-toggle"
          type="button"
          aria-expanded={custom}
          onClick={() => setCustom(!custom)}
        >
          Custom connection <span aria-hidden="true">{custom ? '−' : '+'}</span>
        </button>
        {dirty && !custom && (
          <p role="status">
            Open Custom connection to save or discard your draft.
          </p>
        )}
        {custom && (
          <div className="mcp-custom">
            <div
              className="mcp-mode"
              role="group"
              aria-label="Configuration method"
            >
              <button
                type="button"
                aria-pressed={!jsonMode}
                disabled={dirty}
                onClick={() => setJsonMode(false)}
              >
                Setup form
              </button>
              <button
                type="button"
                aria-pressed={jsonMode}
                onClick={() => setJsonMode(true)}
              >
                Edit JSON
              </button>
            </div>
            {!jsonMode ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  void addConnection();
                }}
              >
                <fieldset disabled={disabled || !status}>
                  <div className="mcp-form-pair">
                    <label>
                      Name
                      <input
                        value={name}
                        onChange={(event) => setName(event.target.value)}
                        placeholder="my-server"
                      />
                    </label>
                    <label>
                      Transport
                      <select
                        value={transport}
                        onChange={(event) => setTransport(event.target.value)}
                      >
                        <option value="http">Streamable HTTP</option>
                        <option value="stdio">Local command (stdio)</option>
                      </select>
                    </label>
                  </div>
                  <label>
                    {transport === 'http' ? 'Server URL' : 'Executable'}
                    <input
                      value={target}
                      onChange={(event) => setTarget(event.target.value)}
                      placeholder={
                        transport === 'http'
                          ? 'https://example.com/mcp'
                          : '/absolute/path/to/server'
                      }
                    />
                  </label>
                  {transport === 'stdio' && (
                    <label>
                      Arguments (JSON array)
                      <input
                        value={args}
                        onChange={(event) => setArgs(event.target.value)}
                        placeholder='["--option", "value"]'
                      />
                    </label>
                  )}
                  <button
                    className="mcp-primary"
                    type="submit"
                    disabled={!name.trim() || !target.trim()}
                  >
                    Add connection
                  </button>
                </fieldset>
              </form>
            ) : (
              <div className="mcp-json">
                <label htmlFor="mcp-configuration">
                  Connection configuration (JSON)
                </label>
                <textarea
                  id="mcp-configuration"
                  spellCheck={false}
                  rows={6}
                  value={draft}
                  disabled={disabled || !status}
                  onChange={(event) => {
                    setDraft(event.target.value);
                    setDirty(true);
                  }}
                />
                <p className="settings-note">
                  Edit all servers here, including headers, environment
                  variables, and OAuth settings.
                </p>
                <div className="mcp-form-actions">
                  <button
                    className="mcp-primary"
                    type="button"
                    disabled={disabled || !dirty || !status}
                    onClick={() =>
                      action(
                        'save',
                        { configuration: draft },
                        'Saved. Changes apply on the next chat request.',
                      )
                    }
                  >
                    Save connections
                  </button>
                  <button
                    type="button"
                    disabled={disabled || !dirty || !status}
                    onClick={() => {
                      setDraft(status!.configuration);
                      setDirty(false);
                      setError('');
                      setMessage('');
                    }}
                  >
                    Discard changes
                  </button>
                </div>
              </div>
            )}
            {message && <p role="status">{message}</p>}
            {error && (
              <p role="alert" className="settings-error">
                {error}
              </p>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
