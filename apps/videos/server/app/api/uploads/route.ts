import { CHANNEL_ID, errorResponse } from "@/lib/api-errors";
import { getChannelPage } from "@/lib/youtube";

export async function GET(request: Request) {
  const id = new URL(request.url).searchParams.get("id") ?? "";
  if (!CHANNEL_ID.test(id)) return Response.json({ error: "bad_request", message: "Not a channel ID." }, { status: 400 });
  try {
    return Response.json(await getChannelPage(id));
  } catch (e) {
    return errorResponse(e);
  }
}
