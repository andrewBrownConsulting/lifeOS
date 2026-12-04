"use client";

/**
 * Local-first storage: everything lives in this browser's localStorage
 * until mediaOS has accounts. Components read it with `useStored`.
 */
import { useSyncExternalStore } from "react";
import { localDate } from "./dates";
import type { Category, Channel, HistoryEntry, Library, Mix, Settings, Video, Worth } from "./types";

const KEYS = {
  settings: "mediaos.settings.v1",
  history: "mediaos.history.v1",
  mix: "mediaos.mix.v1",
  later: "mediaos.later.v1",
  library: "mediaos.library.v1",
} as const;

export const DEFAULT_SETTINGS: Settings = {
  budgetMin: 120,
  intentions: [],
  channels: [],
  discovery: true,
  mutedChannels: [],
};
const EMPTY_HISTORY: HistoryEntry[] = [];
const EMPTY_LATER: Video[] = [];

const cache = new Map<string, unknown>();
const listeners = new Set<() => void>();

function read<T>(key: string, fallback: T): T {
  if (cache.has(key)) return cache.get(key) as T;
  let value = fallback;
  try {
    const raw = localStorage.getItem(key);
    if (raw) {
      const parsed = JSON.parse(raw) as T;
      // Objects merge over defaults, so settings saved before a field existed still work.
      value =
        fallback && typeof fallback === "object" && !Array.isArray(fallback)
          ? ({ ...fallback, ...parsed } as T)
          : parsed;
    }
  } catch {
    // Corrupt or unavailable storage: fall back to defaults.
  }
  cache.set(key, value);
  return value;
}

function write<T>(key: string, value: T) {
  cache.set(key, value);
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage full or blocked: keep the in-memory value for this session.
  }
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  const onStorage = (e: StorageEvent) => {
    if (e.key) cache.delete(e.key);
    listener();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

function useStored<T>(key: string, fallback: T): T {
  return useSyncExternalStore(
    subscribe,
    () => read(key, fallback),
    () => fallback,
  );
}

const noopSubscribe = () => () => {};
/** False during server render and hydration, true once storage is readable. */
export function useHydrated(): boolean {
  return useSyncExternalStore(noopSubscribe, () => true, () => false);
}

export const useSettings = () => useStored(KEYS.settings, DEFAULT_SETTINGS);
export const useHistory = () => useStored(KEYS.history, EMPTY_HISTORY);
export const useMix = () => useStored<Mix | null>(KEYS.mix, null);
export const useLater = () => useStored(KEYS.later, EMPTY_LATER);
export const useLibraryData = () => useStored<Library | null>(KEYS.library, null);
export const getLibraryData = () => read<Library | null>(KEYS.library, null);

export const getSettings = () => read(KEYS.settings, DEFAULT_SETTINGS);
export const getHistory = () => read(KEYS.history, EMPTY_HISTORY);

export function saveSettings(settings: Settings) {
  write(KEYS.settings, settings);
}

export function followChannel(channel: Channel) {
  const s = getSettings();
  saveSettings({
    ...s,
    channels: [...s.channels.filter((c) => c.id !== channel.id), channel],
    mutedChannels: s.mutedChannels.filter((m) => m.id !== channel.id),
  });
}

export function unfollowChannel(id: string) {
  const s = getSettings();
  saveSettings({ ...s, channels: s.channels.filter((c) => c.id !== id) });
}

export function setChannelCategory(id: string, category: Category) {
  const s = getSettings();
  saveSettings({
    ...s,
    channels: s.channels.map((c) => (c.id === id ? { ...c, category } : c)),
  });
}

export function muteChannel(id: string, title: string) {
  const s = getSettings();
  if (s.mutedChannels.some((m) => m.id === id)) return;
  saveSettings({
    ...s,
    channels: s.channels.filter((c) => c.id !== id),
    mutedChannels: [...s.mutedChannels, { id, title }],
  });
}

export function unmuteChannel(id: string) {
  const s = getSettings();
  saveSettings({ ...s, mutedChannels: s.mutedChannels.filter((m) => m.id !== id) });
}

export function saveMix(mix: Mix | null) {
  write(KEYS.mix, mix);
}

export function saveLibrary(library: Library | null) {
  write(KEYS.library, library);
}

export function toggleLater(video: Video) {
  const later = read(KEYS.later, EMPTY_LATER);
  write(
    KEYS.later,
    later.some((v) => v.id === video.id)
      ? later.filter((v) => v.id !== video.id)
      : [{ ...video, description: video.description.slice(0, 300) }, ...later],
  );
}

export function removeLater(videoId: string) {
  write(
    KEYS.later,
    read(KEYS.later, EMPTY_LATER).filter((v) => v.id !== videoId),
  );
}

/** Add or replace the entry for a video. */
export function record(entry: HistoryEntry) {
  const rest = getHistory().filter((h) => h.videoId !== entry.videoId);
  write(KEYS.history, [...rest, { ...entry, updatedAt: Date.now() }]);
}

/**
 * Note how far into a video you've got. Minutes count toward today's
 * balance; they never feed the recommendations.
 */
export function logWatch(
  video: Video,
  category: Category,
  discovery: boolean,
  watchedSec: number,
) {
  const existing = getHistory().find((h) => h.videoId === video.id);
  const furthest = Math.max(existing?.watchedSec ?? 0, Math.min(watchedSec, video.durationSec));
  if (existing && existing.watchedSec === furthest && existing.status === "watched") return;
  record({
    ...existing,
    videoId: video.id,
    channelId: video.channelId,
    channelTitle: video.channelTitle,
    title: video.title,
    durationSec: video.durationSec,
    category: existing?.category ?? category,
    date: existing?.date ?? localDate(),
    status: "watched",
    watchedSec: furthest,
    minutes: Math.max(existing?.minutes ?? 0, Math.round(furthest / 60)),
    ...(discovery ? { discovery: true } : {}),
  });
}

/** Minutes watched today. */
export function minutesToday(history: HistoryEntry[], date = localDate()): number {
  return history
    .filter((h) => h.date === date && h.status === "watched")
    .reduce((a, h) => a + h.minutes, 0);
}

export function forget(videoId: string) {
  write(
    KEYS.history,
    getHistory().filter((h) => h.videoId !== videoId),
  );
}

export function setWorth(videoId: string, worth: Worth) {
  write(
    KEYS.history,
    getHistory().map((h) => (h.videoId === videoId ? { ...h, worth } : h)),
  );
}

export const today = () => localDate();
