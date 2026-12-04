"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { ApiError, asApiError, searchYouTube } from "@/lib/client";
import { isShort } from "@/lib/feed";
import { useSettings } from "@/lib/store";
import type { Video } from "@/lib/types";
import { KeyMissing } from "./Today";
import { targetFor } from "./ui";
import VideoRow from "./VideoRow";

type State = { q: string; videos?: Video[]; error?: ApiError };

export default function Results() {
  const q = useSearchParams().get("q")?.trim() ?? "";
  const settings = useSettings();
  const [state, setState] = useState<State>({ q: "" });

  useEffect(() => {
    if (!q) return;
    let live = true;
    searchYouTube(q)
      .then((videos) => live && setState({ q, videos }))
      .catch((e) => live && setState({ q, error: asApiError(e) }));
    return () => {
      live = false;
    };
  }, [q]);

  const ready = state.q === q;
  const muted = new Set(settings.mutedChannels.map((m) => m.id));
  const videos = (ready ? (state.videos ?? []) : []).filter(
    (v) => !isShort(v) && !muted.has(v.channelId),
  );
  const now = new Date();

  return (
    <main className="results">
      {!q && <p className="status">Search for something above.</p>}
      {q && !ready && <p className="status" role="status">Searching for &ldquo;{q}&rdquo;…</p>}
      {ready && state.error?.code === "missing_key" && <KeyMissing />}
      {ready && state.error && state.error.code !== "missing_key" && (
        <p className="error">{state.error.message}</p>
      )}
      {ready && state.videos && (
        <>
          <p className="small">
            {videos.length} results for &ldquo;{q}&rdquo;. Shorts are left out.
          </p>
          <div className="list">
            {videos.map((v) => (
              <VideoRow key={v.id} target={targetFor(v, settings)} now={now} />
            ))}
          </div>
        </>
      )}
    </main>
  );
}
