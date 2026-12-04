import type { PaceSettings } from "./pace";
export type Category = "ent" | "int" | "edu";

export const CATEGORIES: Category[] = ["ent", "int", "edu"];

export type VideoSource =
  /** New upload from a channel you follow. */
  | { kind: "channel" }
  /** Found by today's intention search. */
  | { kind: "search"; intentionId: string }
  /** From a channel featured by one you follow ("channels I recommend"). */
  | { kind: "featured"; viaChannelId: string; viaTitle: string }
  /** Found by a search you typed, or opened directly. */
  | { kind: "direct" };

/** A video the mix builder can choose from. */
export interface Video {
  id: string;
  title: string;
  description: string;
  channelId: string;
  channelTitle: string;
  publishedAt: string; // ISO
  durationSec: number;
  thumbnail: string;
  ytCategoryId: string;
  /** Where the candidate came from. */
  source: VideoSource;
  /** Category assigned by the channel tag or intention, if any (overrides YouTube's). */
  assignedCategory?: Category;
  /** The channel's avatar, when known. */
  channelThumb?: string;
}

export interface Intention {
  id: string;
  text: string;
  category: Category;
}

export interface Channel {
  id: string;
  title: string;
  thumbnail: string;
  category: Category;
}

export interface Settings {
  budgetMin: number;
  intentions: Intention[];
  channels: Channel[];
  /** Include a daily "Something new" slot. */
  discovery: boolean;
  /** Channels that never appear again. */
  mutedChannels: { id: string; title: string }[];
  /** Player fills the width of the window. */
  theatre?: boolean;
  /** Home shows one video at a time (default) or a grid. */
  homeView?: "one" | "grid";
  /** Speed set from the speaker's pace (see lib/pace.ts). */
  pace?: Partial<PaceSettings>;
  /** Karaoke captions over the video. */
  karaoke?: boolean;
}

export type Worth = "yes" | "meh" | "no";

export interface HistoryEntry {
  videoId: string;
  channelId: string;
  category: Category;
  minutes: number;
  date: string; // YYYY-MM-DD (local)
  status: "watched" | "skipped";
  worth?: Worth;
  channelTitle?: string;
  /** It came from the "Something new" slot. */
  discovery?: boolean;
  title?: string;
  durationSec?: number;
  /** Furthest point reached in the video. */
  watchedSec?: number;
  /** When this entry last changed (ms), for ordering history. */
  updatedAt?: number;
}

/** Everything the feed can show today, fetched from YouTube. */
export interface Library {
  key: string;
  fetchedAt: number;
  videos: Video[];
}

/** A video placed in today's mix, with the reason it was chosen. */
export interface MixItem {
  video: Video;
  category: Category;
  why: string;
  score: number;
  /** Part of the "Something new" slot: from a channel you don't follow. */
  discovery?: boolean;
}

export interface Mix {
  date: string; // YYYY-MM-DD (local)
  items: MixItem[];
}
