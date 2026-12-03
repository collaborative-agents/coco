import { useEffect, useState } from 'react';
import SettingsToggle from './SettingsToggle';
import useScreenHistorySettings from '../../services/screen-history-settings';

export default function ScreenHistorySettings() {
  const history = useScreenHistorySettings();
  const [usage, setUsage] = useState<{
    bytes: number | null;
    residentMiB: number | null;
    state?: string;
    root: string;
    shared: boolean;
    error?: string;
  }>();
  const [choiceError, setChoiceError] = useState('');
  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const value =
          await window.electron?.ipcRenderer.invoke('get-history-usage');
        if (active) setUsage(value as typeof usage);
      } catch {
        if (active) setUsage(undefined);
      }
    }
    void refresh();
    const timer = setInterval(refresh, 3000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);
  async function choose(shared: boolean) {
    try {
      await window.electron.ipcRenderer.invoke(
        'choose-history-service',
        shared,
      );
      setChoiceError('');
    } catch {
      setChoiceError('Could not update the StreamEmbed history source.');
    }
  }
  return (
    <section
      className="workspace-settings-section"
      aria-labelledby="screen-history-heading"
    >
      <h2 id="screen-history-heading" className="settings-heading">
        Screenshot history
      </h2>
      <SettingsToggle
        id="screen-history-enabled"
        title="Save searchable screenshot history"
        checked={history.enabled === true}
        disabled={history.enabled === null || history.saving}
        onChange={(enabled) => void history.update(enabled)}
      />
      <details className="settings-note">
        <summary>About indexing and memory usage</summary>
        <p>
          Keep screenshots and embeddings locally so Coco can recall details
          from past screens. Indexing continues while Coco sleeps. Turning this
          off stops new indexing and screenshot searches; saved history stays on
          this device.
        </p>
        <p>
          Allow about 6.5 GB of memory for one loaded StreamEmbed model. On
          macOS, Activity Monitor → Memory shows memory pressure and swap usage.
        </p>
      </details>
      {typeof usage?.bytes === 'number' && (
        <p className="settings-note">
          Saved embeddings: {(usage.bytes / 1048576).toFixed(1)} MiB in{' '}
          {usage.root}
        </p>
      )}
      {history.enabled && typeof usage?.residentMiB === 'number' && (
        <p className="settings-note">
          Indexer resident memory: {Math.round(usage.residentMiB)} MiB
        </p>
      )}
      {history.enabled && usage?.state === 'awaiting_service_choice' && (
        <p role="status">
          Coco detected a standalone StreamEmbed service and paused its own
          indexing. Use the service’s existing screenshots and capture settings
          for search?
          <button type="button" onClick={() => void choose(true)}>
            Use standalone history
          </button>
        </p>
      )}
      {history.enabled && usage?.state === 'using_service' && (
        <p>
          Searching standalone StreamEmbed history. The service manages capture
          independently.
        </p>
      )}
      {!history.enabled && usage?.shared && (
        <button type="button" onClick={() => void choose(false)}>
          Forget standalone history choice
        </button>
      )}
      {history.enabled && usage?.state === 'error' && (
        <p role="alert">{usage.error}</p>
      )}
      {choiceError && <p role="alert">{choiceError}</p>}
      {history.saving && (
        <p role="status" className="settings-note">
          Applying…
        </p>
      )}
      {history.error && (
        <p role="alert" className="settings-error">
          {history.error}
        </p>
      )}
    </section>
  );
}
