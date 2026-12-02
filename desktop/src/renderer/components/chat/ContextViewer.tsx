import ContextComposition from './ContextComposition';
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import type {
  AgentContextSnapshot,
  ContextCategory,
} from '../../../shared/agent-context';
import { S } from './styles';
import './ContextViewer.css';
import ActionTooltip from './ActionTooltip';

const number = (value: number) => Math.round(value).toLocaleString();

function Category({ category }: { category: ContextCategory }) {
  return (
    <details className="context-category">
      <summary>
        {category.label}
        <span>≈ {number(category.tokens)} tokens</span>
      </summary>
      {category.children?.map((child) => (
        <Category key={child.id} category={child} />
      ))}
      {category.entries?.map((entry, index) => (
        // Entries have no stable IDs; their order belongs to this snapshot.
        // eslint-disable-next-line react/no-array-index-key
        <div className="context-entry" key={index}>
          <div>
            {entry.breadcrumb.join(' › ')} · ≈ {number(entry.tokens)} tokens
          </div>
          <pre>{entry.text}</pre>
        </div>
      ))}
    </details>
  );
}

function ContextDialog({
  sessionId,
  onClose,
}: {
  sessionId: string | null;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [snapshot, setSnapshot] = useState<AgentContextSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    let disposed = false;
    setLoading(true);
    setError('');
    async function readContext() {
      try {
        const value = await window.electron?.ipcRenderer.invoke(
          'get-agent-context',
          sessionId,
        );
        if (!disposed) setSnapshot(value ?? null);
      } catch (reason) {
        if (!disposed)
          setError(reason instanceof Error ? reason.message : String(reason));
      } finally {
        if (!disposed) setLoading(false);
      }
    }
    readContext();
    return () => {
      disposed = true;
    };
  }, [sessionId]);
  return createPortal(
    <dialog
      ref={dialog}
      className="context-dialog"
      aria-labelledby="context-view-title"
      onCancel={onClose}
      onClose={onClose}
    >
      <header>
        <h2 id="context-view-title">What Coco Has as Context</h2>
        <button type="button" onClick={onClose} aria-label="Close context">
          ×
        </button>
      </header>
      <div className="context-body" aria-busy={loading}>
        {error && <p role="alert">Could not load context: {error}</p>}
        {!error && loading && <p role="status">Reading context…</p>}
        {!error && !loading && snapshot && (
          <>
            <ContextComposition snapshot={snapshot} />
            {snapshot.categories.map((category) => (
              <Category key={category.id} category={category} />
            ))}
          </>
        )}
        {!error && !loading && !snapshot && (
          <p>Send a message in this session to view its context.</p>
        )}
      </div>
    </dialog>,
    document.body,
  );
}

export default function ContextViewer({
  sessionId,
  sending = false,
}: {
  sending?: boolean;
  sessionId: string | null;
}) {
  const [percent, setPercent] = useState<number | null>(null);
  useEffect(() => {
    if (!sessionId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const usage = await window.electron?.ipcRenderer.invoke(
          'get-agent-context-usage',
          sessionId,
        );
        if (active)
          setPercent(
            Number.isFinite(usage?.tokens) && usage.contextWindow > 0
              ? (100 * usage.tokens) / usage.contextWindow
              : null,
          );
      } catch {
        if (active) setPercent(null);
      } finally {
        if (active && sending) timer = setTimeout(refresh, 3000);
      }
    }
    void refresh();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [sending, sessionId]);
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  return (
    <>
      <ActionTooltip
        label={
          percent == null
            ? 'View conversation context'
            : `${Math.round(percent)}% of context window used`
        }
      >
        <button
          ref={button}
          type="button"
          className="chat-composer-context"
          aria-label={
            percent == null
              ? 'Context'
              : `Context, ${Math.round(percent)}% used`
          }
          style={{
            ...S.finishTaskBtn,
            background: 'var(--coco-color-surface-subtle)',
            color: 'var(--coco-color-text-secondary)',
          }}
          onClick={() => setOpen(true)}
          aria-haspopup="dialog"
        >
          {percent != null ? (
            <span
              className="composer-context-reading"
              data-level={
                percent >= 85 ? 'high' : percent >= 70 ? 'warn' : 'normal'
              }
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 16 16"
                fill="none"
                aria-hidden="true"
              >
                <circle
                  cx="8"
                  cy="8"
                  r="6"
                  stroke="currentColor"
                  strokeOpacity=".2"
                  strokeWidth="2.5"
                />
                <circle
                  cx="8"
                  cy="8"
                  r="6"
                  stroke="currentColor"
                  strokeWidth="2.5"
                  pathLength="100"
                  strokeDasharray={`${Math.min(percent, 100)} 100`}
                  transform="rotate(-90 8 8)"
                />
              </svg>
              {Math.round(percent)}%
            </span>
          ) : (
            <>
              <svg
                className="chat-composer-context-icon"
                aria-hidden="true"
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <path d="m12 3 9 5-9 5-9-5 9-5Z M3 12l9 5 9-5 M3 16l9 5 9-5" />
              </svg>
              <span className="chat-composer-action-label">Context</span>
            </>
          )}
        </button>
      </ActionTooltip>
      {open && (
        <ContextDialog
          key={sessionId}
          sessionId={sessionId}
          onClose={() => {
            setOpen(false);
            button.current?.focus();
          }}
        />
      )}
    </>
  );
}
