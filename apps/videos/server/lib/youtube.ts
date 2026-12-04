import "server-only";
import { cacheLife } from "next/cache";
import { XMLParser } from "fast-xml-parser";
import { inLanguage } from "./language";
import type { Category, Video, VideoSource } from "./types";

/**
 * YouTube data layer. Quota costs (free tier: 10,000 units/day):
 *   playlistItems.list ....... 1 unit per channel (50 long-form uploads, cached ~1h)
 *   channel RSS feed ......... 0 units  (fallback only)
 *   videos.list .............. 1 unit per 50 videos (cached ~1h)
 *   channels.list ............ 1 unit per 50 channels (cached ~1 day)
 *   search.list .............. 100 units (2 per intention a day; each typed search)
 *   channelSections.list ..... 1 unit per discovery seed (cached ~1 day)
 *
 * Caching uses `use cache` + `cacheLife` (Cache Components is on).
 */
const API = "https://www.googleapis.com/youtube/v3";

export class YouTubeError extends Error {
  constructor(
    public code: "missing_key" | "youtube_error" | "not_found",
    message: string,
  ) {
    super(message);
  }
}

function key(): string {
  const k = process.env.YOUTUBE_API_KEY;
  if (!k) {
    throw new YouTubeError(
      "missing_key",
      "Add YOUTUBE_API_KEY to .env.local and restart the dev server.",
    );
  }
  return k;
}

async function api<T>(
  path: string,
  params: Record<string, string>,
): Promise<T> {
  const url = new URL(`${API}/${path}`);
  for (const [k, v] of Object.entries(params)) url.searchParams.set(k, v);
  url.searchParams.set("key", key());
  const res = await fetch(url);
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as {
      error?: { message?: string };
    } | null;
    throw new YouTubeError(
      "youtube_error",
      body?.error?.message ?? `YouTube API returned ${res.status}`,
    );
  }
  return res.json() as Promise<T>;
}

/**
 * Errors thrown inside a `use cache` function lose their class, so cached
 * functions return a Result instead. A failure is cached for seconds only,
 * so a quota error or bad key never sticks.
 */
type Result<T> =
  | { ok: true; data: T }
  | { ok: false; code: YouTubeError["code"]; message: string };

async function attempt<T>(fn: () => Promise<T>): Promise<Result<T>> {
  try {
    return { ok: true, data: await fn() };
  } catch (e) {
    cacheLife("seconds");
    return e instanceof YouTubeError
      ? { ok: false, code: e.code, message: e.message }
      : { ok: false, code: "youtube_error", message: String(e) };
  }
}

function unwrap<T>(r: Result<T>): T {
  if (r.ok) return r.data;
  throw new YouTubeError(r.code, r.message);
}

type ChannelInfo = { id: string; title: string; thumbnail: string };

async function resolveChannelCached(q: string): Promise<Result<ChannelInfo>> {
  "use cache";
  cacheLife("days");
  return attempt(async () => {
    const idMatch = q.match(/(UC[\w-]{22})/);
    const handleMatch = q.match(/@([\w.-]+)/);
    const params: Record<string, string> = { part: "snippet" };
    if (idMatch) params.id = idMatch[1];
    else if (handleMatch) params.forHandle = `@${handleMatch[1]}`;
    else params.forHandle = `@${q.replace(/^.*\//, "")}`;

    const data = await api<{
      items?: {
        id: string;
        snippet: { title: string; thumbnails: { default?: { url: string } } };
      }[];
    }>("channels", params);
    const ch = data.items?.[0];
    if (!ch) throw new YouTubeError("not_found", `No channel found for "${q}".`);
    return {
      id: ch.id,
      title: ch.snippet.title,
      thumbnail: ch.snippet.thumbnails.default?.url ?? "",
    };
  });
}

/** Accepts @handle, a channel ID, or a youtube.com channel URL. */
export async function resolveChannel(input: string): Promise<ChannelInfo> {
  key(); // fail fast with a clear message
  return unwrap(await resolveChannelCached(input.trim()));
}

const xml = new XMLParser({ ignoreAttributes: true });

