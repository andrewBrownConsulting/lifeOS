/**
 * The home feed: every video in today's library, ranked and interleaved so
 * the feed itself keeps your balance. It is long but finite: it holds what
 * your sources produced today, and it ends.
 */
import { categoryTargets, intentionMatch, RULES, scoreVideo } from "./mix";
import type { Category, HistoryEntry, Settings, Video } from "./types";

export const FEED_RULES = {
  maxDurationSec: 4 * 60 * 60,
  channelGap: 4, // try not to show a channel again within this many videos
  finishedShare: 0.9, // watched this much counts as finished
  followedBonus: 0.5,
};

export interface FeedItem {
  video: Video;
  category: Category;
  score: number;
  /** From a channel you don't follow. */
  discovery: boolean;
}

/** Done with: skipped, answered, or watched to (nearly) the end. */
export function isFinished(entry: HistoryEntry | undefined, durationSec?: number): boolean {
  if (!entry) return false;
  if (entry.status === "skipped" || entry.worth) return true;
  const dur = entry.durationSec ?? durationSec;
  if (entry.watchedSec === undefined || !dur) return entry.status === "watched";
  return entry.watchedSec >= dur * FEED_RULES.finishedShare;
}

export function isShort(video: Video): boolean {
  return video.durationSec < RULES.minDurationSec || /#shorts?\b/i.test(video.title);
}

/** Videos the feed may show at all. */
export function feedEligible(
  video: Video,
  settings: Settings,
  history: Map<string, HistoryEntry>,
): boolean {
  return (
    !isShort(video) &&
    video.durationSec <= FEED_RULES.maxDurationSec &&
    !settings.mutedChannels.some((m) => m.id === video.channelId) &&
    !isFinished(history.get(video.id), video.durationSec)
  );
}

export function rankFeed(input: {
  videos: Video[];
  settings: Settings;
  history: HistoryEntry[];
  now?: Date;
}): FeedItem[] {
  const { settings, history } = input;
  const now = input.now ?? new Date();
  const byId = new Map(history.map((h) => [h.videoId, h]));
  const followed = new Set(settings.channels.map((c) => c.id));

  const seen = new Set<string>();
  const scored: FeedItem[] = [];
  for (const video of input.videos) {
    if (seen.has(video.id) || !feedEligible(video, settings, byId)) continue;
    seen.add(video.id);
    const s = scoreVideo(video, settings, history, now);
    let score = s.score;
    if (followed.has(video.channelId)) score += FEED_RULES.followedBonus;
    scored.push({
      video,
      category: s.category,
      score,
      discovery: !followed.has(video.channelId),
    });
  }

  return interleave(scored, categoryTargets(history, now));
}

/**
 * Lay videos out so each category gets its target share all the way down,
 * best first within a category, without one channel crowding a screen.
 */
export function interleave(items: FeedItem[], targets: Record<Category, number>): FeedItem[] {
  const queues = new Map<Category, FeedItem[]>();
  for (const item of [...items].sort((a, b) => b.score - a.score)) {
    const q = queues.get(item.category) ?? [];
    q.push(item);
    queues.set(item.category, q);
  }
  const placed: Record<Category, number> = { ent: 0, int: 0, edu: 0 };
  const out: FeedItem[] = [];

  while (out.length < items.length) {
    // The category furthest behind its target share goes next.
    let cat: Category | undefined;
    let behind = -Infinity;
    for (const [c, q] of queues) {
      if (!q.length) continue;
      const gap = targets[c] * (out.length + 1) - placed[c];
      if (gap > behind) {
        behind = gap;
        cat = c;
      }
    }
    if (!cat) break;
    const q = queues.get(cat)!;
    const recent = new Set(out.slice(-FEED_RULES.channelGap).map((i) => i.video.channelId));
    const pick = q.findIndex((i) => !recent.has(i.video.channelId));
    const [item] = q.splice(pick === -1 ? 0 : pick, 1);
    out.push(item);
    placed[cat]++;
  }
  return out;
}

export type FeedFilter =
  | { kind: "all" }
  | { kind: "category"; category: Category }
  | { kind: "new" }
  | { kind: "following" }
  | { kind: "intention"; id: string };

export function filterFeed(items: FeedItem[], filter: FeedFilter, settings: Settings): FeedItem[] {
  switch (filter.kind) {
    case "all":
      return items;
    case "category":
      return items.filter((i) => i.category === filter.category);
    case "new":
      return items.filter((i) => i.discovery);
    case "following":
      return items.filter((i) => !i.discovery);
    case "intention": {
      const intention = settings.intentions.find((x) => x.id === filter.id);
      if (!intention) return items;
      return items.filter((i) => {
        if (i.video.source.kind === "search" && i.video.source.intentionId === intention.id) return true;
        return intentionMatch(i.video, [intention]).strength >= 0.34;
      });
    }
  }
}

/** Recommendations beside a video: same channel first, then its category. */
export function upNext(
  current: Video,
  category: Category,
  feed: FeedItem[],
  count = 20,
): FeedItem[] {
  const others = feed.filter((i) => i.video.id !== current.id);
  const sameChannel = others.filter((i) => i.video.channelId === current.channelId).slice(0, 3);
  const taken = new Set(sameChannel.map((i) => i.video.id));
  const words = new Set(current.title.toLowerCase().split(/\W+/).filter((w) => w.length > 3));
  const related = others
    .filter((i) => !taken.has(i.video.id))
    .map((i, rank) => {
      const overlap = i.video.title
        .toLowerCase()
        .split(/\W+/)
        .filter((w) => words.has(w)).length;
      // Keep the feed's balanced order, nudged toward related videos.
      return { i, v: -rank / 40 + overlap + (i.category === category ? 0.5 : 0) };
    })
    .sort((a, b) => b.v - a.v)
    .map((x) => x.i);
  return [...sameChannel, ...related].slice(0, count);
}
