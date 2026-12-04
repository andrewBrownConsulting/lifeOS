import "server-only";

/**
 * Captions for any public video, via YouTube's own (unofficial) player API,
 * as the Android app asks for them. The official Data API only serves
 * captions to a video's owner. This can break whenever YouTube changes
 * things; callers fall back to the description when there are none.
 *
 * Captions are kept on disk with their timings: the summaries read the text,
 * and the watch page's pace control reads when each line is spoken.
 */
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

const PLAYER_URL = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false";
const CLIENT = { clientName: "ANDROID", clientVersion: "20.10.38", androidSdkVersion: 34 };
const DIR = path.join(process.cwd(), ".cache", "mediaos", "captions");

interface Track {
  baseUrl: string;
  languageCode: string;
  kind?: string; // "asr" = auto-generated
}

import type { Cue } from "./transcript";

export type { Cue };

/** The captions, or that there are none, or that YouTube is refusing us for now. */
export type Transcript = { cues: Cue[]; auto: boolean } | { none: true } | { blocked: true };

export const transcriptText = (cues: Cue[]) =>
  cues.map((c) => c.text).join(" ").replace(/\s+/g, " ").trim();

// YouTube rate-limits caption downloads (429 after a handful a minute), so
// space them out and back off when it says no.
const GAP_MS = 20_000;
const FIRST_BLOCK_MS = 10 * 60 * 1000;
const MAX_BLOCK_MS = 2 * 60 * 60 * 1000;
let nextSlot = 0;
let blockedUntil = 0;
let blockMs = FIRST_BLOCK_MS;

/** Wait for our turn. Someone watching right now goes without waiting. */
async function slot(urgent: boolean) {
  const at = urgent ? Date.now() : Math.max(Date.now(), nextSlot);
  nextSlot = Math.max(nextSlot, at) + GAP_MS;
  if (at > Date.now()) await new Promise((r) => setTimeout(r, at - Date.now()));
}

function blocked(): Transcript {
  blockedUntil = Date.now() + blockMs;
  blockMs = Math.min(blockMs * 2, MAX_BLOCK_MS);
  return { blocked: true };
}

function decode(s: string): string {
  return s
    .replace(/<[^>]+>/g, "")
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(Number(n)))
    .replace(/&#x([\da-f]+);/gi, (_, n) => String.fromCodePoint(parseInt(n, 16)))
    .replace(/&quot;/g, '"')
    .replace(/&apos;|&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

/** Hand-written captions in your language first, then auto ones, then English, then anything. */
function pickTrack(tracks: Track[], lang: string): Track | undefined {
  const base = (t: Track) => t.languageCode.split("-")[0].toLowerCase();
  const order = [
    (t: Track) => base(t) === lang && t.kind !== "asr",
    (t: Track) => base(t) === lang,
    (t: Track) => base(t) === "en" && t.kind !== "asr",
    (t: Track) => base(t) === "en",
    (t: Track) => t.kind === "asr", // the spoken language
    () => true,
  ];
  for (const test of order) {
    const hit = tracks.find(test);
    if (hit) return hit;
  }
}

/**
 * Caption document (format 3) → cues: <p t="ms" d="ms">text</p>, where auto
 * captions split the text into <s t="offset ms">word</s> pieces.
 */
export function parseCues(xml: string): Cue[] {
  const cues: Cue[] = [];
  for (const m of xml.matchAll(/<p\b([^>]*)>([\s\S]*?)<\/p>/g)) {
    const t = Number(/\bt="(\d+)"/.exec(m[1])?.[1]);
    const d = Number(/\bd="(\d+)"/.exec(m[1])?.[1] ?? 0);
    if (!Number.isFinite(t)) continue;
    const pieces = [...m[2].matchAll(/<s\b([^>]*)>([\s\S]*?)<\/s>/g)]
      .map((p) => ({
        o: Number(/\bt="(\d+)"/.exec(p[1])?.[1] ?? 0) / 1000,
        text: decode(p[2]).replace(/\s+/g, " ").trim(),
      }))
      .filter((p) => p.text);
    const text = (pieces.length ? pieces.map((p) => p.text).join(" ") : decode(m[2]))
      .replace(/\s+/g, " ")
      .trim();
    if (!text) continue;
    cues.push(pieces.length > 1 ? { t: t / 1000, d: d / 1000, text, w: pieces } : { t: t / 1000, d: d / 1000, text });
  }
  return cues;
}

async function download(videoId: string, lang: string, urgent: boolean): Promise<Transcript> {
  await slot(urgent);
  const res = await fetch(PLAYER_URL, {
    method: "POST",
    headers: { "content-type": "application/json" },
    signal: AbortSignal.timeout(15_000),
    body: JSON.stringify({ videoId, context: { client: { ...CLIENT, hl: lang } } }),
  });
  if (res.status === 429) return blocked();
  if (!res.ok) return { none: true };
  const player = (await res.json()) as {
    captions?: { playerCaptionsTracklistRenderer?: { captionTracks?: Track[] } };
  };
  const track = pickTrack(player.captions?.playerCaptionsTracklistRenderer?.captionTracks ?? [], lang);
  if (!track) return { none: true };

  const cap = await fetch(track.baseUrl, { signal: AbortSignal.timeout(15_000) });
  if (cap.status === 429) return blocked();
  const xml = await cap.text();
  // Anything but a caption document (a "Sorry…" page, say) is a refusal, not captions.
  if (!cap.ok || !xml.includes("<timedtext")) return blocked();
  blockMs = FIRST_BLOCK_MS; // Working again.
  const cues = parseCues(xml);
  return cues.length ? { cues, auto: track.kind === "asr" } : { none: true };
}

const file = (id: string) => path.join(DIR, `${id}.json`);

function fromDisk(id: string): Transcript | null {
  try {
    return JSON.parse(readFileSync(file(id), "utf8"));
  } catch {
    return null;
  }
}

function toDisk(id: string, t: Transcript) {
  try {
    mkdirSync(DIR, { recursive: true });
    writeFileSync(file(id), JSON.stringify(t));
  } catch (e) {
    console.error("[mediaos] couldn't save captions:", e);
  }
}

/**
 * A video's captions, or why there aren't any. Downloaded at most once:
 * after that they come from disk. `urgent` is for the video being watched.
 */
export async function getTranscript(videoId: string, lang = "en", urgent = false): Promise<Transcript> {
  if (!/^[\w-]{11}$/.test(videoId)) return { none: true };
  const saved = fromDisk(videoId);
  if (saved) return saved;
  if (Date.now() < blockedUntil) return { blocked: true };
  let result: Transcript;
  try {
    result = await download(videoId, lang, urgent);
  } catch {
    return { blocked: true }; // Network trouble: try again another time.
  }
  if (!("blocked" in result)) toDisk(videoId, result);
  return result;
}

/**
 * Fit a transcript into the model's budget. Long ones are sampled evenly from
 * start to finish, so the summary covers the whole video, not just the intro.
 */
export function excerpt(text: string, max = 12_000, pieces = 6): string {
  if (text.length <= max) return text;
  const size = Math.floor(max / pieces);
  const step = (text.length - size) / (pieces - 1);
  return Array.from({ length: pieces }, (_, i) => {
    const start = Math.round(i * step);
    return text.slice(start, start + size);
  }).join(" … ");
}
