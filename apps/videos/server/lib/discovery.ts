import type { Category, Intention } from "./types";

/**
 * Search wording rotates so the same intention turns up different videos
 * over time. One intention is searched per day (100 quota units).
 */
const PHRASINGS: Record<Category, string[]> = {
  edu: ["", "explained", "documentary", "lecture"],
  int: ["", "deep dive", "story", "guide"],
  ent: ["", "short film", "comedy", "video essay"],
};

/** Whole days since 1970-01-01 for a local YYYY-MM-DD date. */
export function dayNumber(date: string): number {
  return Math.floor(Date.parse(`${date}T00:00:00Z`) / 86_400_000);
}

/** Today's single intention search: which intention, and how it's worded. */
export function todaysSearch(
  intentions: Intention[],
  date: string,
): { intention: Intention; query: string } | null {
  if (!intentions.length) return null;
  const day = dayNumber(date);
  const intention = intentions[day % intentions.length];
  const phrasings = PHRASINGS[intention.category];
  const round = Math.floor(day / intentions.length);
  const suffix = phrasings[round % phrasings.length];
  return { intention, query: suffix ? `${intention.text} ${suffix}` : intention.text };
}

/**
 * The library searches every intention twice a day (100 units each), in
 * two wordings that rotate from day to day.
 */
export function intentionSearches(
  intentions: Intention[],
  date: string,
): { intention: Intention; query: string }[] {
  const day = dayNumber(date);
  return intentions.flatMap((intention, i) => {
    const phrasings = PHRASINGS[intention.category];
    return [0, 1].map((k) => {
      const suffix = phrasings[(day + i + k) % phrasings.length];
      return { intention, query: suffix ? `${intention.text} ${suffix}` : intention.text };
    });
  });
}
