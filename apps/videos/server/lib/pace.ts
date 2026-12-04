/**
 * Pace: play every video at the speaking pace you choose.
 *
 * The captions say when each line is spoken. From them we know how many
 * syllables the speaker says per second around any moment (the 30 seconds
 * either side), and set the playback speed so speech reaches you at your
 * target: slow talkers and pauses speed up, fast talkers stay near normal.
 * Never slower than 1×. Ported from the youtube-wps-speed extension.
 */
import type { Line } from "./transcript";

export interface PaceSettings {
  on: boolean;
  /** Syllables per second you want to hear. */
  targetSps: number;
  /** "dynamic" follows the speaker; "constant" uses the video's average. */
  mode: "dynamic" | "constant";
  maxRate: number;
}

export const DEFAULT_PACE: PaceSettings = { on: true, targetSps: 4.5, mode: "dynamic", maxRate: 2 };
export const PACE_PRESETS = [
  { label: "Relaxed", sps: 4 },
  { label: "Brisk", sps: 4.5 },
  { label: "Fast", sps: 5.5 },
  { label: "Skim", sps: 6.5 },
];
const WINDOW_BEHIND = 30;
const WINDOW_AHEAD = 30;

/** About 1.5 syllables per spoken English word. */
export const approxWpm = (sps: number) => Math.round((sps / 1.5) * 60);

/**
 * Approximate syllables in one word. CJK, kana and Hangul: one per character.
 * Latin script: vowel groups, minus a silent final "e", "-es" or "-ed".
 * Numbers: about one per digit.
 */
export function syllables(word: string): number {
  const cjk = word.match(/[぀-ヿ㐀-鿿가-힯豈-﫿]/g);
  if (cjk) return cjk.length;
  if (/^[\d.,:%$€£]+$/.test(word)) return Math.max(1, word.replace(/\D/g, "").length);
  const w = word
    .toLowerCase()
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z]/g, "");
  if (w.length <= 3) return 1;
  const trimmed = w.replace(/(?:[^laeiouy]es|[^td]ed|[^laeiouy]e)$/, "").replace(/^y/, "");
  const groups = trimmed.match(/[aeiouy]{1,2}/g);
  return Math.max(1, groups ? groups.length : 1);
}

/** One timestamp per syllable, sorted: each word's syllables share its time. */
export function syllableTimes(lines: Line[]): Float64Array {
  const times: number[] = [];
  for (const line of lines) {
    for (const word of line.words) for (let s = syllables(word.w); s > 0; s--) times.push(word.t);
  }
  return Float64Array.from(times).sort();
}

function lowerBound(arr: Float64Array, x: number): number {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] < x) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** The speaker's pace (syllables/s) in the minute around t, clipped to the video. */
export function paceAt(times: Float64Array, t: number, duration?: number): number {
  const a = Math.max(0, t - WINDOW_BEHIND);
  const b = duration && duration > 0 ? Math.min(duration, t + WINDOW_AHEAD) : t + WINDOW_AHEAD;
  return b > a ? (lowerBound(times, b) - lowerBound(times, a)) / (b - a) : 0;
}

/** The video's average pace, first syllable to last. */
export function averagePace(times: Float64Array): number {
  const span = times.length > 1 ? times[times.length - 1] - times[0] : 0;
  return span > 0 ? times.length / span : 0;
}

/** The speed that brings this pace to the target, between 1× and maxRate. Silence plays at maxRate. */
export function rateFor(pace: number, settings: PaceSettings): { rate: number; capped: boolean } {
  const max = Math.max(1, settings.maxRate);
  const raw = pace > 0 ? settings.targetSps / pace : max;
  const rate = Math.min(max, Math.max(1, raw));
  return { rate, capped: raw > max };
}

/**
 * Pick from the speeds the player offers. Only change when the new speed is
 * clearly different, so playback doesn't flutter between neighbours.
 */
export function chooseRate(desired: number, current: number, available: number[]): number {
  const options = available.length ? available : [1];
  const nearest = options.reduce((a, b) => (Math.abs(b - desired) < Math.abs(a - desired) ? b : a));
  const step = Math.min(...options.slice(1).map((r, i) => r - options[i]).filter((x) => x > 0), 0.25);
  return Math.abs(nearest - current) >= step * 0.99 && Math.abs(desired - current) > step * 0.6
    ? nearest
    : current;
}