/** Recent upload IDs from a channel's free RSS feed (no quota). */
async function channelUploadIds(channelId: string): Promise<string[]> {
  "use cache";
  const res = await fetch(
    `https://www.youtube.com/feeds/videos.xml?channel_id=${encodeURIComponent(channelId)}`,
  ).catch(() => null);
  if (!res?.ok) {
    cacheLife("minutes");
    return [];
  }
  cacheLife("hours");
  const feed = xml.parse(await res.text()) as {
    feed?: { entry?: { "yt:videoId": string } | { "yt:videoId": string }[] };
  };
  const entries = feed.feed?.entry;
  const list = Array.isArray(entries) ? entries : entries ? [entries] : [];
  return list.map((e) => e["yt:videoId"]).filter(Boolean).slice(0, 15);
}

/**
 * A channel's latest 50 long-form uploads (1 unit). "UULF" is the uploads
 * playlist without Shorts or live streams; "UU" is every upload.
 */
async function uploadsCached(channelId: string, prefix: "UULF" | "UU"): Promise<Result<string[]>> {
  "use cache";
  cacheLife("hours");
  return attempt(async () => {
    const data = await api<{ items?: { contentDetails: { videoId: string } }[] }>(
      "playlistItems",
      { part: "contentDetails", playlistId: `${prefix}${channelId.slice(2)}`, maxResults: "50" },
    );
    return (data.items ?? []).map((i) => i.contentDetails.videoId);
  });
}

async function channelUploads(channelId: string, limit = 50): Promise<string[]> {
  for (const prefix of ["UULF", "UU"] as const) {
    const r = await uploadsCached(channelId, prefix);
    if (!r.ok && r.code === "missing_key") unwrap(r);
    if (r.ok && r.data.length) return r.data.slice(0, limit);
  }
  return (await channelUploadIds(channelId)).slice(0, limit); // the free RSS feed, last resort
}

async function searchIdsCached(
  query: string,
  day: string,
  lang: string,
  recent: boolean,
): Promise<Result<string[]>> {
  "use cache";
  cacheLife("days");
  return attempt(async () => {
    const params: Record<string, string> = {
      part: "snippet",
      type: "video",
      q: query,
      maxResults: recent ? "50" : "30",
      videoEmbeddable: "true",
      safeSearch: "moderate",
      relevanceLanguage: lang,
    };
    if (recent) {
      // Intention searches: recent, 4–20 minute videos.
      const after = new Date(`${day}T00:00:00Z`);
      after.setUTCDate(after.getUTCDate() - 90);
      params.publishedAfter = after.toISOString();
      params.videoDuration = "medium";
    }
    const data = await api<{ items?: { id: { videoId?: string } }[] }>("search", params);
    return (data.items ?? []).map((i) => i.id.videoId).filter((x): x is string => !!x);
  });
}

const utcDay = () => new Date().toISOString().slice(0, 10); // new cache key each UTC day

/** ISO 8601 duration (PT1H2M3S) → seconds. */
export function parseDuration(iso: string): number {
  const m = iso.match(/P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?/);
  if (!m) return 0;
  const [, d, h, min, s] = m.map((x) => Number(x ?? 0));
  return d * 86400 + h * 3600 + min * 60 + s;
}

interface ApiVideo {
  id: string;
  snippet: {
    title: string;
    description: string;
    channelId: string;
    channelTitle: string;
    publishedAt: string;
    categoryId: string;
    liveBroadcastContent: string;
    defaultAudioLanguage?: string;
    defaultLanguage?: string;
    thumbnails: Record<string, { url: string } | undefined>;
  };
  contentDetails: { duration: string };
  status: { embeddable: boolean };
}

const VIDEO_PARTS = "snippet,contentDetails,status";

async function videoDetailsChunk(ids: string): Promise<Result<ApiVideo[]>> {
  "use cache";
  cacheLife("hours");
  return attempt(async () => {
    const data = await api<{ items?: ApiVideo[] }>("videos", { part: VIDEO_PARTS, id: ids });
    return data.items ?? [];
  });
}

async function videoDetails(ids: string[]): Promise<ApiVideo[]> {
  const sorted = [...new Set(ids)].sort(); // stable chunks cache better
  const chunks: string[] = [];
  for (let i = 0; i < sorted.length; i += 50) chunks.push(sorted.slice(i, i + 50).join(","));
  return (await Promise.all(chunks.map(videoDetailsChunk))).flatMap(unwrap);
}

