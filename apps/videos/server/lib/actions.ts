"use client";

import { localDate } from "./dates";
import { shouldMute } from "./mix";
import {
  forget,
  getHistory,
  getSettings,
  muteChannel,
  record,
  setWorth,
} from "./store";
import type { Category, Video, Worth } from "./types";

/** A video as you met it: in the mix, the feed, or on its own. */
export interface Target {
  video: Video;
  category: Category;
  discovery?: boolean;
}

function base({ video, category, discovery }: Target) {
  return {
    videoId: video.id,
    channelId: video.channelId,
    channelTitle: video.channelTitle,
    title: video.title,
    durationSec: video.durationSec,
    category,
    date: localDate(),
    ...(discovery ? { discovery: true } : {}),
  };
}

/**
 * Answer "Worth it?". A new channel that collects enough "Not worth it"
 * answers is muted automatically.
 */
export function rate(target: Target, worth: Worth, watchedMin?: number) {
  const { video } = target;
  const existing = getHistory().find((h) => h.videoId === video.id);
  if (existing?.status === "watched") {
    setWorth(video.id, worth);
  } else {
    const full = Math.round(video.durationSec / 60);
    record({
      ...base(target),
      minutes: Math.max(1, Math.min(full, watchedMin ?? full)),
      status: "watched",
      worth,
    });
  }
  if (target.discovery && worth === "no" && shouldMute(video.channelId, getHistory(), getSettings())) {
    muteChannel(video.channelId, video.channelTitle);
  }
}

/** "Not today" / "Not interested": hide it; toggles back. */
export function toggleSkip(target: Target) {
  const existing = getHistory().find((h) => h.videoId === target.video.id);
  if (existing?.status === "skipped") {
    forget(target.video.id);
    return;
  }
  record({ ...base(target), minutes: 0, status: "skipped" });
}
