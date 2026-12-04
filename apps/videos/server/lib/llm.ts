import "server-only";

/**
 * What a video actually is, by the local LLM (Ollama): a plain title and a
 * short summary, written from the captions when YouTube has them and from
 * the description when it doesn't.
 */
import type { About } from "./about-shared";
import { excerpt, getTranscript, transcriptText } from "./captions";

export type { About };

const OLLAMA_URL = process.env.OLLAMA_URL ?? "http://localhost:11434";
const MODEL = process.env.TITLE_MODEL ?? "gemma3n:e4b";
export const MAX_TITLE_LEN = 90;
export const MAX_SUMMARY_LEN = 400;

export class LlmError extends Error {}

export interface AboutInput {
  id: string;
  title: string;
  channel: string;
  description: string;
}

const SYSTEM = `You tell people plainly what a YouTube video contains, so they can decide whether to watch it.
Write two things:
1. title: what the video actually is. No clickbait: no teasers, mystery, hype, exaggeration, ALL CAPS, emoji or excess punctuation. Sentence case. Keep names, places, numbers and key facts. Under 70 characters. If the original title is already plain and accurate, keep it.
2. summary: two or three sentences, under 60 words, on what the video covers and what you come away with. Concrete and neutral. Don't start with "This video" or "In this video". Don't sell it.
Example summary: "How layers of simple neurons, weights and biases combine to recognise handwritten digits. Builds the structure step by step with visuals, ending with the matrix notation used in practice."
Base both on the transcript when there is one; it is what is actually said.
With no transcript, you only know the title and description: then keep the title's meaning and only strip the bait (caps, emoji, hype, teasers), never invent what the video is about, and keep the summary to what the description actually says.
The title must never be just the channel's name. Write in the language of the original title.
Reply as JSON.`;

const FORMAT = {
  type: "object",
  properties: { title: { type: "string" }, summary: { type: "string" } },
  required: ["title", "summary"],
};

function clean(raw: unknown, max: number): string {
  if (typeof raw !== "string") return "";
  const t = raw.replace(/\s+/g, " ").replace(/^["'“”]+|["'“”]+$/g, "").trim();
  return t.length > max ? t.slice(0, max - 1).trimEnd() + "…" : t;
}

export async function describeVideo(video: AboutInput, lang: string): Promise<About | null> {
  const result = await getTranscript(video.id, lang);
  const transcript = "cues" in result ? transcriptText(result.cues) : null;
  const source: About["source"] = transcript ? "captions" : "description";
  const prompt = [
    `Original title: ${video.title}`,
    `Channel: ${video.channel}`,
    `Description: ${video.description.slice(0, 1000) || "(none)"}`,
    transcript ? `Transcript: ${excerpt(transcript)}` : "Transcript: (none available)",
  ].join("\n\n");

  let res: Response;
  try {
    res = await fetch(`${OLLAMA_URL}/api/chat`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      signal: AbortSignal.timeout(180_000),
      body: JSON.stringify({
        model: MODEL,
        stream: false,
        keep_alive: "15m",
        format: FORMAT,
        options: { temperature: 0.2, num_ctx: 8192 },
        messages: [
          { role: "system", content: SYSTEM },
          { role: "user", content: prompt },
        ],
      }),
    });
  } catch {
    throw new LlmError(`Couldn't reach the model at ${OLLAMA_URL}.`);
  }
  if (!res.ok) throw new LlmError(`The model failed (${res.status}).`);

  const body = (await res.json().catch(() => null)) as { message?: { content?: string } } | null;
  let parsed: { title?: unknown; summary?: unknown } = {};
  try {
    parsed = JSON.parse(body?.message?.content ?? "{}");
  } catch {
    return null; // Unparseable: keep the original title this time.
  }
  const title = clean(parsed.title, MAX_TITLE_LEN);
  const summary = clean(parsed.summary, MAX_SUMMARY_LEN).replace(
    /^(?:in )?(?:the|this) video,?\s+(\w)/i,
    (_, c: string) => c.toUpperCase(),
  );
  // A title that's only the channel's name (or empty) says nothing: keep the creator's.
  if (!title || title.toLowerCase() === video.channel.toLowerCase()) return null;
  const about: About = { title, summary, source, at: Date.now() };
  if ("blocked" in result) about.retry = true;
  return about;
}
