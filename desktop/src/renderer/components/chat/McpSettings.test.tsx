import '@testing-library/jest-dom';
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import McpSettings from './McpSettings';
import type { McpConnectionStatus } from '../../../shared/mcp';

test('adds and saves a remote connection, tests tools, signs in, and disables it', async () => {
  let state: McpConnectionStatus = {
    configuration: '{"mcpServers":{}}',
    servers: [],
    login: null,
  };
  const invoke = jest.fn(async (_channel, action, payload) => {
    if (action === 'save') {
      state = {
        ...state,
        configuration: payload.configuration,
        servers: [
          {
            name: 'figma',
            target: 'https://mcp.figma.com/mcp',
            transport: 'http',
            enabled:
              JSON.parse(payload.configuration).mcpServers.figma.enabled !==
              false,
            state: 'untested',
            tools: [],
          },
        ],
      };
    }
    if (action === 'test')
      state = {
        ...state,
        servers: [
          {
            ...state.servers[0],
            state: 'connected',
            tools: [{ name: 'use_figma', description: 'Edit canvas' }],
          },
        ],
      };
    if (action === 'login')
      state = {
        ...state,
        login: { name: 'figma', busy: false, message: 'Signed in.' },
      };
    return state;
  });
  (window as any).electron = { ipcRenderer: { invoke } };
  render(<McpSettings />);
  fireEvent.click(screen.getByRole('button', { name: /Custom connection/ }));
  const name = screen.getByRole('textbox', { name: 'Name' });
  await waitFor(() => expect(name).toBeEnabled());
  fireEvent.change(name, { target: { value: 'figma' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'Server URL' }), {
    target: { value: 'https://mcp.figma.com/mcp' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Add connection' }));
  const testButton = await screen.findByRole('button', {
    name: 'Test connection',
  });
  await waitFor(() => expect(testButton).toBeEnabled());
  fireEvent.click(testButton);
  fireEvent.click(
    await screen.findByRole('button', { name: /Connected · 1 tools?/ }),
  );
  expect(await screen.findByText('use_figma')).toBeInTheDocument();
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
  expect(await screen.findByText('Figma: Signed in.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Disable' }));
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Enable' })).toBeEnabled(),
  );
  expect(JSON.parse(state.configuration).mcpServers.figma.enabled).toBe(false);
  expect(
    screen.getByRole('button', { name: 'Test connection' }),
  ).toBeDisabled();
});

test('browses many tools with individually collapsed descriptions', async () => {
  const description = 'Generate a screenshot for a selected node. '.repeat(80);
  const tools = [
    { name: 'get_screenshot', description },
    ...Array.from({ length: 49 }, (_, index) => ({
      name: `design_tool_${index}`,
      description:
        index === 0 ? 'Inspect component properties' : 'Read design data',
    })),
  ];
  const state: McpConnectionStatus = {
    configuration: '{"mcpServers":{}}',
    servers: [
      {
        name: 'figma',
        enabled: true,
        transport: 'http',
        target: 'https://mcp.figma.com/mcp',
        state: 'connected',
        tools,
      },
    ],
    login: null,
  };
  (window as any).electron = {
    ipcRenderer: { invoke: jest.fn(async () => state) },
  };
  render(<McpSettings />);
  const toggle = await screen.findByRole('button', {
    name: 'Connected · 50 tools',
  });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(toggle);
  const panel = screen.getByRole('region', { name: 'Figma tools' });
  expect(panel.id).toBe(toggle.getAttribute('aria-controls'));
  const screenshot = within(panel)
    .getByText('get_screenshot')
    .closest('details')!;
  expect(screenshot).not.toHaveAttribute('open');
  const fullDescription = screenshot.querySelector('p')!;
  expect(fullDescription).not.toBeVisible();
  fireEvent.click(within(screenshot).getByText('get_screenshot'));
  expect(fullDescription).toBeVisible();
  expect(fullDescription.textContent).toBe(description);
  expect(within(panel).queryByRole('searchbox')).not.toBeInTheDocument();
  expect(within(panel).getByText('design_tool_0')).toBeVisible();
  expect(within(panel).getByRole('status')).toHaveTextContent('50 tools');
  fireEvent.click(toggle);
  expect(
    screen.queryByRole('region', { name: 'Figma tools' }),
  ).not.toBeInTheDocument();
});

test('an invalid draft stays editable and blocks saved-connection actions', async () => {
  const invoke = jest.fn(async (_channel, action) => {
    if (action === 'save') throw new Error('Invalid configuration');
    return { configuration: '{"mcpServers":{}}', servers: [], login: null };
  });
  (window as any).electron = { ipcRenderer: { invoke } };
  render(<McpSettings />);
  fireEvent.click(screen.getByRole('button', { name: /Custom connection/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Edit JSON' }));
  const editor = screen.getByRole('textbox', {
    name: 'Connection configuration (JSON)',
  });
  await waitFor(() => expect(editor).toBeEnabled());
  fireEvent.change(editor, { target: { value: '{' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save connections' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Invalid configuration',
  );
  expect(editor).toHaveValue('{');
  fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
  expect(editor).toHaveValue('{"mcpServers":{}}');
});

test('a pending sign-in accepts a private callback URL and unlocks controls after completion', async () => {
  const pending: McpConnectionStatus = {
    configuration:
      '{"mcpServers":{"figma":{"url":"https://mcp.figma.com/mcp"}}}',
    servers: [
      {
        name: 'figma',
        target: 'https://mcp.figma.com/mcp',
        transport: 'http',
        enabled: true,
        state: 'untested',
        tools: [],
      },
    ],
    login: {
      name: 'figma',
      busy: true,
      awaitingRedirect: true,
      message: 'Complete sign-in in your browser.',
    },
  };
  const invoke = jest.fn(async (_channel, action) =>
    action === 'complete-redirect'
      ? {
          ...pending,
          login: { name: 'figma', busy: false, message: 'Signed in.' },
        }
      : pending,
  );
  (window as any).electron = { ipcRenderer: { invoke } };
  render(<McpSettings />);
  expect(await screen.findByText('Sign in to Figma')).toBeVisible();
  const recovery = screen.getByText('Having trouble returning to Coco?');
  expect(recovery.closest('details')).not.toHaveAttribute('open');
  fireEvent.click(recovery);
  const callback = await screen.findByLabelText('Authorization callback URL');
  expect(callback).toHaveAttribute('type', 'password');
  expect(
    screen.getByRole('button', { name: 'Test connection' }),
  ).toBeDisabled();
  fireEvent.change(callback, {
    target: { value: 'http://127.0.0.1:1234/callback?code=private&state=test' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Complete sign-in' }));
  await waitFor(() =>
    expect(
      screen.getByRole('button', { name: 'Test connection' }),
    ).toBeEnabled(),
  );
  expect(
    screen.queryByRole('button', { name: 'Cancel sign-in' }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByLabelText('Authorization callback URL'),
  ).not.toBeInTheDocument();
});

test('browser sign-in refreshes on return and finishes through polling without restarting', async () => {
  jest.useFakeTimers();
  let state: McpConnectionStatus = {
    configuration:
      '{"mcpServers":{"figma":{"url":"https://mcp.figma.com/mcp"}}}',
    servers: [
      {
        name: 'figma',
        target: 'https://mcp.figma.com/mcp',
        transport: 'http',
        enabled: true,
        state: 'needs-auth',
        tools: [],
      },
    ],
    login: {
      name: 'figma',
      busy: true,
      phase: 'awaiting-browser',
      message: 'Complete sign-in in your browser.',
    },
  };
  const invoke = jest.fn(async () => state);
  (window as any).electron = { ipcRenderer: { invoke } };
  const view = render(<McpSettings />);
  try {
    await act(async () => {});
    expect(screen.getByText('Waiting for sign-in')).toBeVisible();
    state = {
      ...state,
      servers: [{ ...state.servers[0], state: 'signed-in' }],
      login: {
        name: 'figma',
        busy: true,
        phase: 'checking',
        message: 'Signed in. Checking tools…',
      },
    };
    await act(async () => {
      fireEvent(window, new Event('focus'));
    });
    expect(screen.getByText('Signed in to Figma')).toBeVisible();
    expect(screen.getByText('Checking available tools…')).toBeVisible();
    expect(
      screen.queryByRole('button', { name: 'Cancel sign-in' }),
    ).not.toBeInTheDocument();
    state = {
      ...state,
      servers: [
        {
          ...state.servers[0],
          state: 'connected',
          tools: [{ name: 'design', description: 'Read a design' }],
        },
      ],
      login: {
        name: 'figma',
        busy: false,
        phase: 'complete',
        message: 'Signed in and connected.',
      },
    };
    await act(async () => {
      jest.advanceTimersByTime(1000);
    });
    expect(screen.getByText('Signed in and connected.')).toBeVisible();
    expect(
      screen.getByRole('button', { name: 'Connected · 1 tool' }),
    ).toBeVisible();
    expect(
      screen.getByRole('button', { name: 'Test connection' }),
    ).toBeEnabled();
    expect(
      screen.queryByText('Checking available tools…'),
    ).not.toBeInTheDocument();
  } finally {
    view.unmount();
    jest.useRealTimers();
  }
});

test('Connect preserves custom entries and starts authorization when required', async () => {
  const existing = { internal: { command: 'my-server' } };
  const initial = {
    configuration: JSON.stringify({ mcpServers: existing }),
    servers: [],
    login: null,
  };
  const invoke = jest.fn(async (_channel: string, action: string) =>
    action === 'test'
      ? {
          ...initial,
          servers: [
            {
              name: 'linear',
              target: 'https://mcp.linear.app/mcp',
              state: 'needs-auth',
              tools: [],
            },
          ],
        }
      : initial,
  );
  (window as any).electron = { ipcRenderer: { invoke } };
  render(<McpSettings />);
  const connect = screen.getByRole('button', { name: 'Connect Linear' });
  await waitFor(() => expect(connect).toBeEnabled());
  expect(screen.queryByLabelText('Connection configuration (JSON)')).toBeNull();
  fireEvent.click(connect);
  await waitFor(() =>
    expect(invoke).toHaveBeenCalledWith('mcp-connections', 'login', {
      name: 'linear',
    }),
  );
  expect(invoke).toHaveBeenCalledWith('mcp-connections', 'save', {
    configuration: JSON.stringify({
      mcpServers: {
        ...existing,
        linear: { url: 'https://mcp.linear.app/mcp' },
      },
    }),
  });
});

test('shows email and project connections together without search', async () => {
  const invoke = jest.fn(async () => ({
    configuration: '{"mcpServers":{}}',
    servers: [],
    login: null,
  }));
  (window as any).electron = { ipcRenderer: { invoke } };
  render(<McpSettings />);
  expect(screen.queryByRole('searchbox')).toBeNull();
  expect(
    await screen.findByRole('button', { name: /Connect Gmail, Outlook/ }),
  ).toBeInTheDocument();
  expect(screen.getByText(/during Pipedream sign-in/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Connect Linear' })).toBeVisible();
});

test('saves a local command from the form alongside existing servers', async () => {
  const existing = { figma: { url: 'https://mcp.figma.com/mcp' } };
  const status = {
    configuration: JSON.stringify({ mcpServers: existing }),
    servers: [],
    login: null,
  };
  const invoke = jest.fn(async () => status);
  (window as any).electron = { ipcRenderer: { invoke } };
  render(<McpSettings />);
  fireEvent.click(screen.getByRole('button', { name: /Custom connection/ }));
  const transport = screen.getByLabelText('Transport');
  await waitFor(() => expect(transport).toBeEnabled());
  fireEvent.change(transport, { target: { value: 'stdio' } });
  fireEvent.change(screen.getByLabelText('Name'), {
    target: { value: 'premiere' },
  });
  fireEvent.change(screen.getByLabelText('Executable'), {
    target: { value: '/usr/bin/mcp' },
  });
  fireEvent.change(screen.getByLabelText('Arguments (JSON array)'), {
    target: { value: '["run","pr.py"]' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Add connection' }));
  await waitFor(() => expect(screen.queryByLabelText('Executable')).toBeNull());
  expect(invoke).toHaveBeenCalledWith('mcp-connections', 'save', {
    configuration: JSON.stringify({
      mcpServers: {
        ...existing,
        premiere: { command: '/usr/bin/mcp', args: ['run', 'pr.py'] },
      },
    }),
  });
});
