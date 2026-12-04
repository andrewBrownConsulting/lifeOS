import { resolveChannel, YouTubeError } from "@/lib/youtube";

export async function GET(request: Request) {
  const q = new URL(request.url).searchParams.get("q")?.trim();
  if (!q) {
    return Response.json({ error: "bad_request", message: "Missing q" }, { status: 400 });
  }
  try {
    return Response.json({ channel: await resolveChannel(q.slice(0, 200)) });
  } catch (e) {
    if (e instanceof YouTubeError) {
      const status = e.code === "missing_key" ? 503 : e.code === "not_found" ? 404 : 502;
      return Response.json({ error: e.code, message: e.message }, { status });
    }
    throw e;
  }
}
