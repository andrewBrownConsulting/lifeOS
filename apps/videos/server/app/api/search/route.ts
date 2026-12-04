import { errorResponse, langParam } from "@/lib/api-errors";
import { searchVideos } from "@/lib/youtube";

export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const q = params.get("q")?.trim().slice(0, 120);
  if (!q) return Response.json({ error: "bad_request", message: "Type something to search for." }, { status: 400 });
  try {
    return Response.json({ videos: await searchVideos(q.toLowerCase(), langParam(params.get("lang"))) });
  } catch (e) {
    return errorResponse(e);
  }
}
