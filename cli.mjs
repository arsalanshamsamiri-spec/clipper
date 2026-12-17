#!/usr/bin/env node
// Command line: node cli.mjs --video in.mov --end end.mp4 --text "WAIT FOR IT" --color yellow --out out.mp4
import { renderVideo, cleanup } from './server/render.js';

const args = process.argv.slice(2);
const opts = {};
for (let i = 0; i < args.length; i++) {
  const a = args[i];
  if (!a.startsWith('--')) continue;
  const key = a.slice(2);
  const next = args[i + 1];
  if (next === undefined || next.startsWith('--')) opts[key] = true;
  else { opts[key] = next; i++; }
}

if (!opts.video || !opts.text) {
  console.log(`Usage: node cli.mjs --video <file|url> --text "<text>" [options]

  --end <file|url>        clip to add at the end
  --out <file>            output MP4 (default: output.mp4)
  --color <hex|name>      text color (default white)
  --outline-color <hex>   border color (default black)
  --outline <none|slight|medium|thick>   (default slight)
  --size <small|medium|large|huge|px>    (default medium)
  --position <top|middle|bottom>         (default middle)
  --no-shadow             turn off the drop shadow
  --start <sec> --until <sec>            when the text shows (default: the whole main video)`);
  process.exit(1);
}

const size = /^\d+$/.test(opts.size || '') ? Number(opts.size) : opts.size;
const started = Date.now();
let last = -1;
try {
  const result = await renderVideo(
    {
      video: opts.video,
      endClip: opts.end,
      text: String(opts.text).replace(/\\n/g, '\n'),
      color: opts.color,
      outlineColor: opts['outline-color'],
      outline: opts.outline,
      size,
      position: opts.position,
      shadow: !opts['no-shadow'],
      start: opts.start ? Number(opts.start) : undefined,
      end: opts.until ? Number(opts.until) : undefined,
    },
    {
      output: opts.out || 'output.mp4',
      onProgress: (p) => {
        const pct = Math.floor(p * 100);
        if (pct >= last + 10) { last = pct; process.stdout.write(`${pct}% `); }
      },
    },
  );
  await cleanup(result.workDir);
  console.log(`\nDone: ${result.file} (${result.width}x${result.height}, ${result.duration.toFixed(1)}s) in ${((Date.now() - started) / 1000).toFixed(1)}s`);
} catch (err) {
  console.error('\n' + err.message);
  process.exit(1);
}
