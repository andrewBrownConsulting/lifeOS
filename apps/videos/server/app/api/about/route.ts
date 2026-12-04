import { langParam, VIDEO_ID } from "@/lib/api-errors";
import type { AboutInput } from "@/lib/llm";
import { lookup, Priority, queueStatus } from "@/lib/prepare";

const MAX = 60;
const str = (x: unknown, max: number) => (typeof x === "string" ? x.slice(0, max) : "");

/**
 * POST { videos: [{ id, title, channel, description }], lang, watching? }
 * → { about: { [id]: { title, summary, source } } }
 *
 * Returns what's ready now and queues the rest; ask again later for those.
 */
export async function POST(request: Request) {
  const body = (await request.json().catch(() => null)) as
    | { videos?: unknown; lang?: unknown; watching?: unknown }
    | null;
  const videos: AboutInput[] = (Array.isArray(body?.videos) ? body.videos : [])
    .slice(0, MAX)
    .map((v: Record<string, unknown>) => ({
      id: str(v?.id, 11),
      title: str(v?.title, 200),
      channel: str(v?.channel, 100),
      description: str(v?.description, 2000),
    }))
    .filter((v: AboutInput) => VIDEO_ID.test(v.id) && v.title);
  if (!videos.length) {
    return Response.json({ error: "bad_request", message: "No videos." }, { status: 400 });
  }
  const priority = body?.watching === true ? Priority.Watching : Priority.OnScreen;
  return Response.json({ about: lookup(videos, langParam(body?.lang), priority) });
}

/** How far along the queue is. */
export async function GET() {
  return Response.json(queueStatus());
}
