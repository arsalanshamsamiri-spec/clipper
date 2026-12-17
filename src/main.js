import { FFmpeg } from '@ffmpeg/ffmpeg';
import { fetchFile } from '@ffmpeg/util';
import { buildFfmpegArgs, drawTextLayer, outputSize, parseProbe, parseTime, resolveStyle, FONT_FAMILY } from './shared/edit.js';

const $ = (id) => document.getElementById(id);
const state = {
  main: null, // { file, width, height, duration }
  end: null,
  color: '#FFFFFF',
  outline: 'slight',
  size: 'medium',
  position: 'middle',
  quality: '1080',
  busy: false,
  outUrl: null,
};

// ---------- font ----------
const fontReady = (async () => {
  const face = new FontFace(FONT_FAMILY, 'url(/fonts/KomikaAxis.ttf)');
  await face.load();
  document.fonts.add(face);
})().catch(() => showError('Could not load the Komika Axis font.'));

// ---------- ffmpeg (loaded on first use, ~31 MB once, then cached) ----------
let ffmpeg = null;
let logBuffer = '';
async function getFFmpeg() {
  if (ffmpeg) return ffmpeg;
  setStatus('Loading video engine (first time only)...', 0.02);
  const f = new FFmpeg();
  f.on('log', ({ message }) => {
    logBuffer += message + '\n';
    if (logBuffer.length > 200000) logBuffer = logBuffer.slice(-100000);
  });
  await f.load({
    coreURL: new URL('/ffmpeg/ffmpeg-core.js', location.href).href,
    wasmURL: new URL('/ffmpeg/ffmpeg-core.wasm', location.href).href,
  });
  ffmpeg = f;
  return f;
}

// ---------- picking files ----------
function readMeta(file) {
  return new Promise((resolve) => {
    const v = document.createElement('video');
    v.preload = 'metadata';
    v.muted = true;
    v.onloadedmetadata = () => {
      resolve({ width: v.videoWidth, height: v.videoHeight, duration: v.duration });
      URL.revokeObjectURL(v.src);
    };
    v.onerror = () => resolve(null); // e.g. a format this browser can't preview; ffmpeg can still read it
    v.src = URL.createObjectURL(file);
  });
}

async function setFile(kind, file) {
  if (!file) return;
  const meta = await readMeta(file);
  state[kind] = { file, ...(meta || {}) };
  $(kind === 'main' ? 'mainName' : 'endName').textContent = `${file.name} · ${(file.size / 1048576).toFixed(1)} MB`;
  $(kind === 'main' ? 'mainDrop' : 'endDrop').classList.add('has');
  if (kind === 'main') {
    const pv = $('preview');
    pv.src = URL.createObjectURL(file);
    pv.play().catch(() => {});
    $('empty').hidden = true;
    if (meta?.duration) $('tEnd').value = Math.min(3, meta.duration).toFixed(1);
  }
  updateButton();
  drawPreview();
}

for (const kind of ['main', 'end']) {
  const input = $(kind + 'File');
  const drop = $(kind + 'Drop');
  input.addEventListener('change', () => setFile(kind, input.files[0]));
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (e) => {
    e.preventDefault();
    drop.classList.remove('over');
    setFile(kind, e.dataTransfer.files[0]);
  });
}

// ---------- controls ----------
document.querySelectorAll('.seg').forEach((seg) => {
  seg.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    seg.querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b));
    state[seg.dataset.name] = b.dataset.v;
    drawPreview();
  });
});

$('swatches').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  setColor(b.dataset.color);
});
$('color').addEventListener('input', (e) => setColor(e.target.value));
function setColor(c) {
  state.color = c.toUpperCase();
  $('color').value = c;
  document.querySelectorAll('#swatches button').forEach((x) => x.classList.toggle('on', x.dataset.color === state.color));
  drawPreview();
}

$('timed').addEventListener('change', () => {
  $('tStart').disabled = $('tEnd').disabled = !$('timed').checked;
});
for (const id of ['text', 'outlineColor', 'shadow']) $(id).addEventListener('input', drawPreview);

function updateButton() {
  $('go').disabled = state.busy || !state.main || !$('text').value.trim();
  $('go').textContent = state.end ? 'Make my MP4' : 'Make my MP4 (no end clip)';
}
$('text').addEventListener('input', updateButton);

