import fs from 'fs/promises';
import path from 'path';
import { fileURLToPath } from 'url';

const MIME_TYPES: Record<string, string> = {
  '.webp': 'image/webp',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.png': 'image/png',
};
const MAX_BYTES = 16 * 1024 * 1024;

export type ScreenHistoryImageResult =
  | { success: true; dataUrl: string }
  | { success: false; error: string };

/** The index folder sensing uses: COCO_SCREEN_HISTORY_DIR, else next to the memory database. */
export function screenHistoryDir(
  env: NodeJS.ProcessEnv,
  userData: string,
): string {
  if (env.COCO_SCREEN_HISTORY_DIR) return path.resolve(env.COCO_SCREEN_HISTORY_DIR);
  const memoryDb = env.COCO_MEMORY_DB_PATH;
  const base = memoryDb ? path.dirname(path.dirname(memoryDb)) : userData;
  return path.join(path.resolve(base), 'screen-history');
}

function localPath(input: string): string | null {
  try {
    if (input.startsWith('file://')) return fileURLToPath(input);
    if (!path.isAbsolute(input)) return null;
    return input.includes('%') ? decodeURIComponent(input) : input;
  } catch {
    return null;
  }
}

/** Read one saved screenshot for the renderer, only from inside the screen-history folder. */
export async function readScreenHistoryImage(
  input: unknown,
  root: string,
): Promise<ScreenHistoryImageResult> {
  const unavailable = { success: false as const, error: 'Screenshot unavailable' };
  if (typeof input !== 'string' || !input || input.length > 4096)
    return unavailable;
  const requested = localPath(input);
  const mimeType = requested && MIME_TYPES[path.extname(requested).toLowerCase()];
  if (!requested || !mimeType) return unavailable;
  try {
    const [realRoot, realFile] = await Promise.all([
      fs.realpath(root),
      fs.realpath(requested),
    ]);
    const relative = path.relative(realRoot, realFile);
    if (!relative || relative.startsWith('..') || path.isAbsolute(relative))
      return unavailable;
    const stat = await fs.stat(realFile);
    if (!stat.isFile() || stat.size > MAX_BYTES) return unavailable;
    const data = await fs.readFile(realFile);
    return { success: true, dataUrl: `data:${mimeType};base64,${data.toString('base64')}` };
  } catch {
    return unavailable;
  }
}
