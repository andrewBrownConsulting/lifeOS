/**
 * The mediaOS mix builder, version 1.
 *
 * Picks a finite set of videos that fits a time budget, balances
 * entertainment / interests / education across the week, and favours
 * what you've told us was worth it — never what keeps you watching longest.
 *
 * Everything here is a pure function so it can be tested and explained.
 */
import { CATEGORY_META, categoryFromYouTube } from "./categories";
import { localDate, weekDates } from "./dates";
import { dayNumber } from "./discovery";
import {
  CATEGORIES,
  type Category,
  type HistoryEntry,
  type Intention,
  type Mix,
  type MixItem,
  type Settings,
  type Video,
} from "./types";

export const RULES = {
  minDurationSec: 181, // no Shorts (they can run up to 3 minutes)
  maxDurationSec: 60 * 60,
  maxPerChannel: 2,
  maxItems: 12,
  budgetOverflow: 1.1, // may run 10% over budget to fit a good video
  weekCorrection: 0.5, // how hard to lean against the week's imbalance
  minWeekMinutes: 30, // below this, the week says nothing yet
  // Discovery: the daily "Something new" slot.
  discoveryShare: 0.2, // of the budget, adapting between min and max
  discoveryShareMin: 0.1,
  discoveryShareMax: 0.3,
  discoveryFirstMaxSec: 20 * 60, // the first discovery may run past the share, up to this
  discoveryLookbackDays: 30,
  muteAfterNo: 2, // "Not worth it" answers before a new channel is muted
  seedCount: 5, // followed channels whose featured channels we explore
};

const WEIGHTS = {
  intention: 2,
  worth: 1.5,
  freshness: 1,
  durationFit: 0.5,
  clickbait: -2,
  categoryNeed: 4,
  discoveryNeed: 1.5, // pulls in one discovery if there's none yet
};

const STOPWORDS = new Set(
  "the and for with you your are was this that from how why what into more less get about have just make than then them they our out not all can".split(
    " ",
  ),
);

export function tokens(text: string): Set<string> {
  return new Set(
    text
      .toLowerCase()
      .split(/[^\p{L}\p{N}]+/u)
      .filter((w) => w.length >= 3 && !STOPWORDS.has(w)),
  );
}

export function categorize(video: Video, settings: Settings): Category {
  if (video.assignedCategory) return video.assignedCategory;
  const channel = settings.channels.find((c) => c.id === video.channelId);
  return channel?.category ?? categoryFromYouTube(video.ytCategoryId);
}

/** Best-matching intention and how strongly (0–1) the video matches it. */
export function intentionMatch(
  video: Video,
  intentions: Intention[],
): { intention?: Intention; strength: number } {
  const words = tokens(`${video.title} ${video.description}`);
  let best: { intention?: Intention; strength: number } = { strength: 0 };
  for (const intention of intentions) {
    const want = tokens(intention.text);
    if (!want.size) continue;
    let hit = 0;
    for (const w of want) if (words.has(w)) hit++;
    let strength = hit / want.size;
    if (
      video.source.kind === "search" &&
      video.source.intentionId === intention.id
    ) {
      strength = Math.max(strength, 0.6);
    }
    if (strength > best.strength) best = { intention, strength };
  }
  return best;
}

/** −1…1: how worth it this channel has been, from "Worth it?" answers. */
export function channelWorth(channelId: string, history: HistoryEntry[]): number {
  let sum = 0;
  let n = 0;
  for (const h of history) {
    if (h.channelId !== channelId) continue;
    n++;
    if (h.worth === "yes") sum += 1;
    else if (h.worth === "no") sum -= 1;
    else if (h.status === "skipped") sum -= 0.25;
  }
  return sum / (n + 2); // +2 keeps one answer from dominating
}

export function freshness(publishedAt: string, now: Date): number {
  const days = (now.getTime() - new Date(publishedAt).getTime()) / 86_400_000;
  return Math.exp(-Math.max(0, days) / 14);
}

export function durationFit(sec: number): number {
  const min = sec / 60;
  if (min < 5) return 0.7;
  if (min <= 30) return 1;
  return Math.max(0.3, 1 - ((min - 30) / 30) * 0.7);
}

const BAIT_PHRASES = [
  "you won't believe",
  "you wont believe",
  "gone wrong",
  "shocking",
  "insane",
  "destroyed",
  "must watch",
  "will blow your mind",
];

/** 0…1: how much the title looks like clickbait. */
export function clickbait(title: string): number {
  const t = title.toLowerCase();
  let score = 0;
  const words = title.split(/\s+/).filter((w) => /[A-Za-z]{4,}/.test(w));
  const caps = words.filter((w) => w === w.toUpperCase()).length;
  if (words.length && caps / words.length >= 0.5) score += 0.5;
  if (/[!?]{2,}/.test(title)) score += 0.3;
  if (BAIT_PHRASES.some((p) => t.includes(p))) score += 0.5;
  return Math.min(1, score);
}

