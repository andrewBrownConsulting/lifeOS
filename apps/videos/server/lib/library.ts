"use client";

/**
 * Today's library: every video the feed and the mix can draw from. Fetched
 * once a day (and refreshed every few hours for new uploads), kept in
 * localStorage, refetched when your channels or intentions change.
 */
import { useEffect, useMemo, useSyncExternalStore } from "react";
import { ApiError, asApiError, fetchLibrary } from "./client";
import { localDate } from "./dates";
import { rankFeed, type FeedItem } from "./feed";
import { buildMix } from "./mix";
import {
  getHistory,
  getLibraryData,
  getSettings,
  saveLibrary,
  saveMix,
  useHistory,
  useHydrated,
  useLibraryData,
  useMix,
  useSettings,
} from "./store";
import type { MixItem, Settings, Video } from "./types";

const STALE_MS = 3 * 60 * 60 * 1000;

export function libraryKey(s: Settings, date: string): string {
  return JSON.stringify([
    date,
    s.channels.map((c) => `${c.id}:${c.category}`).sort(),
    s.intentions.map((i) => `${i.id}:${i.text}:${i.category}`),
    s.mutedChannels.map((m) => m.id).sort(),
    s.discovery,
  ]);
}

export const hasSources = (s: Settings) => s.channels.length > 0 || s.intentions.length > 0;

type Status = { loading: boolean; error: ApiError | null };
let status: Status = { loading: false, error: null };
const listeners = new Set<() => void>();
const setStatus = (next: Status) => {
  status = next;
  listeners.forEach((l) => l());
};
const IDLE: Status = { loading: false, error: null };
function useStatus(): Status {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => status,
    () => IDLE,
  );
}

let inflight: string | null = null;

/** Fetch the library if it's missing, out of date, or a few hours old. */
async function ensureLibrary(force = false) {
  const settings = getSettings();
  if (!hasSources(settings)) return;
  const key = libraryKey(settings, localDate());
  const data = getLibraryData();
  const fresh = data?.key === key && Date.now() - data.fetchedAt < STALE_MS;
  if ((fresh && !force) || inflight === key) return;
  if (status.error && !force) return; // wait for "Try again"
  inflight = key;
  setStatus({ loading: true, error: null });
  try {
    const videos = await fetchLibrary(settings, getHistory());
    saveLibrary({ key, fetchedAt: Date.now(), videos });
    setStatus(IDLE);
  } catch (e) {
    setStatus({ loading: false, error: asApiError(e) });
  } finally {
    if (inflight === key) inflight = null;
  }
}

export function useLibrary(): {
  videos: Video[];
  /** The library matches today's settings. */
  current: boolean;
  loading: boolean;
  error: ApiError | null;
  retry: () => void;
} {
  const hydrated = useHydrated();
  const settings = useSettings();
  const data = useLibraryData();
  const { loading, error } = useStatus();
  const key = hydrated ? libraryKey(settings, localDate()) : "";

  useEffect(() => {
    if (key) ensureLibrary();
  }, [key]);

  return {
    // Yesterday's or pre-change videos stay visible while the new ones load.
    videos: data?.videos ?? [],
    current: !!key && data?.key === key,
    loading,
    error,
    retry: () => {
      setStatus(IDLE);
      ensureLibrary(true);
    },
  };
}

/** The whole ranked feed. */
export function useFeed() {
  const library = useLibrary();
  const settings = useSettings();
  const history = useHistory();
  const hydrated = useHydrated();
  const items = useMemo<FeedItem[]>(
    () => (hydrated ? rankFeed({ videos: library.videos, settings, history }) : []),
    [hydrated, library.videos, settings, history],
  );
  return { ...library, items };
}

/** Today's mix, built from the library the first time it's needed each day. */
export function useTodaysMix(): {
  items: MixItem[];
  loading: boolean;
  error: ApiError | null;
  retry: () => void;
} {
  const library = useLibrary();
  const mix = useMix();
  const settings = useSettings();
  const hydrated = useHydrated();
  const date = hydrated ? localDate() : "";
  const stale = hydrated && hasSources(settings) && (!mix || mix.date !== date);

  const ready = library.current;
  useEffect(() => {
    if (!stale || !ready) return;
    const lib = getLibraryData();
    if (!lib) return;
    saveMix(buildMix({ candidates: lib.videos, settings: getSettings(), history: getHistory() }));
  }, [stale, ready]);

  return {
    items: mix && mix.date === date ? mix.items : [],
    loading: stale && !library.error,
    error: library.error,
    retry: library.retry,
  };
}
