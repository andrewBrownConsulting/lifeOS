"use client";

/**
 * The feed in detail: each video with what it actually is (the plain title,
 * the creator's full title and a summary written from its captions), so
 * choosing what to watch is a decision, not a reflex. YouTube descriptions
 * are left out: they're mostly links and sponsor reads.
 */
import Link from "next/link";
import { useAbout } from "@/lib/about";
import { toggleSkip } from "@/lib/actions";
import { formatDuration, timeAgo } from "@/lib/dates";
import type { FeedItem } from "@/lib/feed";
import { toggleLater, useLater } from "@/lib/store";
import { Avatar, CategoryTag, Thumb } from "./ui";

export default function DetailCard({ item, now }: { item: FeedItem; now: Date }) {
  const { video, category, discovery } = item;
  const { title, original, about } = useAbout(video);
  const later = useLater();
  const saved = later.some((v) => v.id === video.id);

  return (
    <article className="focus-card" aria-labelledby={`t-${video.id}`}>
      <Link href={`/watch/${video.id}`} className="focus-thumb" tabIndex={-1} aria-hidden="true">
        <Thumb video={video} sizes="(max-width: 1100px) 100vw, 640px" />
      </Link>

      <div className="focus-info">
        <p className="tile-sub">
          <CategoryTag category={category} />
          <span aria-hidden="true"> · </span>
          {formatDuration(video.durationSec)}
          <span aria-hidden="true"> · </span>
          {timeAgo(video.publishedAt, now)}
          {discovery && <span className="new-pill">New to you</span>}
        </p>
        <h2 id={`t-${video.id}`} className="focus-title">
          {title}
        </h2>
        {title !== original && (
          <p className="focus-original">
            <span>Creator&apos;s title:</span> {original}
          </p>
        )}
        <Link href={`/channel/${video.channelId}`} className="row-channel">
          <Avatar src={video.channelThumb} name={video.channelTitle} size={28} />
          {video.channelTitle}
        </Link>

        <section className="in-short" aria-label="In short">
          <h3>In short</h3>
          {about?.summary ? (
            <>
              <p>{about.summary}</p>
              <p className="small">
                From the {about.source === "captions" ? "captions" : "description"}, by your local model.
              </p>
            </>
          ) : (
            <p className="small">Summary on its way…</p>
          )}
        </section>

        <div className="actions">
          <Link href={`/watch/${video.id}`} className="btn btn-primary">
            Watch
          </Link>
          <button type="button" className="btn" aria-pressed={saved} onClick={() => toggleLater(video)}>
            {saved ? "Saved for later" : "Watch later"}
          </button>
          <button type="button" className="btn" onClick={() => toggleSkip(item)}>
            Not interested
          </button>
        </div>
      </div>

    </article>
  );
}

