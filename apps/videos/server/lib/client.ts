"use client";

import { localDate } from "./dates";
import { intentionSearches } from "./discovery";
import { discoverySeeds } from "./mix";
import type { Channel, HistoryEntry, Settings, Video } from "./types";

export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

export const asApiError = (e: unknown) =>
  e instanceof ApiError ? e : new ApiError("network", "Couldn't reach mediaOS. Is the dev server running?");

async function json<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(
      body?.error ?? "network",
      body?.message ?? `Request failed (${res.status})`,
    );
  }
  return body as T;
}

const lang = () => (navigator.language || "en").split("-")[0].toLowerCase();

export async function fetchLibrary(
  settings: Settings,
  history: HistoryEntry[],
): Promise<Video[]> {
  const date = localDate();
  const res = await fetch("/api/library", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      channels: settings.channels.map((c) => ({ id: c.id, category: c.category })),
      searches: intentionSearches(settings.intentions, date).map((s) => ({
        intentionId: s.intention.id,
        query: s.query,
        category: s.intention.category,
      })),
      seeds: settings.discovery ? discoverySeeds(settings, history, date) : [],
      exclude: settings.mutedChannels.map((m) => m.id),
      lang: lang(),
    }),
  });
  return (await json<{ videos: Video[] }>(res)).videos;
}

export async function searchYouTube(q: string): Promise<Video[]> {
  const res = await fetch(`/api/search?q=${encodeURIComponent(q)}&lang=${lang()}`);
  return (await json<{ videos: Video[] }>(res)).videos;
}

export async function fetchVideo(id: string): Promise<Video> {
  const res = await fetch(`/api/video?id=${encodeURIComponent(id)}`);
  return (await json<{ video: Video }>(res)).video;
}

export interface ChannelPage {
  channel: { id: string; title: string; thumbnail: string; banner?: string; description?: string; handle?: string };
  videos: Video[];
}

export async function fetchChannelPage(id: string): Promise<ChannelPage> {
  const res = await fetch(`/api/uploads?id=${encodeURIComponent(id)}`);
  return json<ChannelPage>(res);
}

export async function lookupChannel(
  q: string,
): Promise<Omit<Channel, "category">> {
  const res = await fetch(`/api/channel?q=${encodeURIComponent(q)}`);
  return (await json<{ channel: Omit<Channel, "category"> }>(res)).channel;
}
