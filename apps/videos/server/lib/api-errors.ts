import { YouTubeError } from "./youtube";

/** Turn a YouTube failure into a JSON response; rethrow anything else. */
export function errorResponse(e: unknown): Response {
  if (e instanceof YouTubeError) {
    const status = e.code === "missing_key" ? 503 : e.code === "not_found" ? 404 : 502;
    return Response.json({ error: e.code, message: e.message }, { status });
  }
  throw e;
}

export const VIDEO_ID = /^[\w-]{11}$/;
export const CHANNEL_ID = /^UC[\w-]{22}$/;

export function langParam(x: unknown): string {
  return typeof x === "string" && /^[a-z]{2,3}$/.test(x) ? x : "en";
}
