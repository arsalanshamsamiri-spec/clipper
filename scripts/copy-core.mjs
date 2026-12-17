// Copies the ffmpeg.wasm core into public/ffmpeg so the site serves it itself
// (no CDN needed at run time).
import { copyFileSync, mkdirSync, existsSync } from 'node:fs';
const src = 'node_modules/@ffmpeg/core/dist/esm';
const dest = 'public/ffmpeg';
mkdirSync(dest, { recursive: true });
for (const f of ['ffmpeg-core.js', 'ffmpeg-core.wasm']) {
  if (!existsSync(`${src}/${f}`)) throw new Error(`Missing ${src}/${f}. Run npm install first.`);
  copyFileSync(`${src}/${f}`, `${dest}/${f}`);
}
console.log('ffmpeg core copied to public/ffmpeg');