type ChannelMeta = { id: string; title: string; thumbnail: string; banner?: string; description?: string; handle?: string };

async function channelsChunk(ids: string): Promise<Result<ChannelMeta[]>> {
  "use cache";
  cacheLife("days");
  return attempt(async () => {
    const data = await api<{
      items?: {
        id: string;
        snippet: {
          title: string;
          description: string;
          customUrl?: string;
          thumbnails: Record<string, { url: string } | undefined>;
        };
        brandingSettings?: { image?: { bannerExternalUrl?: string } };
      }[];
    }>("channels", { part: "snippet,brandingSettings", id: ids });
    return (data.items ?? []).map((c) => ({
      id: c.id,
      title: c.snippet.title,
      description: c.snippet.description.slice(0, 1000),
      handle: c.snippet.customUrl,
      thumbnail: (c.snippet.thumbnails.medium ?? c.snippet.thumbnails.default)?.url ?? "",
      banner: c.brandingSettings?.image?.bannerExternalUrl,
    }));
  });
}

async function channelMeta(ids: string[]): Promise<Map<string, ChannelMeta>> {
  const sorted = [...new Set(ids)].sort();
  const chunks: string[] = [];
  for (let i = 0; i < sorted.length; i += 50) chunks.push(sorted.slice(i, i + 50).join(","));
  const results = await Promise.all(chunks.map(channelsChunk));
  // Avatars are nice to have: a failed chunk just means no avatars.
  return new Map(results.flatMap((r) => (r.ok ? r.data : [])).map((c) => [c.id, c]));
}

/** Channels a creator features on their channel page (1 quota unit). */
async function featuredChannelsCached(channelId: string): Promise<Result<string[]>> {
  "use cache";
  cacheLife("days");
  return attempt(async () => {
    const data = await api<{
      items?: { contentDetails?: { channels?: string[] } }[];
    }>("channelSections", { part: "contentDetails", channelId });
    return (data.items ?? []).flatMap((i) => i.contentDetails?.channels ?? []);
  });
}

async function featuredChannels(channelId: string): Promise<string[]> {
  const r = await featuredChannelsCached(channelId);
  return r.ok ? r.data : []; // a seed without featured channels is fine
}

/** Small stable hash, so the daily pick of discovery channels rotates. */
function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return h >>> 0;
}

export const DISCOVERY_CHANNELS_PER_DAY = 12;
const DISCOVERY_VIDEOS_PER_CHANNEL = 10;

function toVideo(v: ApiVideo, source: VideoSource, assignedCategory?: Category, full = false): Video {
  const t = v.snippet.thumbnails;
  return {
    id: v.id,
    title: v.snippet.title,
    description: full ? v.snippet.description : v.snippet.description.slice(0, 300),
    channelId: v.snippet.channelId,
    channelTitle: v.snippet.channelTitle,
    publishedAt: v.snippet.publishedAt,
    durationSec: parseDuration(v.contentDetails.duration),
    thumbnail: (t.medium ?? t.high ?? t.default)?.url ?? "",
    ytCategoryId: v.snippet.categoryId,
    source,
    ...(assignedCategory ? { assignedCategory } : {}),
  };
}

const playable = (v: ApiVideo) => v.status.embeddable && v.snippet.liveBroadcastContent === "none";

function withAvatars(videos: Video[], meta: Map<string, ChannelMeta>): Video[] {
  return videos.map((v) => {
    const thumb = meta.get(v.channelId)?.thumbnail;
    return thumb ? { ...v, channelThumb: thumb } : v;
  });
}

/**
 * Everything the feed can show today: your channels' latest 50 long-form
 * uploads, searches for each intention, and recent videos from channels
 * your channels feature. Typically several hundred videos.
 */
