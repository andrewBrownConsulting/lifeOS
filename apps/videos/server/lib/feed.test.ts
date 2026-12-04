import { describe, expect, it } from "vitest";
import { filterFeed, interleave, isFinished, rankFeed, upNext, type FeedItem } from "./feed";
import { buildMix } from "./mix";
import type { Category, HistoryEntry, Settings, Video } from "./types";

const NOW = new Date("2026-12-04T19:00:00");
let n = 0;
function video(p: Partial<Video> & { cat?: Category } = {}): Video {
  n++;
  return {
    id: p.id ?? `v${n}`,
    title: p.title ?? `A calm video ${n}`,
    description: "",
    channelId: p.channelId ?? `ch${n}`,
    channelTitle: `Channel ${n}`,
    publishedAt: "2026-12-03T10:00:00Z",
    durationSec: p.durationSec ?? 600,
    thumbnail: "",
    ytCategoryId: "22",
    source: p.source ?? { kind: "channel" },
    assignedCategory: p.cat ?? "int",
  };
}
const settings = (p: Partial<Settings> = {}): Settings => ({
  budgetMin: 60,
  intentions: [],
  channels: [],
  discovery: true,
  mutedChannels: [],
  ...p,
});
const entry = (p: Partial<HistoryEntry>): HistoryEntry => ({
  videoId: "x",
  channelId: "x",
  category: "ent",
  minutes: 1,
  date: "2026-12-04",
  status: "watched",
  ...p,
});

describe("feed", () => {
  it("keeps hundreds of videos, dropping Shorts, muted channels and finished ones", () => {
    const videos = Array.from({ length: 300 }, (_, i) =>
      video({ cat: (["ent", "int", "edu"] as Category[])[i % 3] }),
    );
    const short = video({ durationSec: 45 });
    const muted = video({ channelId: "muted" });
    const done = video({});
    const items = rankFeed({
      videos: [...videos, short, muted, done],
      settings: settings({ mutedChannels: [{ id: "muted", title: "M" }] }),
      history: [entry({ videoId: done.id, watchedSec: 590, durationSec: 600 })],
      now: NOW,
    });
    expect(items).toHaveLength(300);
    const ids = new Set(items.map((i) => i.video.id));
    expect(ids.has(short.id) || ids.has(muted.id) || ids.has(done.id)).toBe(false);
  });

  it("keeps half-watched videos in the feed", () => {
    expect(isFinished(entry({ watchedSec: 120, durationSec: 600 }))).toBe(false);
    expect(isFinished(entry({ watchedSec: 120, durationSec: 600, worth: "meh" }))).toBe(true);
    expect(isFinished(entry({ status: "skipped" }))).toBe(true);
  });

  it("interleaves categories to their target shares all the way down", () => {
    const items: FeedItem[] = (["ent", "int", "edu"] as Category[]).flatMap((c) =>
      Array.from({ length: 40 }, (_, i) => ({
        video: video({ cat: c }),
        category: c,
        score: c === "ent" ? 10 - i / 100 : 1, // entertainment scores far higher
        discovery: false,
      })),
    );
    const out = interleave(items, { ent: 0.2, int: 0.3, edu: 0.5 });
    const first30 = out.slice(0, 30);
    const count = (c: Category) => first30.filter((i) => i.category === c).length;
    expect(count("ent")).toBe(6);
    expect(count("int")).toBe(9);
    expect(count("edu")).toBe(15);
  });

  it("spaces out videos from the same channel", () => {
    const items: FeedItem[] = Array.from({ length: 12 }, (_, i) => ({
      video: video({ channelId: i < 6 ? "busy" : `c${i}` }),
      category: "int" as Category,
      score: i < 6 ? 5 : 1,
      discovery: false,
    }));
    const out = interleave(items, { ent: 0, int: 1, edu: 0 });
    expect(out[0].video.channelId).toBe("busy");
    expect(out[1].video.channelId).not.toBe("busy");
  });

  it("filters by intention, including that intention's search results", () => {
    const s = settings({ intentions: [{ id: "a", text: "Learn astronomy", category: "edu" }] });
    const found = video({ source: { kind: "search", intentionId: "a" } });
    const matched = video({ title: "Astronomy for beginners" });
    const other = video({ title: "Cooking pasta" });
    const items = rankFeed({ videos: [found, matched, other], settings: s, history: [], now: NOW });
    const ids = filterFeed(items, { kind: "intention", id: "a" }, s).map((i) => i.video.id);
    expect(ids.sort()).toEqual([found.id, matched.id].sort());
  });

  it("puts the same channel first in Up next", () => {
    const current = video({ channelId: "same" });
    const sibling = video({ channelId: "same" });
    const items = rankFeed({
      videos: [current, ...Array.from({ length: 10 }, () => video()), sibling],
      settings: settings(),
      history: [],
      now: NOW,
    });
    const next = upNext(current, "int", items);
    expect(next[0].video.id).toBe(sibling.id);
    expect(next.some((i) => i.video.id === current.id)).toBe(false);
  });
});

describe("mix from the library", () => {
  it("never puts videos you searched for yourself in the mix", () => {
    const direct = Array.from({ length: 10 }, () => video({ source: { kind: "direct" } }));
    const mix = buildMix({ candidates: direct, settings: settings(), history: [], now: NOW });
    expect(mix.items).toHaveLength(0);
  });
});
