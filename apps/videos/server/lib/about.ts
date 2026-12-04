"use client";

/**
 * What each video actually is: a plain title and a short summary, written on
 * the server from the video's captions by the local LLM, usually well before
 * you scroll to it. The browser asks for everything on screen in one batch,
 * keeps answers in localStorage, and checks back for any still being written.
 * Until one arrives (or if the model is off) the creator's title shows.
 */
import { useEffect, useSyncExternalStore } from "react";
import { settled, type About } from "./about-shared";
import type { Video } from "./types";

export type { About };

const KEY = "mediaos.about.v2";
const MAX_KEPT = 3000;
const BATCH = 60;
const FLUSH_MS = 250;
const POLL_MS = 15_000;
const ERROR_PAUSE_MS = 60_000;

let all: Record<string, About> | null = null;
const listeners = new Set<() => void>();

function load(): Record<string, About> {
  if (all) return all;
  try {
    all = JSON.parse(localStorage.getItem(KEY) ?? "{}") ?? {};
    // Earlier versions.
    localStorage.removeItem("mediaos.titles.v1");
    localStorage.removeItem("mediaos.about.v1");
  } catch {
    all = {};
  }
  return all!;
}

function store(add: Record<string, About>) {
  const current = load();
  const fresh = Object.entries(add).filter(([id, a]) => current[id]?.at !== a.at);
  if (!fresh.length) return;
  let next = { ...current, ...Object.fromEntries(fresh) };
  const ids = Object.keys(next);
  // Keys keep insertion order, so the oldest go first.
  if (ids.length > MAX_KEPT) next = Object.fromEntries(ids.slice(-MAX_KEPT).map((k) => [k, next[k]]));
  all = next;
  try {
    localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    // Storage full: keep them for this session.
  }
  listeners.forEach((l) => l());
}

// Videos on screen still waiting for theirs, counted per mounted component.
const wanted = new Map<string, { video: Video; count: number; watching: number }>();
let timer: number | undefined;
let busy = false;

function want(video: Video, watching: boolean): () => void {
  const w = wanted.get(video.id) ?? { video, count: 0, watching: 0 };
  w.count++;
  if (watching) w.watching++;
  wanted.set(video.id, w);
  schedule(FLUSH_MS);
  return () => {
    w.count--;
    if (watching) w.watching--;
    if (w.count <= 0) wanted.delete(video.id);
  };
}

function schedule(ms: number) {
  if (timer !== undefined) return;
  timer = window.setTimeout(() => {
    timer = undefined;
    void flush();
  }, ms);
}

const lang = () => (navigator.language || "en").split("-")[0].toLowerCase();
const payload = (v: Video) => ({
  id: v.id,
  title: v.title,
  channel: v.channelTitle,
  description: v.description ?? "",
});

async function flush() {
  if (busy) return;
  const known = load();
  for (const [id] of wanted) if (settled(known[id])) wanted.delete(id);
  if (!wanted.size) return;
  busy = true;
  let pause = POLL_MS;
  try {
    const list = [...wanted.values()];
    const watching = list.filter((w) => w.watching > 0).map((w) => w.video);
    const rest = list.filter((w) => w.watching === 0).map((w) => w.video);
    const calls: Promise<void>[] = [];
    const ask = (videos: Video[], isWatching: boolean) =>
      calls.push(
        fetch("/api/about", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ videos: videos.map(payload), lang: lang(), watching: isWatching }),
        })
          .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
          .then((b: { about: Record<string, About> }) => store(b.about ?? {})),
      );
    if (watching.length) ask(watching, true);
    for (let i = 0; i < rest.length; i += BATCH) ask(rest.slice(i, i + BATCH), false);
    await Promise.all(calls);
    // The video being watched is checked more often.
    if (watching.length) pause = 5000;
  } catch {
    pause = ERROR_PAUSE_MS;
  } finally {
    busy = false;
  }
  const after = load();
  if ([...wanted.keys()].some((id) => !settled(after[id]))) schedule(pause);
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

/**
 * The title to show, the creator's original, and the summary once written.
 * `watching` puts it first in the server's queue.
 */
export function useAbout(
  video: Video,
  watching = false,
): { title: string; original: string; about?: About } {
  const about = useSyncExternalStore(
    subscribe,
    () => load()[video.id],
    () => undefined,
  );
  const done = settled(about);
  useEffect(() => {
    if (done || !video.title) return;
    return want(video, watching);
    // The video object changes identity often; its id and title are what matter.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [video.id, video.title, done, watching]);
  return { title: about?.title || video.title, original: video.title, about };
}
