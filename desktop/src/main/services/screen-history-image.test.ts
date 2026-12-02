import fs from 'fs';
import os from 'os';
import path from 'path';
import { pathToFileURL } from 'url';
import { readScreenHistoryImage, screenHistoryDir } from './screen-history-image';

let directory: string;
let root: string;
let capture: string;
beforeEach(() => {
  directory = fs.mkdtempSync(path.join(os.tmpdir(), 'coco history image '));
  root = path.join(directory, 'screen-history');
  fs.mkdirSync(path.join(root, 'captures', '2026-11-29'), { recursive: true });
  capture = path.join(root, 'captures', '2026-11-29', '1795977197355_2.webp');
  fs.writeFileSync(capture, Buffer.from('RIFFwebp'));
});
afterEach(() => fs.rmSync(directory, { recursive: true, force: true }));

it('reads a saved screenshot as a data URL from a plain, encoded or file URL path', async () => {
  const expected = `data:image/webp;base64,${Buffer.from('RIFFwebp').toString('base64')}`;
  for (const input of [
    capture,
    capture.replace(/ /g, '%20'),
    pathToFileURL(capture).href,
  ]) {
    await expect(readScreenHistoryImage(input, root)).resolves.toEqual({
      success: true,
      dataUrl: expected,
    });
  }
});

it('refuses files outside the screen-history folder, symlinks out of it and non-images', async () => {
  const outside = path.join(directory, 'secret.png');
  fs.writeFileSync(outside, 'secret');
  const link = path.join(root, 'captures', 'link.png');
  fs.symlinkSync(outside, link);
  const text = path.join(root, 'captures', 'notes.txt');
  fs.writeFileSync(text, 'notes');
  for (const input of [
    outside,
    link,
    text,
    path.join(root, 'captures', '..', '..', 'secret.png'),
    'captures/2026-11-29/1795977197355_2.webp',
    path.join(root, 'captures', 'missing.webp'),
    42,
    undefined,
  ]) {
    await expect(readScreenHistoryImage(input, root)).resolves.toEqual({
      success: false,
      error: 'Screenshot unavailable',
    });
  }
});

it('finds the index folder the way sensing does', () => {
  expect(screenHistoryDir({ COCO_SCREEN_HISTORY_DIR: '/data/history' }, '/user')).toBe(
    path.resolve('/data/history'),
  );
  expect(
    screenHistoryDir({ COCO_MEMORY_DB_PATH: '/user/coco/memory/memory.db' }, '/other'),
  ).toBe(path.resolve('/user/coco/screen-history'));
  expect(screenHistoryDir({}, '/user/coco')).toBe(path.resolve('/user/coco/screen-history'));
});
