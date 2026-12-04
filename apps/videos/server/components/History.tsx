"use client";

import { localDate } from "@/lib/dates";
import { forget, useHistory, useHydrated, useLibraryData } from "@/lib/store";
import type { HistoryEntry, Video } from "@/lib/types";
import { WORTH_OPTIONS } from "./VideoCard";
import VideoRow from "./VideoRow";

function dayLabel(date: string, now: Date) {
  const today = localDate(now);
  const y = new Date(now);
  y.setDate(y.getDate() - 1);
  if (date === today) return "Today";
  if (date === localDate(y)) return "Yesterday";
  return new Date(`${date}T12:00:00`).toLocaleDateString(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
}

/** A history entry as a video, filling gaps from the library. */
function asVideo(h: HistoryEntry, known?: Video): Video {
  return (
    known ?? {
      id: h.videoId,
      title: h.title ?? "Untitled video",
      description: "",
      channelId: h.channelId,
      channelTitle: h.channelTitle ?? "",
      publishedAt: new Date(`${h.date}T12:00:00`).toISOString(),
      durationSec: h.durationSec ?? h.minutes * 60,
      thumbnail: "",
      ytCategoryId: "",
      source: { kind: "direct" },
      assignedCategory: h.category,
    }
  );
}

export default function History() {
  const hydrated = useHydrated();
  const history = useHistory();
  const library = useLibraryData();
  if (!hydrated) return <main className="narrow" />;
  const now = new Date();
  const known = new Map(library?.videos.map((v) => [v.id, v]));
  const watched = history
    .filter((h) => h.status === "watched")
    .sort((a, b) => b.date.localeCompare(a.date) || (b.updatedAt ?? 0) - (a.updatedAt ?? 0));
  const days = [...new Set(watched.map((h) => h.date))];

  return (
    <main className="narrow">
      <h1 className="page-title">History</h1>
      <p className="body">
        Kept only in this browser. Minutes count toward your balance; your &ldquo;Worth it?&rdquo;
        answers shape what you see.
      </p>
      {!watched.length && <p className="status">Nothing watched yet.</p>}
      {days.map((date) => (
        <section key={date} className="list" aria-label={dayLabel(date, now)}>
          <h2 className="side-h">{dayLabel(date, now)}</h2>
          {watched
            .filter((h) => h.date === date)
            .map((h) => {
              const video = asVideo(h, known.get(h.videoId));
              const worth = WORTH_OPTIONS.find((o) => o.value === h.worth)?.label;
              return (
                <VideoRow
                  key={h.videoId}
                  target={{ video, category: h.category, discovery: h.discovery }}
                  now={now}
                  note={
                    <p className="small">
                      {h.minutes} min watched{worth ? ` · ${worth}` : " · Not rated yet"}
                    </p>
                  }
                  actions={
                    <button type="button" className="link-btn" onClick={() => forget(h.videoId)}>
                      Remove from history
                    </button>
                  }
                />
              );
            })}
        </section>
      ))}
    </main>
  );
}
