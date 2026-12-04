import "server-only";

/**
 * Getting videos ready before anyone opens them: a queue on the server that
 * writes each video's plain title and summary (captions → local LLM) and
 * keeps them on disk, so the feed arrives already described.
 *
 * Order: the video being watched, then videos on someone's screen, then the
 * rest of the library in the background.
 */
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { settled, type About } from "./about-shared";
import { describeVideo, LlmError, type AboutInput } from "./llm";

export const CACHE_DIR = path.join(process.cwd(), ".cache", "mediaos");
const FILE = path.join(CACHE_DIR, "about.json");
const MAX_KEPT = 20_000;
const LLM_PAUSE_MS = 2 * 60 * 1000;

export enum Priority {
  Watching = 0,
  OnScreen = 1,
  Background = 2,
}

interface Job {
  video: AboutInput;
  lang: string;
  priority: Priority;
}

interface State {
  about: Record<string, About>;
  queue: Map<string, Job>;
  running: boolean;
  saveTimer?: NodeJS.Timeout;
}

// One copy per server process, kept across dev reloads.
const g = globalThis as { __mediaosPrepare?: State };
const state: State = (g.__mediaosPrepare ??= {
  about: loadFromDisk(),
  queue: new Map(),
  running: false,
});

function loadFromDisk(): Record<string, About> {
  try {
    return JSON.parse(readFileSync(FILE, "utf8"));
  } catch {
    return {};
  }
}

function saveSoon() {
  if (state.saveTimer) return;
  state.saveTimer = setTimeout(() => {
    state.saveTimer = undefined;
    const ids = Object.keys(state.about);
    if (ids.length > MAX_KEPT) {
      for (const id of ids.slice(0, ids.length - MAX_KEPT)) delete state.about[id];
    }
    try {
      mkdirSync(CACHE_DIR, { recursive: true });
      writeFileSync(FILE + ".tmp", JSON.stringify(state.about));
      renameSync(FILE + ".tmp", FILE);
    } catch (e) {
      console.error("[mediaos] couldn't save summaries:", e);
    }
  }, 2000);
}

/** What's ready for these videos; anything not ready (or due a redo) is queued. */
export function lookup(
  videos: AboutInput[],
  lang: string,
  priority: Priority,
): Record<string, About> {
  const found: Record<string, About> = {};
  for (const video of videos) {
    const about = state.about[video.id];
    if (about) found[video.id] = about; // a stopgap still beats nothing meanwhile
    if (!settled(about)) enqueue(video, lang, priority);
  }
  return found;
}

/** Queue videos to describe, keeping each at its most urgent priority. */
export function prepare(videos: AboutInput[], lang: string, priority = Priority.Background) {
  for (const video of videos) {
    if (!settled(state.about[video.id])) enqueue(video, lang, priority);
  }
}

function enqueue(video: AboutInput, lang: string, priority: Priority) {
  const job = state.queue.get(video.id);
  if (job && job.priority <= priority) return;
  state.queue.set(video.id, { video, lang, priority });
  void work();
}

function next(): Job | undefined {
  let best: Job | undefined;
  for (const job of state.queue.values()) {
    if (!best || job.priority < best.priority) best = job;
    if (best.priority === Priority.Watching) break;
  }
  return best;
}

async function work() {
  if (state.running) return;
  state.running = true;
  try {
    for (let job = next(); job; job = next()) {
      state.queue.delete(job.video.id);
      if (settled(state.about[job.video.id])) continue;
      try {
        const about = await describeVideo(job.video, job.lang);
        if (about) {
          delete state.about[job.video.id]; // re-insert so it counts as recent
          state.about[job.video.id] = about;
          saveSoon();
        }
      } catch (e) {
        if (!(e instanceof LlmError)) throw e;
        // The model is off: keep the job and try again in a bit.
        state.queue.set(job.video.id, job);
        console.warn(`[mediaos] ${e.message} Retrying in 2 minutes.`);
        await new Promise((r) => setTimeout(r, LLM_PAUSE_MS));
      }
    }
  } catch (e) {
    console.error("[mediaos] summary queue stopped:", e);
  } finally {
    state.running = false;
  }
}

export function queueStatus() {
  const counts = [0, 0, 0];
  for (const job of state.queue.values()) counts[job.priority]++;
  return {
    ready: Object.keys(state.about).length,
    waiting: state.queue.size,
    watching: counts[0],
    onScreen: counts[1],
    background: counts[2],
  };
}
