"use client";

import Link from "next/link";
import type { Target } from "@/lib/actions";
import { timeAgo } from "@/lib/dates";
import { useAbout } from "@/lib/about";
import { Avatar, CardMenu, CategoryTag, Thumb } from "./ui";

/**
 * A video in a list: search results, history, watch later, up next.
 * `compact` is the narrow up-next style.
 */
export default function VideoRow({
  target,
  now,
  compact,
  note,
  actions,
}: {
  target: Target;
  now: Date;
  compact?: boolean;
  note?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  const { video, category, discovery } = target;
  const { title, original, about } = useAbout(video);
  return (
    <article className="row" data-compact={compact || undefined}>
      <Link href={`/watch/${video.id}`} className="row-thumb" tabIndex={-1} aria-hidden="true">
        <Thumb video={video} sizes={compact ? "168px" : "360px"} />
      </Link>
      <div className="row-text">
        <h3 className="row-title">
          <Link href={`/watch/${video.id}`} title={title === original ? title : `Creator's title: ${original}`}>
            {title}
          </Link>
        </h3>
        {about?.summary && (
          <p className="summary" data-compact={compact || undefined} title={about.summary}>
            {about.summary}
          </p>
        )}
        {compact ? (
          <>
            <p className="tile-sub">
              <Link href={`/channel/${video.channelId}`}>{video.channelTitle}</Link>
            </p>
            <p className="tile-sub">
              <CategoryTag category={category} />
              <span aria-hidden="true"> · </span>
              {timeAgo(video.publishedAt, now)}
            </p>
          </>
        ) : (
          <>
            <p className="tile-sub">
              <CategoryTag category={category} />
              <span aria-hidden="true"> · </span>
              {timeAgo(video.publishedAt, now)}
              {discovery && <span className="new-pill">New to you</span>}
            </p>
            <Link href={`/channel/${video.channelId}`} className="row-channel">
              <Avatar src={video.channelThumb} name={video.channelTitle} size={24} />
              {video.channelTitle}
            </Link>
            {!about?.summary && video.description && <p className="row-desc">{video.description}</p>}
          </>
        )}
        {note}
        {actions && <div className="actions">{actions}</div>}
      </div>
      {!compact && !actions && <CardMenu target={target} />}
      {compact && <CardMenu target={target} />}
    </article>
  );
}
