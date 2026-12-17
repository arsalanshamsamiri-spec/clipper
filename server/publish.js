// Shared by the API endpoints: auth check, render, upload the MP4 to Vercel Blob.
import { readFile } from 'node:fs/promises';
import { put } from '@vercel/blob';
import { renderVideo, cleanup } from './render.js';

// If RENDER_API_KEY is set, callers must send it as "Authorization: Bearer <key>"
// or as ?key=<key> in the URL (handy for Claude connectors, which can't set headers).
export function authorized(request) {
  const key = process.env.RENDER_API_KEY;
  if (!key) return true;
  const url = new URL(request.url);
  const header = request.headers.get('authorization') || '';
  return header === `Bearer ${key}` || url.searchParams.get('key') === key;
}

export async function renderAndPublish(input) {
  if (!process.env.BLOB_READ_WRITE_TOKEN) {
    throw new Error('Storage is not set up: in your Vercel project open Storage, create a Blob store and connect it, then redeploy.');
  }
  const result = await renderVideo(input);
  try {
    const body = await readFile(result.file);
    const blob = await put(`renders/video-${Date.now()}.mp4`, body, {
      access: 'public',
      contentType: 'video/mp4',
      addRandomSuffix: true,
      multipart: body.length > 20 * 1024 * 1024,
    });
    return {
      url: blob.url,
      downloadUrl: blob.downloadUrl,
      width: result.width,
      height: result.height,
      duration: Number(result.duration.toFixed(2)),
      lines: result.lines,
    };
  } finally {
    await cleanup(result.workDir);
  }
}
