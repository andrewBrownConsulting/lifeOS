"use client";

/** The watch page's captions, loaded once per video and shared by Pace and the karaoke captions. */
import { useEffect, useState } from "react";
import { buildLines, type Cue, type Line } from "./transcript";

export type Captions =
  | { kind: "ready"; lines: Line[] }
  | { kind: "none" } // the video has no captions
  | { kind: "blocked" }; // YouTube is refusing them for now

const cache = new Map<string, Promise<Captions>>();

function load(videoId: string): Promise<Captions> {
  let p = cache.get(videoId);
  if (!p) {
    const lang = (navigator.language || "en").split("-")[0].toLowerCase();
    p = fetch(`/api/captions?id=${videoId}&lang=${lang}`)
      .then((r) => r.json())
      .then((b: { cues: Cue[] | null; reason?: string }): Captions => {
        const lines = b.cues ? buildLines(b.cues) : [];
        if (lines.length) return { kind: "ready", lines };
        return { kind: b.reason === "blocked" ? "blocked" : "none" };
      })
      .catch((): Captions => ({ kind: "blocked" }))
      .then((c) => {
        if (c.kind === "blocked") cache.delete(videoId); // worth asking again next time
        return c;
      });
    cache.set(videoId, p);
  }
  return p;
}

/** undefined while loading (or when not wanted). */
export function useCaptions(videoId: string, wanted: boolean): Captions | undefined {
  const [state, setState] = useState<{ id: string; captions: Captions } | null>(null);
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    load(videoId).then((captions) => live && setState({ id: videoId, captions }));
    return () => {
      live = false;
    };
  }, [videoId, wanted]);
  return wanted && state?.id === videoId ? state.captions : undefined;
}
