"use client";

import Link from "next/link";
import type { Target } from "@/lib/actions";
import { timeAgo } from "@/lib/dates";
import { useAbout } from "@/lib/about";
import { Avatar, CardMenu, CategoryTag, Thumb } from "./ui";

/** A video in a grid, YouTube style. */
export default function VideoTile({
  target,
  now,
  dim,
}: {
  target: Target;
  now: Date;
  /** Already watched or skipped (in the mix shelf). */
  dim?: boolean;
}) {
  const { video, category, discovery } = target;
  const { title, original, about } = useAbout(video);
  return (
    <article className="tile" data-dim={dim || undefined}>
      <Link href={`/watch/${video.id}`} className="tile-thumb" tabIndex={-1} aria-hidden="true">
        <Thumb video={video} sizes="(max-width: 700px) 100vw, 360px" />
      </Link>
      <div className="tile-meta">
        <Link href={`/channel/${video.channelId}`} className="tile-avatar" tabIndex={-1} aria-hidden="true">
          <Avatar src={video.channelThumb} name={video.channelTitle} />
        </Link>
        <div className="tile-text">
          <h3 className="tile-title">
            <Link href={`/watch/${video.id}`} title={title === original ? title : `Creator's title: ${original}`}>
              {title}
            </Link>
          </h3>
          {about?.summary && (
            <p className="summary" title={about.summary}>
              {about.summary}
            </p>
          )}
          <p className="tile-sub">
            <Link href={`/channel/${video.channelId}`}>{video.channelTitle}</Link>
          </p>
          <p className="tile-sub">
            <CategoryTag category={category} />
            <span aria-hidden="true"> · </span>
            {timeAgo(video.publishedAt, now)}
            {discovery && <span className="new-pill">New to you</span>}
          </p>
        </div>
        <CardMenu target={target} />
      </div>
    </article>
  );
}
