// Shared edit logic: used by the browser app (ffmpeg.wasm + canvas) and the
// server endpoints (native ffmpeg + @napi-rs/canvas). Pure JavaScript, no Node or browser APIs, so the
// result looks the same wherever it runs.

export const DEFAULT_STYLE = {
  color: '#FFFFFF',        // text fill
  outlineColor: '#000000', // the TikTok border
  outline: 'slight',       // none | slight | medium | thick
  size: 'medium',          // small | medium | large | huge, or a number (px at output size)
  position: 'middle',      // top | middle | bottom
  shadow: true,            // soft drop shadow under the border
  start: 0,                // seconds into the main video the text appears
  end: null,               // seconds it disappears (null = end of the main video)
};

const SIZE_FACTORS = { small: 0.055, medium: 0.07, large: 0.09, huge: 0.115 };
const OUTLINE_FACTORS = { none: 0, slight: 0.07, medium: 0.1, thick: 0.14 };

// Komika Axis glyph widths, measured from the font (em units).
const CHAR_EM = 0.67;
const SPACE_EM = 0.36;

export function resolveStyle(style = {}, width) {
  const s = { ...DEFAULT_STYLE, ...clean(style) };
  const fontSize = typeof s.size === 'number'
    ? Math.round(s.size)
    : Math.round(width * (SIZE_FACTORS[s.size] ?? SIZE_FACTORS.medium));
  const border = Math.max(0, Math.round(fontSize * (OUTLINE_FACTORS[s.outline] ?? OUTLINE_FACTORS.slight)));
  return {
    ...s,
    color: normalizeHex(s.color, '#FFFFFF'),
    outlineColor: normalizeHex(s.outlineColor, '#000000'),
    fontSize,
    border,
    lineHeight: Math.round(fontSize * 1.18),
  };
}

function clean(obj) {
  return Object.fromEntries(Object.entries(obj).filter(([, v]) => v !== undefined && v !== ''));
}

export function normalizeHex(value, fallback) {
  if (typeof value !== 'string') return fallback;
  let v = value.trim();
  const named = { white: '#FFFFFF', black: '#000000', yellow: '#FFE600', red: '#FF2D2D', green: '#2BFF5A', blue: '#2D8CFF', pink: '#FF4FD8', orange: '#FF8A00', purple: '#9B5CFF' };
  if (named[v.toLowerCase()]) return named[v.toLowerCase()];
  if (!v.startsWith('#')) v = '#' + v;
  if (/^#[0-9a-fA-F]{3}$/.test(v)) v = '#' + [...v.slice(1)].map((c) => c + c).join('');
  return /^#[0-9a-fA-F]{6}$/.test(v) ? v.toUpperCase() : fallback;
}

function estimateWidth(str, fontSize) {
  let w = 0;
  for (const ch of str) w += (ch === ' ' ? SPACE_EM : CHAR_EM) * fontSize;
  return w;
}

// Word-wrap so every line fits in 88% of the frame width.
// measure(str) -> width in px; falls back to Komika Axis glyph estimates.
export function wrapLines(text, fontSize, frameWidth, measure) {
  const width = measure || ((str) => estimateWidth(str, fontSize));
  const maxW = frameWidth * 0.88;
  const out = [];
  for (const para of String(text).replace(/\r/g, '').split('\n')) {
    const words = para.split(/\s+/).filter(Boolean);
    if (!words.length) continue;
    let line = '';
    for (const word of words) {
      const next = line ? line + ' ' + word : word;
      if (line && width(next) > maxW) {
        out.push(line);
        line = word;
      } else {
        line = next;
      }
    }
    if (line) out.push(line);
  }
  return out;
}

export const FONT_FAMILY = 'Komika Axis';

// Draw the TikTok-style text onto a transparent canvas the size of the video.
// Works with a browser CanvasRenderingContext2D and with @napi-rs/canvas.
export function drawTextLayer(ctx, { width, height, text, style }) {
  ctx.clearRect(0, 0, width, height);
  ctx.font = `${style.fontSize}px "${FONT_FAMILY}"`;
  const lines = wrapLines(text, style.fontSize, width, (s) => ctx.measureText(s).width);
  const tops = lineTops(lines.length, style, height);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'top';
  ctx.lineJoin = 'round';
  ctx.miterLimit = 2;
  const cx = width / 2;
  const shadow = style.shadow ? Math.max(1, Math.round(style.fontSize * 0.05)) : 0;

  lines.forEach((line, i) => {
    const y = tops[i];
    // 1) outline (with the drop shadow under it)
    if (shadow) {
      ctx.shadowColor = 'rgba(0,0,0,0.55)';
      ctx.shadowOffsetX = shadow;
      ctx.shadowOffsetY = shadow;
      ctx.shadowBlur = Math.round(shadow * 0.8);
    }
    if (style.border > 0) {
      ctx.strokeStyle = style.outlineColor;
      ctx.lineWidth = style.border * 2; // a stroke is centered on the letter edge
      ctx.strokeText(line, cx, y);
    } else {
      ctx.fillStyle = style.color;
      ctx.fillText(line, cx, y);
    }
    // 2) fill on top, no shadow
    ctx.shadowColor = 'rgba(0,0,0,0)';
    ctx.shadowOffsetX = 0;
    ctx.shadowOffsetY = 0;
    ctx.shadowBlur = 0;
    ctx.fillStyle = style.color;
    ctx.fillText(line, cx, y);
  });
  return lines;
}

// Where each line's top edge sits, in output pixels.
export function lineTops(lineCount, style, height) {
  const block = lineCount * style.lineHeight;
  let top;
  if (style.position === 'top') top = height * 0.14;
  else if (style.position === 'bottom') top = height * 0.74 - block; // stays above the TikTok/Shorts UI
  else top = (height - block) / 2;
  return Array.from({ length: lineCount }, (_, i) => Math.round(top + i * style.lineHeight));
}

// Read width, height, duration and audio from `ffmpeg -i <file>` output.
export function parseProbe(log) {
  const dur = /Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)/.exec(log);
  const video = /Stream #[^\n]*Video:[^\n]*?,\s*(\d{2,5})x(\d{2,5})[\s,\[]/.exec(log);
  const rotation = /rotation of (-?\d+(?:\.\d+)?) degrees/.exec(log) || /rotate\s*:\s*(-?\d+)/.exec(log);
  if (!video) throw new Error('No video stream found in that file.');
  let width = +video[1];
  let height = +video[2];
  if (rotation && Math.abs(Math.round(+rotation[1])) % 180 === 90) [width, height] = [height, width];
  return {
    width,
    height,
    duration: dur ? +dur[1] * 3600 + +dur[2] * 60 + +dur[3] : null,
    hasAudio: /Stream #[^\n]*Audio:/.test(log),
  };
}

