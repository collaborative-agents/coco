import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import {
  ScreenHistoryImage,
  ScreenHistoryMatches,
  isLocalScreenshotPath,
} from './ScreenHistoryImage';

const invoke = jest.fn();
beforeEach(() => {
  invoke.mockReset();
  (window as any).electron = { ipcRenderer: { invoke } };
});

it('recognizes local screenshot paths only', () => {
  expect(isLocalScreenshotPath('/Users/me/coco/screen-history/captures/a_2.webp')).toBe(true);
  expect(isLocalScreenshotPath('file:///Users/me/a.jpg')).toBe(true);
  expect(isLocalScreenshotPath('C:\\Users\\me\\a.png')).toBe(true);
  expect(isLocalScreenshotPath('https://example.com/a.png')).toBe(false);
  expect(isLocalScreenshotPath('//example.com/a.png')).toBe(false);
  expect(isLocalScreenshotPath('/Users/me/notes.txt')).toBe(false);
  expect(isLocalScreenshotPath(undefined)).toBe(false);
});

it('loads screenshots through the main process and shows their capture times', async () => {
  invoke.mockResolvedValue({ success: true, dataUrl: 'data:image/webp;base64,AAAA' });
  render(
    <ScreenHistoryMatches
      matches={[
        { path: '/history/captures/1_2.webp', time: '2026-11-29 10:33:17' },
        { path: '/history/captures/2_2.webp', time: '2026-11-29 10:33:47' },
        { path: 'relative.webp', time: 'ignored' },
      ]}
    />,
  );
  expect(await screen.findByAltText('Screenshot captured 2026-11-29 10:33:17')).toHaveAttribute(
    'src',
    'data:image/webp;base64,AAAA',
  );
  expect(screen.getByText('2026-11-29 10:33:47')).toBeInTheDocument();
  expect(screen.queryByText('ignored')).not.toBeInTheDocument();
  expect(invoke).toHaveBeenCalledWith('read-screen-history-image', {
    path: '/history/captures/1_2.webp',
  });
});

it('says when a screenshot is no longer available', async () => {
  invoke.mockResolvedValue({ success: false, error: 'Screenshot unavailable' });
  render(<ScreenHistoryImage path="/history/captures/removed_2.webp" />);
  expect(await screen.findByText('Screenshot unavailable')).toBeInTheDocument();
});

it('dismisses the enlarged screenshot from its close button and restores focus', async () => {
  HTMLDialogElement.prototype.showModal = function showModal() {
    this.setAttribute('open', '');
  };
  invoke.mockResolvedValue({ success: true, dataUrl: 'data:image/webp;base64,AAAA' });
  render(<ScreenHistoryImage path="/history/captures/preview.webp" />);
  const thumbnail = await screen.findByRole('button', { name: /Enlarge/ });
  thumbnail.focus();
  fireEvent.click(thumbnail);
  expect(screen.getByRole('dialog')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close screenshot' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(thumbnail).toHaveFocus();
});
