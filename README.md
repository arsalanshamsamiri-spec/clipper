# Clip Captioner

Put TikTok-style text on a video, add a clip at the end and get back an MP4.

- **Font:** Komika Axis, with a slight black outline and a soft drop shadow. You pick the text color, and the outline color and thickness if you want.
- **Input:** MP4, MOV, WebM, MKV and other common formats, including iPhone videos.
- **Output:** always an H.264/AAC MP4, sized to your main video, up to 1080p. The end clip is fitted to the same frame. If either video has no sound, silence fills that part.
- **Runs by itself:** the website does all the editing in the visitor's browser with ffmpeg.wasm. The site is static, so Netlify or Vercel host it for free, with no server and nothing to keep running.
- **Works with Claude:** deployed on Vercel, it also serves an MCP connector (`/api/mcp`) and a plain HTTP API (`/api/render`).

## Deploy

### Vercel (website + Claude connector + API)
1. Push this folder to a GitHub repo.
2. In Vercel, click **Add New → Project** and import the repo. The settings are already in `vercel.json`; just click **Deploy**.
3. In the project, open **Storage → Create → Blob**, connect it to the project, then **Redeploy**. Finished videos from the API and the connector are saved here.
4. Recommended: under **Settings → Environment Variables**, add `RENDER_API_KEY` with any long random string, then redeploy. Without it, anyone who finds your URL can use your render time.

### Netlify (website only)
1. Push to GitHub. In Netlify, choose **Add new site → Import an existing project** and pick the repo. `netlify.toml` already sets the build.
2. Deploy. The website works fully. The Claude connector and the API need Vercel, because a render runs for up to 5 minutes and Netlify's regular functions stop well before that.

## Use it with Claude

**As a connector (claude.ai or the Claude app):** go to **Settings → Connectors → Add custom connector** and use this URL:

```
https://YOUR-PROJECT.vercel.app/api/mcp?key=YOUR_RENDER_API_KEY
```

(Leave out `?key=...` if you didn't set `RENDER_API_KEY`.) Then ask Claude something like:
"Add the text 'WAIT FOR IT' in yellow to https://…/clip.mp4 and put https://…/outro.mp4 at the end."
Claude calls the `add_text_and_end_clip` tool and gives you the link to the MP4.

The videos have to be **direct links to the files**, meaning links that download the file when you open them. Links to a page, such as a normal Google Drive share page, won't work.

**In Claude Code or any terminal**, run the same edit locally:

```bash
npm install
node cli.mjs --video in.mov --end outro.mp4 --text "WAIT FOR IT" --color yellow --out out.mp4
```

Options: `--color`, `--outline-color`, `--outline none|slight|medium|thick`, `--size small|medium|large|huge`, `--position top|middle|bottom`, `--no-shadow`, `--start <sec> --until <sec>`. Use `\n` in the text for a line break.

## HTTP API (Zapier, scripts, anything)

```bash
curl -X POST https://YOUR-PROJECT.vercel.app/api/render \
  -H "Authorization: Bearer YOUR_RENDER_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "video": "https://example.com/clip.mov",
    "endClip": "https://example.com/outro.mp4",
    "text": "WAIT FOR IT",
    "color": "#FFE600",
    "outline": "slight",
    "position": "middle"
  }'
```

Response: `{ "url": "https://…mp4", "downloadUrl": "…", "width": 1080, "height": 1920, "duration": 14.2 }`.

All fields except `video` and `text` are optional:

| Field | Values | Default |
|---|---|---|
| `endClip` | direct video link | none |
| `color` | hex (`#FFE600`) or white, yellow, red, green, blue, pink, orange, purple | white |
| `outlineColor` | hex or name | black |
| `outline` | none, slight, medium, thick | slight |
| `size` | small, medium, large, huge, or a pixel number | medium |
| `position` | top, middle, bottom | middle |
| `shadow` | true / false | true |
| `start`, `end` | seconds the text shows | the whole main video |
| `maxWidth` | output width cap | 1080 |

## Limits
- **In the browser:** about 1 second of render per second of 720p video, and about 2–3× that at 1080p, on a normal laptop. It suits Shorts-length clips. Very large files (over about 1 GB) can run out of browser memory.
- **API and connector on Vercel:** inputs up to 300 MB each, and the whole job has to finish within the 5-minute function limit.
- The text appears only on the main video, not on the end clip.

## How it works
`src/shared/edit.js` holds the shared logic. It sizes the text, wraps lines, draws the text layer on a canvas and builds the ffmpeg command. The browser uses it with ffmpeg.wasm (`src/main.js`). The server uses it with native ffmpeg and `@napi-rs/canvas` (`server/render.js`). The text is drawn once as a transparent PNG and laid over the video, so the preview, the website and the API all look the same.

## Develop
```bash
npm install
npm run dev     # website at http://localhost:5173
npm run build   # static site in dist/
```

## License
The code is MIT. Komika Axis is freeware by Apostrophic Laboratories and is included unmodified; see `public/fonts/KomikaAxis-LICENSE.txt`.
