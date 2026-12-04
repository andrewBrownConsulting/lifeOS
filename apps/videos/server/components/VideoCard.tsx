"use client";

import Image from "next/image";
import Link from "next/link";
import { rate, toggleSkip } from "@/lib/actions";
import { CATEGORY_META } from "@/lib/categories";
import { formatDuration } from "@/lib/dates";
import { useAbout } from "@/lib/about";
import type { HistoryEntry, MixItem, Worth } from "@/lib/types";
import DiscoveryFollowUp from "./DiscoveryFollowUp";

export const WORTH_OPTIONS: { value: Worth; label: string }[] = [
  { value: "yes", label: "Worth it" },
  { value: "meh", label: "It was fine" },
  { value: "no", label: "Not worth it" },
];

export default function VideoCard({
  item,
  entry,
}: {
  item: MixItem;
  entry?: HistoryEntry;
}) {
  const { video, category, why } = item;
  const meta = CATEGORY_META[category];
  const { title, about } = useAbout(video);
  const watched = entry?.status === "watched";
  const skipped = entry?.status === "skipped";

  return (
    <article className="video-card" data-done={watched || skipped}>
      <Link href={`/watch/${video.id}`} className="thumb" style={{ background: meta.tint }}>
        {video.thumbnail && <Image src={video.thumbnail} alt="" fill sizes="208px" />}
        <span className="duration">{formatDuration(video.durationSec)}</span>
        <span className="sr-only">Watch {title}</span>
      </Link>
      <div className="video-body">
        <div className="video-text">
          <div className="card-tags">
            <span className="cat-label" style={{ color: meta.color }}>
              <span className="dot" style={{ background: meta.color }} aria-hidden="true" />
              {meta.label}
            </span>
            {item.discovery && <span className="new-badge">Something new</span>}
          </div>
          <h2 className="video-title">
            <Link href={`/watch/${video.id}`}>{title}</Link>
          </h2>
          {about?.summary && <p className="summary">{about.summary}</p>}
          <p className="channel">{video.channelTitle}</p>
          <p className="why">
            <strong>Why this: </strong>
            {why}
          </p>
        </div>

        {watched ? (
          <>
            <div className="actions" role="group" aria-label="Was it worth it?">
              <span className="status">Watched. Was it worth it?</span>
              {WORTH_OPTIONS.map((o) => (
                <button
                  key={o.value}
                  type="button"
                  className="btn"
                  aria-pressed={entry?.worth === o.value}
                  onClick={() => rate(item, o.value)}
                >
                  {o.label}
                </button>
              ))}
            </div>
            <DiscoveryFollowUp item={item} entry={entry} />
          </>
        ) : (
          <div className="actions">
            {!skipped && (
              <Link href={`/watch/${video.id}`} className="btn btn-primary">
                Watch
              </Link>
            )}
            <button
              type="button"
              className="btn"
              aria-pressed={skipped}
              onClick={() => toggleSkip(item)}
            >
              {skipped ? "Skipped. Undo" : "Not today"}
            </button>
          </div>
        )}
      </div>
    </article>
  );
}
