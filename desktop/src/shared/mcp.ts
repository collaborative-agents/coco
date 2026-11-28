export interface McpConnectionStatus {
  configuration: string;
  servers: {
    name: string;
    enabled: boolean;
    transport: 'http' | 'stdio';
    target: string;
    state: string;
    error?: string;
    tools: { name: string; description: string }[];
  }[];
  login: {
    name: string;
    busy: boolean;
    message: string;
    phase?:
      | 'starting'
      | 'awaiting-browser'
      | 'completing'
      | 'checking'
      | 'complete'
      | 'failed'
      | 'cancelled';
    awaitingRedirect?: boolean;
  } | null;
}