const even = (n) => Math.max(2, Math.floor(n / 2) * 2);

// Output size: the main video's size, capped at maxWidth, always even.
export function outputSize(main, maxWidth) {
  let W = main.width;
  let H = main.height;
  if (maxWidth && W > maxWidth) {
    H = (H * maxWidth) / W;
    W = maxWidth;
  }
  return { width: even(W), height: even(H) };
}

/**
 * Build the ffmpeg arguments.
 *  main / end: { path, width, height, duration, hasAudio }  (end is optional)
 *  textImage: path to a transparent PNG the size of the output (from drawTextLayer)
 *  size: { width, height } from outputSize()
 *  style: output of resolveStyle() (start / end of the text)
 *  preset: x264 preset
 */
export function buildFfmpegArgs({ main, end, textImage, size, style, out, preset = 'veryfast' }) {
  const { width: W, height: H } = size;
  const fps = 30;
  const D0 = main.duration;
  const textStart = Math.max(0, Number(style.start) || 0);
  const textEnd = style.end == null ? D0 + 1 : Number(style.end);

  const fit = `scale=${W}:${H}:force_original_aspect_ratio=decrease,pad=${W}:${H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=${fps},format=yuv420p,setpts=PTS-STARTPTS`;
  const audio = (idx, info, label) => info.hasAudio
    ? `[${idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad,atrim=0:${info.duration},asetpts=PTS-STARTPTS[${label}]`
    : `anullsrc=r=48000:cl=stereo,atrim=0:${info.duration}[${label}]`;

  const args = ['-hide_banner', '-y', '-i', main.path];
  if (end) args.push('-i', end.path);
  const imgIdx = end ? 2 : 1;
  args.push('-loop', '1', '-framerate', String(fps), '-i', textImage);

  const parts = [
    `[0:v]${fit}[base]`,
    `[base][${imgIdx}:v]overlay=0:0:shortest=1:format=auto:enable='between(t,${textStart},${textEnd})',format=yuv420p[v0]`,
    audio(0, main, 'a0'),
  ];
  if (end) {
    parts.push(`[1:v]${fit}[v1]`, audio(1, end, 'a1'), '[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]');
  } else {
    parts.push('[v0]null[v]', '[a0]anull[a]');
  }

  args.push(
    '-filter_complex', parts.join(';'),
    '-map', '[v]', '-map', '[a]',
    '-c:v', 'libx264', '-preset', preset, '-crf', '20', '-pix_fmt', 'yuv420p',
    '-c:a', 'aac', '-b:a', '160k',
    '-movflags', '+faststart',
    out,
  );
  return { args, totalDuration: D0 + (end ? end.duration : 0) };
}

// Parse "time=00:00:05.12" from ffmpeg progress lines.
export function parseTime(line) {
  const m = /time=(\d+):(\d+):(\d+(?:\.\d+)?)/.exec(line);
  return m ? +m[1] * 3600 + +m[2] * 60 + +m[3] : null;
}
