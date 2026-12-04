import { langParam, VIDEO_ID } from "@/lib/api-errors";
import { getTranscript } from "@/lib/captions";

/**
 * GET ?id=&lang= → { cues: [{ t, d, text }], auto } | { cues: null, reason: "none" | "blocked" }
 * For the watch page's pace control. Usually already on disk from the summaries.
 */
export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const id = params.get("id") ?? "";
  if (!VIDEO_ID.test(id)) {
    return Response.json({ error: "bad_request", message: "Not a video ID." }, { status: 400 });
  }
  const result = await getTranscript(id, langParam(params.get("lang")), true);
  if ("cues" in result) return Response.json(result);
  return Response.json({ cues: null, reason: "blocked" in result ? "blocked" : "none" });
}