/** Minutes watched per category over the week containing `now`. */
export function weekMinutes(
  history: HistoryEntry[],
  now: Date,
): Record<Category, number> {
  const days = new Set(weekDates(now));
  const out: Record<Category, number> = { ent: 0, int: 0, edu: 0 };
  for (const h of history) {
    if (h.status === "watched" && days.has(h.date)) out[h.category] += h.minutes;
  }
  return out;
}

/**
 * Share of today's budget each category should get. Starts at a third
 * each, then leans against whatever the week has had too much of.
 */
export function categoryTargets(
  history: HistoryEntry[],
  now: Date,
): Record<Category, number> {
  const base = 1 / CATEGORIES.length;
  const week = weekMinutes(history, now);
  const total = CATEGORIES.reduce((a, c) => a + week[c], 0);
  const raw = {} as Record<Category, number>;
  for (const c of CATEGORIES) {
    const share = total >= RULES.minWeekMinutes ? week[c] / total : base;
    raw[c] = Math.min(0.6, Math.max(0.15, base + RULES.weekCorrection * (base - share)));
  }
  const sum = CATEGORIES.reduce((a, c) => a + raw[c], 0);
  for (const c of CATEGORIES) raw[c] /= sum;
  return raw;
}

/** From a channel you don't follow: featured by one you do, or found by search. */
export function isDiscovery(video: Video, settings: Settings): boolean {
  if (settings.channels.some((c) => c.id === video.channelId)) return false;
  return video.source.kind === "featured" || video.source.kind === "search";
}

/**
 * Share of the budget for discovery. Starts at 20%, then moves toward
 * 10% or 30% depending on whether recent discoveries were worth it.
 */
export function discoveryShare(history: HistoryEntry[], now: Date): number {
  const since = localDate(new Date(now.getTime() - RULES.discoveryLookbackDays * 86_400_000));
  const rated = history.filter((h) => h.discovery && h.worth && h.date >= since);
  if (rated.length < 3) return RULES.discoveryShare;
  const yes = rated.filter((h) => h.worth === "yes").length;
  const no = rated.filter((h) => h.worth === "no").length;
  const share = RULES.discoveryShare + 0.1 * ((yes - no) / rated.length);
  return Math.min(RULES.discoveryShareMax, Math.max(RULES.discoveryShareMin, share));
}

export function discoveryItemCap(share: number): number {
  return share >= 0.25 ? 3 : share <= 0.12 ? 1 : 2;
}

/** A new channel you've said "Not worth it" to often enough to mute. */
export function shouldMute(
  channelId: string,
  history: HistoryEntry[],
  settings: Settings,
): boolean {
  if (settings.channels.some((c) => c.id === channelId)) return false;
  const nos = history.filter((h) => h.channelId === channelId && h.worth === "no").length;
  return nos >= RULES.muteAfterNo;
}

/**
 * Followed channels whose "featured channels" we explore today: the ones
 * you've found most worth it first, then the rest in a daily rotation.
 * Channels you've mostly disliked are left out.
 */
export function discoverySeeds(
  settings: Settings,
  history: HistoryEntry[],
  date: string,
): { id: string; title: string }[] {
  const rated = settings.channels
    .map((c) => ({ c, w: channelWorth(c.id, history) }))
    .filter((x) => x.w >= 0);
  const liked = rated.filter((x) => x.w > 0).sort((a, b) => b.w - a.w);
  const rest = rated.filter((x) => x.w === 0);
  const offset = rest.length ? dayNumber(date) % rest.length : 0;
  const rotated = [...rest.slice(offset), ...rest.slice(0, offset)];
  return [...liked, ...rotated]
    .slice(0, RULES.seedCount)
    .map(({ c }) => ({ id: c.id, title: c.title }));
}

interface Scored {
  video: Video;
  category: Category;
  score: number;
  match: ReturnType<typeof intentionMatch>;
  worth: number;
  fresh: number;
  discovery: boolean;
}

export function scoreVideo(
  video: Video,
  settings: Settings,
  history: HistoryEntry[],
  now: Date,
): Scored {
  const match = intentionMatch(video, settings.intentions);
  const worth = channelWorth(video.channelId, history);
  const fresh = freshness(video.publishedAt, now);
  const score =
    WEIGHTS.intention * match.strength +
    WEIGHTS.worth * worth +
    WEIGHTS.freshness * fresh +
    WEIGHTS.durationFit * durationFit(video.durationSec) +
    WEIGHTS.clickbait * clickbait(video.title);
  return {
    video,
    category: categorize(video, settings),
    score,
    match,
    worth,
    fresh,
    discovery: isDiscovery(video, settings),
  };
}

function eligible(video: Video, seen: Set<string>, muted: Set<string>): boolean {
  return (
    !seen.has(video.id) &&
    !muted.has(video.channelId) &&
    video.durationSec >= RULES.minDurationSec &&
    video.durationSec <= RULES.maxDurationSec &&
    !/#shorts/i.test(video.title)
  );
}

