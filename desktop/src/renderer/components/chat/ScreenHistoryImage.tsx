import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import './ScreenHistoryImage.css';

const IMAGE_PATH = /\.(webp|jpe?g|png)$/i;
const MAX_CACHED = 50;
const cache = new Map<string, Promise<string | null>>();

/** A local screenshot path, as the agent or the search tool reports it. */
export function isLocalScreenshotPath(src: unknown): src is string {
  if (typeof src !== 'string' || src.startsWith('//')) return false;
  const local =
    src.startsWith('/') || src.startsWith('file://') || /^[A-Za-z]:[\\/]/.test(src);
  return local && IMAGE_PATH.test(src.split(/[?#]/)[0]);
}

function load(path: string): Promise<string | null> {
  let pending = cache.get(path);
  if (!pending) {
    pending = Promise.resolve(
      window.electron?.ipcRenderer.invoke('read-screen-history-image', { path }),
    )
      .then((result: any) =>
        result?.success && typeof result.dataUrl === 'string'
          ? result.dataUrl
          : null,
      )
      .catch(() => null);
    if (cache.size >= MAX_CACHED) cache.delete(cache.keys().next().value!);
    cache.set(path, pending);
  }
  return pending;
}

/** Shows a saved screenshot; the renderer cannot load local files directly. */
export function ScreenHistoryImage({ path, alt }: { path: string; alt?: string }) {
  const [src, setSrc] = useState<string | null | undefined>(undefined);
  const [expanded, setExpanded] = useState(false);
  const preview = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!expanded) return undefined;
    const trigger = document.activeElement as HTMLElement | null;
    preview.current?.showModal();
    return () => trigger?.focus();
  }, [expanded]);
  useEffect(() => {
    setExpanded(false);
    let live = true;
    setSrc(undefined);
    load(path).then((value) => live && setSrc(value));
    return () => {
      live = false;
    };
  }, [path]);
  if (src === undefined)
    return <span className="screen-history-image-note">Loading screenshot…</span>;
  if (src === null)
    return <span className="screen-history-image-note">Screenshot unavailable</span>;
  return (
    <>
      <button
        type="button"
        className="screen-history-thumbnail"
        aria-label={`Enlarge ${alt || 'saved screenshot'}`}
        aria-haspopup="dialog"
        onClick={() => setExpanded(true)}
      >
        <img className="screen-history-image" src={src} alt={alt || 'Saved screenshot'} />
      </button>
      {expanded && createPortal(
        <dialog
          ref={preview}
          onCancel={() => setExpanded(false)}
          onClose={() => setExpanded(false)}
          className="screen-history-preview"
          aria-label={alt || 'Saved screenshot'}
          onClick={(event) => {
            if (event.target === event.currentTarget) setExpanded(false);
          }}
        >
          <header>
            <span>{alt || 'Saved screenshot'}</span>
            <button type="button" aria-label="Close screenshot" onClick={() => setExpanded(false)}>
              <span aria-hidden="true">×</span>
            </button>
          </header>
          <img src={src} alt={alt || 'Saved screenshot'} />
        </dialog>,
        document.body,
      )}
    </>
  );
}

interface ScreenHistoryMatch {
  path: string;
  time?: string;
}

/** Thumbnails for the screenshots a search_screen_history call returned. */
export function ScreenHistoryMatches({ matches }: { matches: unknown }) {
  if (!Array.isArray(matches)) return null;
  const items = matches
    .filter(
      (match): match is ScreenHistoryMatch =>
        !!match && typeof match === 'object' && isLocalScreenshotPath(match.path),
    )
    .slice(0, 5);
  if (!items.length) return null;
  return (
    <div className="screen-history-matches">
      {items.map((match) => (
        <figure key={match.path} className="screen-history-match">
          <ScreenHistoryImage
            path={match.path}
            alt={match.time ? `Screenshot captured ${match.time}` : undefined}
          />
          {match.time && <figcaption>{match.time}</figcaption>}
        </figure>
      ))}
    </div>
  );
}
