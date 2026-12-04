import { describe, expect, it } from "vitest";
import { averagePace, chooseRate, DEFAULT_PACE, paceAt, rateFor, syllables, syllableTimes } from "./pace";
import { buildLines, lineIndexAt } from "./transcript";

describe("syllables", () => {
  it("counts common English words", () => {
    expect(syllables("the")).toBe(1);
    expect(syllables("water")).toBe(2);
    expect(syllables("computer")).toBe(3);
    expect(syllables("make")).toBe(1);
    expect(syllables("1984")).toBe(4);
  });
});

describe("buildLines", () => {
  it("drops annotations and follows speakers", () => {
    const lines = buildLines([
      { t: 0, d: 2, text: "[Music] Hello (laughs) world ♪" },
      { t: 2, d: 2, text: ">> Hi there" },
      { t: 4, d: 2, text: "BOB: Morning" },
    ]);
    expect(lines.map((l) => l.words.map((w) => w.w))).toEqual([["Hello", "world"], ["Hi", "there"], ["Morning"]]);
    expect(lines.map((l) => l.words[0].s)).toEqual([0, 1, 2]);
    expect(lines[0].words[1].t).toBeCloseTo(1); // spread across the line
  });

  it("uses per-word timing when the captions have it", () => {
    const [line] = buildLines([{ t: 10, d: 3, text: "", w: [{ o: 0, text: "one" }, { o: 0.4, text: "two" }] }]);
    expect(line.words.map((w) => w.t)).toEqual([10, 10.4]);
  });

  it("finds the line at a time", () => {
    const lines = buildLines([{ t: 0, d: 1, text: "a" }, { t: 5, d: 1, text: "b" }]);
    expect(lineIndexAt(lines, -1)).toBe(-1);
    expect(lineIndexAt(lines, 3)).toBe(0);
    expect(lineIndexAt(lines, 5)).toBe(1);
  });
});

describe("pace", () => {
  // 60 seconds of one 1-syllable word every 0.25 s = 4 syllables/s.
  const cues = Array.from({ length: 60 }, (_, i) => ({ t: i, d: 1, text: "go go go go" }));
  const times = syllableTimes(buildLines(cues));

  it("measures syllables per second", () => {
    expect(times.length).toBe(240);
    expect(paceAt(times, 30, 60)).toBeCloseTo(4, 1);
    expect(averagePace(times)).toBeCloseTo(4, 0);
  });

  it("speeds slow speakers up to the target, never below 1×", () => {
    expect(rateFor(3, DEFAULT_PACE).rate).toBeCloseTo(1.5);
    expect(rateFor(6, DEFAULT_PACE).rate).toBe(1);
    expect(rateFor(0, DEFAULT_PACE).rate).toBe(2); // silence plays at the max
    expect(rateFor(1, DEFAULT_PACE)).toEqual({ rate: 2, capped: true });
  });

  it("snaps to available speeds without fluttering", () => {
    const rates = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
    expect(chooseRate(1.47, 1, rates)).toBe(1.5);
    expect(chooseRate(1.1, 1, rates)).toBe(1); // not clearly different
    expect(chooseRate(1.9, 1.5, rates)).toBe(2);
  });
});
