import { CHANNEL_ID, errorResponse, langParam } from "@/lib/api-errors";
import { CATEGORIES, type Category } from "@/lib/types";
import { prepare } from "@/lib/prepare";
import { rememberForPrewarm } from "@/lib/prewarm";
import { getLibrary } from "@/lib/youtube";

const isCategory = (c: unknown): c is Category => CATEGORIES.includes(c as Category);
const isString = (x: unknown): x is string => typeof x === "string" && x.length > 0;

type Body = {
  channels?: { id?: unknown; category?: unknown }[];
  searches?: { intentionId?: unknown; query?: unknown; category?: unknown }[];
  seeds?: { id?: unknown; title?: unknown }[];
  exclude?: unknown[];
  lang?: unknown;
};

export async function POST(request: Request) {
  const body = (await request.json().catch(() => null)) as Body | null;
  const list = <T,>(x: T[] | undefined) => (Array.isArray(x) ? x : []);

  const channels = list(body?.channels)
    .filter((c) => isString(c.id) && CHANNEL_ID.test(c.id) && isCategory(c.category))
    .slice(0, 50)
    .map((c) => ({ id: c.id as string, category: c.category as Category }));
  const searches = list(body?.searches)
    .filter((s) => isString(s.intentionId) && isString(s.query) && isCategory(s.category))
    .slice(0, 10) // each search costs 100 quota units, cached for the day
    .map((s) => ({
      intentionId: s.intentionId as string,
      query: (s.query as string).trim().slice(0, 120),
      category: s.category as Category,
    }));
  const seeds = list(body?.seeds)
    .filter((s) => isString(s.id) && CHANNEL_ID.test(s.id) && isString(s.title))
    .slice(0, 5)
    .map((s) => ({ id: s.id as string, title: (s.title as string).slice(0, 100) }));
  const exclude = list(body?.exclude).filter(isString).slice(0, 500);

  try {
    const lang = langParam(body?.lang);
    const videos = await getLibrary({ channels, searches, seeds, exclude, lang });
    // Describe the whole library in the background, so it's ready as you scroll.
    prepare(
      videos.map((v) => ({ id: v.id, title: v.title, channel: v.channelTitle, description: v.description })),
      lang,
    );
    rememberForPrewarm({ channels, seeds, lang });
    return Response.json({ videos });
  } catch (e) {
    return errorResponse(e);
  }
}
