// Server-side renderer (Vercel functions and the command line).
// Uses the native ffmpeg binary from ffmpeg-static.
import { spawn } from 'node:child_process';
import { mkdtemp, writeFile, rm, stat } from 'node:fs/promises';
import { createWriteStream, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import ffmpegStatic from 'ffmpeg-static';
import { createCanvas, GlobalFonts } from '@napi-rs/canvas';
import { buildFfmpegArgs, drawTextLayer, outputSize, parseProbe, resolveStyle, FONT_FAMILY } from '../src/shared/edit.js';

const FFMPEG = process.env.FFMPEG_PATH || ffmpegStatic;
const MAX_DOWNLOAD = 300 * 1024 * 1024; // 300 MB per input

export function fontPath() {
  const candidates = [
    path.join(process.cwd(), 'public/fonts/KomikaAxis.ttf'),
    new URL('../public/fonts/KomikaAxis.ttf', import.meta.url).pathname,
  ];
  const found = candidates.find((p) => existsSync(p));
  if (!found) throw new Error('KomikaAxis.ttf not found in public/fonts.');
  return found;
}

let fontReady = false;
function registerFont() {
  if (!fontReady) {
    GlobalFonts.registerFromPath(fontPath(), FONT_FAMILY);
    fontReady = true;
  }
}

function run(args, { onLine } = {}) {
  return new Promise((resolve, reject) => {
    const p = spawn(FFMPEG, args);
    let log = '';
    p.stderr.on('data', (d) => {
      const s = d.toString();
      log += s;
      if (log.length > 200_000) log = log.slice(-100_000);
      onLine?.(s);
    });
    p.on('error', reject);
    p.on('close', (code) => resolve({ code, log }));
  });
}

async function probe(file) {
  const { log } = await run(['-hide_banner', '-i', file]);
  return { path: file, ...parseProbe(log) };
}

async function fetchTo(url, dest) {
  if (!/^https?:\/\//i.test(url)) throw new Error(`Not a web link: ${url}`);
  const res = await fetch(url, { redirect: 'follow' });
  if (!res.ok || !res.body) throw new Error(`Could not download ${url} (HTTP ${res.status}).`);
  const len = Number(res.headers.get('content-length') || 0);
  if (len > MAX_DOWNLOAD) throw new Error(`${url} is over 300 MB.`);
  const type = res.headers.get('content-type') || '';
  if (type.includes('text/html')) {
    throw new Error(`${url} is a web page, not a video file. Use a direct link to the file (it should download when opened).`);
  }
  await pipeline(Readable.fromWeb(res.body), createWriteStream(dest));
  return dest;
}

/**
 * Render a video.
 * input: { video, endClip?, text, color?, outlineColor?, outline?, size?, position?, shadow?, start?, end?, maxWidth? }
 *   video / endClip: an https link or a local file path
 * options: { output?: local path for the MP4, keep?: boolean, onProgress?: (0..1) => void }
 * Returns { file, width, height, duration, workDir }
 */
export async function renderVideo(input, options = {}) {
  if (!input?.video) throw new Error('A main video is required.');
  if (!input.text || !String(input.text).trim()) throw new Error('Text to put on top is required.');

  const work = await mkdtemp(path.join(tmpdir(), 'vtt-'));
  try {
    const local = async (src, name) => (/^https?:\/\//i.test(src) ? fetchTo(src, path.join(work, name)) : path.resolve(src));
    const mainPath = await local(input.video, 'main' + extOf(input.video));
    const endPath = input.endClip ? await local(input.endClip, 'end' + extOf(input.endClip)) : null;

    const main = await probe(mainPath);
    const end = endPath ? await probe(endPath) : null;
    if (!main.duration) throw new Error('Could not read the main video length.');
    if (end && !end.duration) throw new Error('Could not read the end clip length.');

    const size = outputSize(main, input.maxWidth ? Number(input.maxWidth) : 1080);
    const style = resolveStyle(
      {
        color: input.color,
        outlineColor: input.outlineColor,
        outline: input.outline,
        size: input.size,
        position: input.position,
        shadow: input.shadow,
        start: input.start,
        end: input.end,
      },
      size.width,
    );

    // Draw the text layer with Komika Axis and save it as a transparent PNG.
    registerFont();
    const canvas = createCanvas(size.width, size.height);
    const lines = drawTextLayer(canvas.getContext('2d'), { width: size.width, height: size.height, text: input.text, style });
    const textImage = path.join(work, 'text.png');
    await writeFile(textImage, await canvas.encode('png'));

    const out = options.output ? path.resolve(options.output) : path.join(work, 'output.mp4');
    const { args, totalDuration } = buildFfmpegArgs({ main, end, textImage, size, style, out, preset: 'veryfast' });

    const { code, log } = await run(args, {
      onLine: (s) => {
        const m = /time=(\d+):(\d+):(\d+(?:\.\d+)?)/.exec(s);
        if (m && options.onProgress) options.onProgress(Math.min(1, (+m[1] * 3600 + +m[2] * 60 + +m[3]) / totalDuration));
      },
    });
    if (code !== 0 || !existsSync(out) || (await stat(out)).size === 0) {
      throw new Error('ffmpeg failed:\n' + log.split('\n').slice(-15).join('\n'));
    }
    return { file: out, width: size.width, height: size.height, duration: totalDuration, lines, workDir: work };
  } catch (err) {
    await rm(work, { recursive: true, force: true });
    throw err;
  }
}

function extOf(src) {
  const m = /\.(mp4|mov|m4v|webm|mkv|avi|3gp)(?:$|[?#])/i.exec(src);
  return m ? '.' + m[1].toLowerCase() : '.mp4';
}

export async function cleanup(workDir) {
  if (workDir) await rm(workDir, { recursive: true, force: true });
}
