import { errorResponse, VIDEO_ID } from "@/lib/api-errors";
import { getVideo } from "@/lib/youtube";

export async function GET(request: Request) {
  const id = new URL(request.url).searchParams.get("id") ?? "";
  if (!VIDEO_ID.test(id)) return Response.json({ error: "bad_request", message: "Not a video ID." }, { status: 400 });
  try {
    return Response.json({ video: await getVideo(id) });
  } catch (e) {
    return errorResponse(e);
  }
}