function currentStyle(width) {
  return resolveStyle(
    {
      color: state.color,
      outlineColor: $('outlineColor').value,
      outline: state.outline,
      size: state.size,
      position: state.position,
      shadow: $('shadow').checked,
      start: $('timed').checked ? Number($('tStart').value) : 0,
      end: $('timed').checked ? Number($('tEnd').value) : null,
    },
    width,
  );
}

// ---------- live preview (same drawing code as the final render) ----------
async function drawPreview() {
  await fontReady;
  const canvas = $('overlay');
  const w = state.main?.width || 1080;
  const h = state.main?.height || 1920;
  const size = outputSize({ width: w, height: h }, Number(state.quality));
  canvas.width = size.width;
  canvas.height = size.height;
  drawTextLayer(canvas.getContext('2d'), { ...size, text: $('text').value || ' ', style: currentStyle(size.width) });
}
drawPreview();

// ---------- render ----------
function setStatus(msg, p) {
  $('progress').hidden = false;
  $('status').textContent = msg;
  if (p != null) $('bar').style.width = `${Math.round(p * 100)}%`;
}
function showError(msg) {
  $('err').hidden = !msg;
  $('err').textContent = msg || '';
}
const extOf = (name) => (/\.[a-z0-9]{2,4}$/i.exec(name)?.[0] || '.mp4').toLowerCase();

async function probe(f, name) {
  logBuffer = '';
  await f.exec(['-hide_banner', '-i', name]); // exits non-zero by design, but prints stream info
  return { path: name, ...parseProbe(logBuffer) };
}

$('go').addEventListener('click', async () => {
  if (state.busy) return;
  state.busy = true;
  updateButton();
  showError('');
  $('result').hidden = true;
  const files = [];
  try {
    await fontReady;
    const f = await getFFmpeg();

    setStatus('Reading your videos...', 0.04);
    const mainName = 'main' + extOf(state.main.file.name);
    await f.writeFile(mainName, await fetchFile(state.main.file));
    files.push(mainName);
    const main = await probe(f, mainName);
    let end = null;
    if (state.end) {
      const endName = 'end' + extOf(state.end.file.name);
      await f.writeFile(endName, await fetchFile(state.end.file));
      files.push(endName);
      end = await probe(f, endName);
    }
    if (!main.duration) throw new Error('Could not read the main video length.');

    // Draw the text layer at output size and hand it to ffmpeg as a PNG.
    const size = outputSize(main, Number(state.quality));
    const style = currentStyle(size.width);
    const canvas = document.createElement('canvas');
    canvas.width = size.width;
    canvas.height = size.height;
    drawTextLayer(canvas.getContext('2d'), { ...size, text: $('text').value, style });
    const png = await new Promise((r) => canvas.toBlob(r, 'image/png'));
    await f.writeFile('text.png', new Uint8Array(await png.arrayBuffer()));
    files.push('text.png');

    const { args, totalDuration } = buildFfmpegArgs({ main, end, textImage: 'text.png', size, style, out: 'output.mp4', preset: 'ultrafast' });
    const onLog = ({ message }) => {
      const t = parseTime(message);
      if (t != null) setStatus(`Rendering... ${Math.min(99, Math.round((t / totalDuration) * 100))}%`, 0.05 + 0.93 * Math.min(1, t / totalDuration));
    };
    f.on('log', onLog);
    logBuffer = '';
    const code = await f.exec(args);
    f.off('log', onLog);
    files.push('output.mp4');
    if (code !== 0) throw new Error('Rendering failed.\n' + logBuffer.split('\n').slice(-8).join('\n'));

    const data = await f.readFile('output.mp4');
    if (state.outUrl) URL.revokeObjectURL(state.outUrl);
    state.outUrl = URL.createObjectURL(new Blob([data.buffer], { type: 'video/mp4' }));
    $('out').src = state.outUrl;
    $('download').href = state.outUrl;
    $('download').download = state.main.file.name.replace(/\.[^.]+$/, '') + '-captioned.mp4';
    $('result').hidden = false;
    setStatus('Done! Your MP4 is ready.', 1);
    $('result').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  } catch (err) {
    console.error(err);
    showError(err.message || String(err));
    $('progress').hidden = true;
  } finally {
    for (const name of files) await ffmpeg?.deleteFile(name).catch(() => {});
    state.busy = false;
    updateButton();
  }
});
