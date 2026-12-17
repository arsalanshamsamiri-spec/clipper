// /api/mcp — MCP server so Claude can use the tool as a custom connector.
// Add https://<your-site>.vercel.app/api/mcp (plus ?key=... if you set RENDER_API_KEY)
// in Claude under Settings > Connectors > Add custom connector.
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { WebStandardStreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/webStandardStreamableHttp.js';
import { z } from 'zod';
import { authorized, renderAndPublish } from '../server/publish.js';

function buildServer() {
  const server = new McpServer({ name: 'video-text-tool', version: '1.0.0' });
  server.registerTool(
    'add_text_and_end_clip',
    {
      title: 'Add TikTok text and an end clip',
      description:
        'Puts TikTok-style text (Komika Axis font, colored fill, black outline) on top of a video, adds an optional clip at the end, and returns a link to the finished MP4. Inputs must be direct links to video files (MP4, MOV, WebM). Takes about as long as the video, up to a few minutes.',
      inputSchema: {
        video: z.string().url().describe('Direct link to the main video file.'),
        text: z.string().min(1).max(300).describe('Text to put on top. Use \\n for a new line.'),
        endClip: z.string().url().optional().describe('Direct link to the clip added at the end.'),
        color: z.string().optional().describe('Text color: hex like #FFE600 or a name (white, yellow, red, green, blue, pink, orange, purple). Default white.'),
        outlineColor: z.string().optional().describe('Outline color. Default black.'),
        outline: z.enum(['none', 'slight', 'medium', 'thick']).optional().describe('Outline thickness. Default slight.'),
        size: z.enum(['small', 'medium', 'large', 'huge']).optional().describe('Text size. Default medium.'),
        position: z.enum(['top', 'middle', 'bottom']).optional().describe('Where the text sits. Default middle.'),
        shadow: z.boolean().optional().describe('Soft drop shadow. Default true.'),
        start: z.number().min(0).optional().describe('Second the text appears. Default 0.'),
        end: z.number().min(0).optional().describe('Second the text disappears. Default: end of the main video.'),
      },
      annotations: { readOnlyHint: false, openWorldHint: true },
    },
    async (args) => {
      try {
        const r = await renderAndPublish({ ...args, endClip: args.endClip });
        return {
          content: [{ type: 'text', text: `Done. MP4 (${r.width}x${r.height}, ${r.duration}s): ${r.url}\nDownload link: ${r.downloadUrl}` }],
          structuredContent: r,
        };
      } catch (err) {
        return { isError: true, content: [{ type: 'text', text: err.message }] };
      }
    },
  );
  return server;
}

async function handle(request) {
  if (!authorized(request)) return Response.json({ error: 'Wrong or missing API key.' }, { status: 401 });
  const server = buildServer();
  const transport = new WebStandardStreamableHTTPServerTransport({ sessionIdGenerator: undefined, enableJsonResponse: true });
  await server.connect(transport);
  return transport.handleRequest(request);
}

export const POST = handle;
export const GET = handle;
export const DELETE = handle;
