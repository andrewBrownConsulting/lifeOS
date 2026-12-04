import { describe, expect, it } from "vitest";
import { todaysSearch } from "./discovery";
import { inLanguage } from "./language";
import {
  buildMix,
  categoryTargets,
  channelWorth,
  clickbait,
  discoveryItemCap,
  discoverySeeds,
  discoveryShare,
  intentionMatch,
  shouldMute,
} from "./mix";
import type { Category, HistoryEntry, Settings, Video } from "./types";

const NOW = new Date("2026-12-04T19:00:00");

let n = 0;
function video(p: Partial<Video> & { cat?: Category } = {}): Video {
  n++;
  return {
    id: p.id ?? `v${n}`,
    title: p.title ?? `A calm video ${n}`,
    description: p.description ?? "",
    channelId: p.channelId ?? `ch${n}`,
    channelTitle: p.channelTitle ?? `Channel ${n}`,
    publishedAt: p.publishedAt ?? "2026-12-03T10:00:00Z",
    durationSec: p.durationSec ?? 600,
    thumbnail: "",
    ytCategoryId: "22",
    source: p.source ?? { kind: "channel" },
    assignedCategory: p.cat ?? p.assignedCategory ?? "int",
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

const watched = (p: Partial<HistoryEntry>): HistoryEntry => ({
  videoId: `h${++n}`,
  channelId: "x",
  category: "ent",
  minutes: 30,
  date: "2026-12-01",
  status: "watched",
  ...p,
});

const pool = (count: number) =>
  (["ent", "int", "edu"] as Category[]).flatMap((cat) =>
    Array.from({ length: count }, () => video({ cat })),
  );

describe("buildMix", () => {
  it("stays within the budget, allowing 10% overflow", () => {
    const mix = buildMix({ candidates: pool(10), settings: settings(), history: [], now: NOW });
    const total = mix.items.reduce((a, i) => a + i.video.durationSec, 0);
    expect(mix.items.length).toBeGreaterThan(0);
    expect(total).toBeLessThanOrEqual(60 * 60 * 1.1);
  });

  it("is finite even with a huge candidate pool", () => {
    const mix = buildMix({
      candidates: pool(200).map((v) => ({ ...v, durationSec: 150 })),
      settings: settings({ budgetMin: 180 }),
      history: [],
      now: NOW,
    });
    expect(mix.items.length).toBeLessThanOrEqual(12);
  });

  it("excludes Shorts, very long videos and anything already seen", () => {
    const short = video({ durationSec: 45 });
    const tagged = video({ title: "Quick tip #shorts" });
    const long = video({ durationSec: 3 * 3600 });
    const seen = video();
    const ok = video();
    const mix = buildMix({
      candidates: [short, tagged, long, seen, ok],
      settings: settings(),
      history: [watched({ videoId: seen.id })],
      now: NOW,
    });
    expect(mix.items.map((i) => i.video.id)).toEqual([ok.id]);
  });

  it("takes at most two videos from one channel", () => {
    const same = Array.from({ length: 6 }, () =>
      video({ channelId: "solo", durationSec: 300 }),
    );
    const mix = buildMix({ candidates: same, settings: settings(), history: [], now: NOW });
    expect(mix.items).toHaveLength(2);
  });

  it("balances categories when the week is even", () => {
    const mix = buildMix({ candidates: pool(10), settings: settings(), history: [], now: NOW });
    const counts = { ent: 0, int: 0, edu: 0 };
    mix.items.forEach((i) => counts[i.category]++);
    expect(counts.ent).toBeGreaterThan(0);
    expect(counts.int).toBeGreaterThan(0);
    expect(counts.edu).toBeGreaterThan(0);
    expect(Math.max(...Object.values(counts)) - Math.min(...Object.values(counts))).toBeLessThanOrEqual(1);
  });

  it("leans away from a category the week has had too much of", () => {
    const history = [
      watched({ category: "ent", minutes: 200, date: "2026-12-01" }),
      watched({ category: "edu", minutes: 20, date: "2026-12-02" }),
    ];
    const mix = buildMix({ candidates: pool(10), settings: settings({ budgetMin: 90 }), history, now: NOW });
    const mins = { ent: 0, int: 0, edu: 0 };
    mix.items.forEach((i) => (mins[i.category] += i.video.durationSec));
    expect(mins.edu).toBeGreaterThan(mins.ent);
  });

  it("interleaves categories rather than grouping them", () => {
    const mix = buildMix({ candidates: pool(10), settings: settings(), history: [], now: NOW });
    const cats = mix.items.map((i) => i.category);
    for (let i = 1; i < Math.min(3, cats.length); i++) expect(cats[i]).not.toBe(cats[i - 1]);
  });

  it("explains every choice", () => {
    const mix = buildMix({ candidates: pool(5), settings: settings(), history: [], now: NOW });
    for (const item of mix.items) expect(item.why.length).toBeGreaterThan(10);
  });

  it("prefers channels you found worth it over ones you didn't", () => {
    const good = video({ channelId: "good", channelTitle: "Good", durationSec: 1500 });
    const bad = video({ channelId: "bad", channelTitle: "Bad", durationSec: 1500 });
    const history = [
      watched({ channelId: "good", worth: "yes", category: "int", date: "2026-11-01" }),
      watched({ channelId: "bad", worth: "no", category: "int", date: "2026-11-01" }),
    ];
    const mix = buildMix({
      candidates: [bad, good],
      settings: settings({ budgetMin: 25 }),
      history,
      now: NOW,
    });
    expect(mix.items.map((i) => i.video.channelId)).toEqual(["good"]);
    expect(mix.items[0].why).toContain("worth it before");
  });
});

describe("scoring signals", () => {
  it("matches intentions by keywords", () => {
    const v = video({ title: "How the brain learns new skills" });
    const m = intentionMatch(v, [
      { id: "a", text: "Understand how the brain learns", category: "edu" },
      { id: "b", text: "Get into synths", category: "int" },
    ]);
    expect(m.intention?.id).toBe("a");
    expect(m.strength).toBeGreaterThan(0.5);
  });

  it("scores worth from answers, not from watch time", () => {
    expect(channelWorth("c", [watched({ channelId: "c", worth: "yes" })])).toBeGreaterThan(0);
    expect(channelWorth("c", [watched({ channelId: "c", worth: "no", minutes: 600 })])).toBeLessThan(0);
  });

  it("flags clickbait titles", () => {
    expect(clickbait("YOU WON'T BELIEVE WHAT HAPPENED!!")).toBeGreaterThan(0.8);
    expect(clickbait("A short history of paper")).toBe(0);
  });

  it("targets an even split with no history", () => {
    const t = categoryTargets([], NOW);
    expect(t.ent).toBeCloseTo(1 / 3);
    expect(t.edu).toBeCloseTo(1 / 3);
  });
});

const featured = (p: Partial<Video> = {}) =>
  video({ source: { kind: "featured", viaChannelId: "seed", viaTitle: "Seed Channel" }, ...p });

describe("discovery", () => {
  it("adds a small 'Something new' slot to the mix", () => {
    const mix = buildMix({
      candidates: [...pool(10), ...Array.from({ length: 6 }, () => featured())],
      settings: settings({ budgetMin: 90 }),
      history: [],
      now: NOW,
    });
    const disc = mix.items.filter((i) => i.discovery);
    expect(disc.length).toBeGreaterThanOrEqual(1);
    expect(disc.length).toBeLessThanOrEqual(2);
    expect(mix.items[0].discovery).toBeFalsy(); // opens with something familiar
    expect(disc[0].why).toContain("recommended by Seed Channel");
  });

  it("keeps discovery within about 20% of the budget", () => {
    const mix = buildMix({
      candidates: [...pool(10), ...Array.from({ length: 6 }, () => featured({ durationSec: 600 }))],
      settings: settings({ budgetMin: 120 }),
      history: [],
      now: NOW,
    });
    const discSec = mix.items.filter((i) => i.discovery).reduce((a, i) => a + i.video.durationSec, 0);
    expect(discSec).toBeLessThanOrEqual(0.2 * 120 * 60);
  });

  it("has no discovery when it's turned off", () => {
    const mix = buildMix({
      candidates: [...pool(10), ...Array.from({ length: 6 }, () => featured())],
      settings: settings({ discovery: false }),
      history: [],
      now: NOW,
    });
    expect(mix.items.some((i) => i.discovery)).toBe(false);
  });

  it("treats search results from followed channels as familiar", () => {
    const v = video({ channelId: "mine", source: { kind: "search", intentionId: "a" } });
    const mix = buildMix({
      candidates: [v],
      settings: settings({ channels: [{ id: "mine", title: "Mine", thumbnail: "", category: "edu" }] }),
      history: [],
      now: NOW,
    });
    expect(mix.items[0].discovery).toBeFalsy();
  });

  it("never shows muted channels", () => {
    const v = featured({ channelId: "noisy" });
    const mix = buildMix({
      candidates: [v, ...pool(3)],
      settings: settings({ mutedChannels: [{ id: "noisy", title: "Noisy" }] }),
      history: [],
      now: NOW,
    });
    expect(mix.items.some((i) => i.video.channelId === "noisy")).toBe(false);
  });

  it("mutes a new channel after two 'Not worth it' answers", () => {
    const one = [watched({ channelId: "x1", worth: "no" })];
    const two = [...one, watched({ channelId: "x1", worth: "no" })];
    expect(shouldMute("x1", one, settings())).toBe(false);
    expect(shouldMute("x1", two, settings())).toBe(true);
    const followedSettings = settings({ channels: [{ id: "x1", title: "X", thumbnail: "", category: "int" }] });
    expect(shouldMute("x1", two, followedSettings)).toBe(false);
  });

  it("gives discovery more room when discoveries were worth it, less when not", () => {
    const rated = (worth: "yes" | "no") =>
      Array.from({ length: 4 }, () => watched({ discovery: true, worth, date: "2026-12-02" }));
    expect(discoveryShare([], NOW)).toBeCloseTo(0.2);
    expect(discoveryShare(rated("yes"), NOW)).toBeCloseTo(0.3);
    expect(discoveryShare(rated("no"), NOW)).toBeCloseTo(0.1);
    expect(discoveryItemCap(0.3)).toBe(3);
    expect(discoveryItemCap(0.1)).toBe(1);
  });

  it("calls a discovery you found worth it 'on trial'", () => {
    const v = featured({ channelId: "trial", channelTitle: "Trial Channel" });
    const mix = buildMix({
      candidates: [v],
      settings: settings(),
      history: [watched({ channelId: "trial", worth: "yes", discovery: true, date: "2026-11-30" })],
      now: NOW,
    });
    expect(mix.items[0].why).toContain("On trial");
  });

  it("seeds discovery from worth-it channels first and skips disliked ones", () => {
    const ch = (id: string) => ({ id, title: id.toUpperCase(), thumbnail: "", category: "int" as const });
    const s = settings({ channels: [ch("a"), ch("b"), ch("c")] });
    const history = [
      watched({ channelId: "b", worth: "yes" }),
      watched({ channelId: "c", worth: "no" }),
    ];
    const seeds = discoverySeeds(s, history, "2026-12-04");
    expect(seeds.map((x) => x.id)).toEqual(["b", "a"]);
  });
});

describe("todaysSearch", () => {
  const intentions = [
    { id: "a", text: "how the brain learns", category: "edu" as const },
    { id: "b", text: "analog synths", category: "int" as const },
  ];

  it("searches one intention a day, in rotation", () => {
    const d1 = todaysSearch(intentions, "2026-12-04")!;
    const d2 = todaysSearch(intentions, "2026-12-05")!;
    expect(d1.intention.id).not.toBe(d2.intention.id);
  });

  it("varies the wording over time", () => {
    const queries = new Set(
      ["2026-12-04", "2026-12-06", "2026-12-08", "2026-12-10"].map(
        (d) => todaysSearch(intentions, d)!.query,
      ),
    );
    expect(queries.size).toBe(4);
  });

  it("returns nothing without intentions", () => {
    expect(todaysSearch([], "2026-12-04")).toBeNull();
  });
});

describe("inLanguage", () => {
  it("uses YouTube's declared language when present", () => {
    expect(inLanguage({ title: "Hola", defaultAudioLanguage: "es" }, "en")).toBe(false);
    expect(inLanguage({ title: "Hello", defaultAudioLanguage: "en-GB" }, "en")).toBe(true);
  });

  it("falls back to the title's script", () => {
    expect(inLanguage({ title: "Чёрные дыры в вопросах и ответах" }, "en")).toBe(false);
    expect(inLanguage({ title: "The iPhone Battery Conspiracy" }, "en")).toBe(true);
  });
});
