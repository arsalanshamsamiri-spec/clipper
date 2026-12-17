// POST /api/render  — plain HTTP endpoint (Zapier, scripts, anything).
// Body (JSON): { "video": "https://...", "endClip": "https://...", "text": "WAIT FOR IT",
//                "color": "#FFE600", "outlineColor": "#000000", "outline": "slight",
//                "size": "medium", "position": "middle", "shadow": true, "start": 0, "end": null }
// Returns: { "url": "https://...mp4", ... }
import { authorized, renderAndPublish } from '../server/publish.js';

export async function POST(request) {
  if (!authorized(request)) return Response.json({ error: 'Wrong or missing API key.' }, { status: 401 });
  let input;
  try {
    input = await request.json();
  } catch {
    return Response.json({ error: 'Send a JSON body.' }, { status: 400 });
  }
  try {
    return Response.json(await renderAndPublish(input));
  } catch (err) {
    return Response.json({ error: err.message }, { status: 422 });
  }
}

export function GET() {
  return Response.json({
    usage: 'POST JSON to this URL',
    example: { video: 'https://example.com/clip.mp4', endClip: 'https://example.com/outro.mp4', text: 'WAIT FOR IT', color: '#FFE600' },
  });
}