export async function getLibrary(input: {
  /** Channels you follow. */
  channels: { id: string; category: Category }[];
  /** One search per intention. */
  searches: { intentionId: string; query: string; category: Category }[];
  /** Followed channels whose featured channels we explore. */
  seeds: { id: string; title: string }[];
  /** Channel IDs never to return (muted). */
  exclude: string[];
  /** Viewer's language (ISO 639-1); videos from channels you don't follow must match it. */
  lang: string;
}): Promise<Video[]> {
  key(); // fail fast with a clear message

  type Src = VideoSource & { category?: Category };
  const sources = new Map<string, Src>();
  const followed = new Set(input.channels.map((c) => c.id));
  const excluded = new Set(input.exclude);
  const day = utcDay();

  const [channelLists, searchLists, featuredLists] = await Promise.all([
    Promise.all(input.channels.map((c) => channelUploads(c.id))),
    Promise.all(
      input.searches.map(async (q) => {
        const r = await searchIdsCached(q.query, day, input.lang, true);
        if (!r.ok && r.code === "missing_key") unwrap(r);
        return r.ok ? r.data : []; // one failed search shouldn't empty the feed
      }),
    ),
    Promise.all(input.seeds.map((seed) => featuredChannels(seed.id))),
  ]);

  channelLists.flat().forEach((id) => sources.set(id, { kind: "channel" }));

  searchLists.forEach((ids, n) => {
    const search = input.searches[n];
    for (const id of ids) {
      if (!sources.has(id)) {
        sources.set(id, { kind: "search", intentionId: search.intentionId, category: search.category });
      }
    }
  });

  const via = new Map<string, { id: string; title: string }>();
  featuredLists.forEach((ids, n) => {
    for (const id of ids) {
      if (!followed.has(id) && !excluded.has(id) && !via.has(id)) via.set(id, input.seeds[n]);
    }
  });
  const picked = [...via.keys()]
    .sort((a, b) => hash(a + day) - hash(b + day))
    .slice(0, DISCOVERY_CHANNELS_PER_DAY);
  const discoveryLists = await Promise.all(
    picked.map((id) => channelUploads(id, DISCOVERY_VIDEOS_PER_CHANNEL)),
  );
  discoveryLists.forEach((ids, n) => {
    const seed = via.get(picked[n])!;
    for (const id of ids) {
      if (!sources.has(id)) {
        sources.set(id, { kind: "featured", viaChannelId: seed.id, viaTitle: seed.title });
      }
    }
  });

  const details = await videoDetails([...sources.keys()]);
  const channelCategory = new Map(input.channels.map((c) => [c.id, c.category]));

  const keep = (v: ApiVideo) =>
    playable(v) &&
    !excluded.has(v.snippet.channelId) &&
    // Followed channels are trusted as they are; others must be in your language.
    (followed.has(v.snippet.channelId) || inLanguage(v.snippet, input.lang));

  const videos = details.filter(keep).map((v) => {
    const { category, ...source } = sources.get(v.id)!;
    return toVideo(v, source as VideoSource, channelCategory.get(v.snippet.channelId) ?? category);
  });

  const meta = await channelMeta(videos.map((v) => v.channelId));
  return withAvatars(videos, meta);
}

/** A search you typed (100 units, cached for the day). */
export async function searchVideos(query: string, lang: string): Promise<Video[]> {
  key();
  const ids = unwrap(await searchIdsCached(query, utcDay(), lang, false));
  const videos = (await videoDetails(ids))
    .filter(playable)
    .map((v) => toVideo(v, { kind: "direct" }));
  const order = new Map(ids.map((id, i) => [id, i]));
  videos.sort((a, b) => order.get(a.id)! - order.get(b.id)!);
  return withAvatars(videos, await channelMeta(videos.map((v) => v.channelId)));
}

/** One video with its full description and channel avatar. */
export async function getVideo(id: string): Promise<Video> {
  key();
  const [v] = await videoDetails([id]);
  if (!v) throw new YouTubeError("not_found", "That video isn't available.");
  const [video] = withAvatars(
    [toVideo(v, { kind: "direct" }, undefined, true)],
    await channelMeta([v.snippet.channelId]),
  );
  return video;
}

/** A channel's page: its details and latest uploads. */
export async function getChannelPage(
  channelId: string,
): Promise<{ channel: ChannelMeta; videos: Video[] }> {
  key();
  const meta = await channelMeta([channelId]);
  const channel = meta.get(channelId);
  if (!channel) throw new YouTubeError("not_found", "That channel isn't available.");
  const ids = await channelUploads(channelId);
  const videos = (await videoDetails(ids))
    .filter(playable)
    .map((v) => toVideo(v, { kind: "direct" }))
    .map((v) => ({ ...v, channelThumb: channel.thumbnail }))
    .sort((a, b) => b.publishedAt.localeCompare(a.publishedAt));
  return { channel, videos };
}