function explain(
  s: Scored,
  targets: Record<Category, number>,
  history: HistoryEntry[],
  now: Date,
): string {
  const { video, match } = s;
  if (s.discovery) {
    if (s.worth > 0) {
      return `On trial: you found ${video.channelTitle} worth it last time. Keep it?`;
    }
    if (video.source.kind === "featured") {
      const viaWorth = channelWorth(video.source.viaChannelId, history);
      return `New to you: recommended by ${video.source.viaTitle}, ${
        viaWorth > 0.2 ? "a channel you found worth it" : "a channel you follow"
      }.`;
    }
    if (match.intention) {
      return `New to you: found for your intention "${match.intention.text}".`;
    }
    return `New to you: from ${video.channelTitle}.`;
  }
  if (match.intention && match.strength >= 0.34) {
    return `Matches your intention "${match.intention.text}".`;
  }
  if (s.worth > 0.2) return `You've found ${video.channelTitle} worth it before.`;
  if (targets[s.category] > 1 / 3 + 0.03) {
    return `Balances your week: you've had less ${CATEGORY_META[s.category].label.toLowerCase()} lately.`;
  }
  const days = Math.floor(
    (now.getTime() - new Date(video.publishedAt).getTime()) / 86_400_000,
  );
  if (days <= 1) {
    return `New from ${video.channelTitle}, uploaded ${days === 0 ? "today" : "yesterday"}.`;
  }
  return `From ${video.channelTitle}, a channel you follow.`;
}

/** Interleave categories so the mix flows; learning earlier in the day. */
function order(items: MixItem[], now: Date): MixItem[] {
  const seq: Category[] =
    now.getHours() < 12 ? ["edu", "int", "ent"] : ["int", "edu", "ent"];
  const queues = seq.map((c) =>
    items.filter((i) => i.category === c).sort((a, b) => b.score - a.score),
  );
  const out: MixItem[] = [];
  while (queues.some((q) => q.length)) {
    for (const q of queues) {
      const next = q.shift();
      if (next) out.push(next);
    }
  }
  // Open with something familiar; discoveries come a little later.
  const firstFamiliar = out.findIndex((i) => !i.discovery);
  if (out[0]?.discovery && firstFamiliar > 0) {
    [out[0], out[firstFamiliar]] = [out[firstFamiliar], out[0]];
  }
  return out;
}

export function buildMix(input: {
  candidates: Video[];
  settings: Settings;
  history: HistoryEntry[];
  now?: Date;
}): Mix {
  const { candidates, settings, history } = input;
  const now = input.now ?? new Date();
  const budgetSec = settings.budgetMin * 60;
  const seen = new Set(history.map((h) => h.videoId));
  const muted = new Set((settings.mutedChannels ?? []).map((m) => m.id));
  const targets = categoryTargets(history, now);

  const share = discoveryShare(history, now);
  const discoverySec = share * budgetSec;
  const discoveryItems = settings.discovery === false ? 0 : discoveryItemCap(share);

  const unique = new Map<string, Video>();
  for (const v of candidates) {
    // Videos you searched for yourself are never part of the mix.
    if (v.source.kind === "direct") continue;
    if (!unique.has(v.id)) unique.set(v.id, v);
  }
  const pool = [...unique.values()]
    .filter((v) => eligible(v, seen, muted))
    .map((v) => scoreVideo(v, settings, history, now));

  const chosen: Scored[] = [];
  const usedCat: Record<Category, number> = { ent: 0, int: 0, edu: 0 };
  const perChannel = new Map<string, number>();
  let used = 0;
  let discCount = 0;
  let discUsed = 0;

  const fits = (s: Scored): boolean => {
    const dur = s.video.durationSec;
    if (used + dur > budgetSec * RULES.budgetOverflow) return false;
    const channelCount = perChannel.get(s.video.channelId) ?? 0;
    if (!s.discovery) return channelCount < RULES.maxPerChannel;
    if (channelCount >= 1 || discCount >= discoveryItems) return false;
    const cap = discCount === 0 ? Math.max(discoverySec, RULES.discoveryFirstMaxSec) : discoverySec;
    return discUsed + dur <= cap;
  };

  while (chosen.length < RULES.maxItems) {
    let best: { s: Scored; value: number } | undefined;
    for (const s of pool) {
      if (chosen.includes(s) || !fits(s)) continue;
      const targetSec = targets[s.category] * budgetSec;
      const need = Math.max(0, targetSec - usedCat[s.category]) / budgetSec;
      const over = usedCat[s.category] >= targetSec ? 1 : 0;
      const discoveryBonus = s.discovery && discCount === 0 ? WEIGHTS.discoveryNeed : 0;
      const value = s.score + WEIGHTS.categoryNeed * need - over + discoveryBonus;
      if (!best || value > best.value) best = { s, value };
    }
    if (!best) break;
    const { s } = best;
    chosen.push(s);
    used += s.video.durationSec;
    usedCat[s.category] += s.video.durationSec;
    perChannel.set(s.video.channelId, (perChannel.get(s.video.channelId) ?? 0) + 1);
    if (s.discovery) {
      discCount++;
      discUsed += s.video.durationSec;
    }
  }

  const items = chosen.map<MixItem>((s) => ({
    video: s.video,
    category: s.category,
    score: Math.round(s.score * 100) / 100,
    why: explain(s, targets, history, now),
    ...(s.discovery ? { discovery: true } : {}),
  }));
  return { date: localDate(now), items: order(items, now) };
}
