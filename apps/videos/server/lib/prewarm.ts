import "server-only";

/**
 * Each morning, before anyone's up, fetch the day's new uploads from the
 * channels last asked for and queue them for summaries, so the feed is ready
 * when it's opened. Intention searches are left to the real visit: their
 * wording changes daily and each costs 100 quota units.
 */
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { localDate } from "./dates";
import { CACHE_DIR } from "./prepare";

const FILE = path.join(CACHE_DIR, "prewarm.json");
const FROM_HOUR = 5;
const CHECK_EVERY_MS = 20 * 60 * 1000;

interface Saved {
  channels: { id: string; category: string }[];
  seeds: { id: string; title: string }[];
  lang: string;
  lastRun?: string;
}

function read(): Saved | null {
  try {
    return JSON.parse(readFileSync(FILE, "utf8"));
  } catch {
    return null;
  }
}

function write(saved: Saved) {
  try {
    mkdirSync(CACHE_DIR, { recursive: true });
    writeFileSync(FILE, JSON.stringify(saved));
  } catch (e) {
    console.error("[mediaos] couldn't save prewarm settings:", e);
  }
}

/** Remember what the library was last built from. */
export function rememberForPrewarm(input: Omit<Saved, "lastRun">) {
  if (!input.channels.length) return;
  write({ ...input, lastRun: read()?.lastRun ?? localDate() });
}

async function check() {
  const saved = read();
  const today = localDate();
  if (!saved || saved.lastRun === today || new Date().getHours() < FROM_HOUR) return;
  write({ ...saved, lastRun: today });
  const port = process.env.PORT ?? "3000";
  try {
    const res = await fetch(`http://127.0.0.1:${port}/api/library`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ channels: saved.channels, seeds: saved.seeds, lang: saved.lang }),
    });
    console.log(`[mediaos] morning prewarm: library ${res.ok ? "fetched, summaries queued" : `failed (${res.status})`}`);
  } catch (e) {
    console.warn("[mediaos] morning prewarm couldn't reach the server:", e);
  }
}

export function startPrewarm() {
  const g = globalThis as { __mediaosPrewarm?: boolean };
  if (g.__mediaosPrewarm) return;
  g.__mediaosPrewarm = true;
  setTimeout(check, 60_000); // once the server is up
  setInterval(check, CHECK_EVERY_MS);
}
