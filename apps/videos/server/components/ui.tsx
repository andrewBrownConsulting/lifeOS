"use client";

import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { toggleSkip, type Target } from "@/lib/actions";
import { CATEGORY_META } from "@/lib/categories";
import { formatDuration } from "@/lib/dates";
import { FEED_RULES } from "@/lib/feed";
import { categorize } from "@/lib/mix";
import {
  followChannel,
  muteChannel,
  setChannelCategory,
  toggleLater,
  unfollowChannel,
  useHistory,
  useLater,
  useSettings,
} from "@/lib/store";
import { CATEGORIES, type Category, type Settings, type Video } from "@/lib/types";

/** How a video fits you: its category and whether its channel is new to you. */
export function targetFor(video: Video, settings: Settings): Target {
  return {
    video,
    category: categorize(video, settings),
    discovery: !settings.channels.some((c) => c.id === video.channelId),
  };
}

export const thumbFor = (v: { id: string; thumbnail?: string }) =>
  v.thumbnail || `https://i.ytimg.com/vi/${v.id}/mqdefault.jpg`;

export function Avatar({ src, name, size = 36 }: { src?: string; name: string; size?: number }) {
  if (src) {
    return <Image src={src} alt="" width={size} height={size} className="avatar" unoptimized />;
  }
  return (
    <span
      className="avatar avatar-fallback"
      style={{ width: size, height: size, fontSize: size * 0.42 }}
      aria-hidden="true"
    >
      {name.trim().charAt(0).toUpperCase() || "?"}
    </span>
  );
}

/** Thumbnail with duration and how far you've watched. */
export function Thumb({ video, sizes }: { video: Video; sizes: string }) {
  const history = useHistory();
  const entry = history.find((h) => h.videoId === video.id);
  const progress =
    entry?.watchedSec && video.durationSec
      ? Math.min(1, entry.watchedSec / video.durationSec)
      : entry?.status === "watched"
        ? 1
        : 0;
  return (
    <span className="thumb-img" style={{ background: CATEGORY_META[categoryOf(video)].tint }}>
      <Image src={thumbFor(video)} alt="" fill sizes={sizes} unoptimized />
      <span className="duration">{formatDuration(video.durationSec)}</span>
      {progress > 0 && (
        <span className="progress-bar" aria-hidden="true">
          <span style={{ width: `${Math.round(progress * 100)}%` }} />
        </span>
      )}
      {progress >= FEED_RULES.finishedShare && <span className="sr-only">Watched</span>}
    </span>
  );
}

const categoryOf = (v: Video): Category => v.assignedCategory ?? "int";

export function CategoryTag({ category }: { category: Category }) {
  const meta = CATEGORY_META[category];
  return (
    <span className="cat-inline">
      <span className="dot" style={{ background: meta.color }} aria-hidden="true" />
      {meta.label}
    </span>
  );
}

/** ⋮ menu on a video: Watch later, Not interested, Don't recommend channel. */
export function CardMenu({ target }: { target: Target }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const later = useLater();
  const history = useHistory();
  const saved = later.some((v) => v.id === target.video.id);
  const skipped = history.some((h) => h.videoId === target.video.id && h.status === "skipped");

  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !ref.current?.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  const act = (fn: () => void) => () => {
    fn();
    setOpen(false);
  };

  return (
    <div className="menu-wrap" ref={ref}>
      <button
        type="button"
        className="icon-btn"
        aria-label={`More options for ${target.video.title}`}
        aria-expanded={open}
        aria-haspopup="menu"
        onClick={() => setOpen((o) => !o)}
      >
        <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <circle cx="12" cy="5" r="1.8" />
          <circle cx="12" cy="12" r="1.8" />
          <circle cx="12" cy="19" r="1.8" />
        </svg>
      </button>
      {open && (
        <div className="menu" role="menu">
          <button type="button" role="menuitem" onClick={act(() => toggleLater(target.video))}>
            {saved ? "Remove from Watch later" : "Save to Watch later"}
          </button>
          <button type="button" role="menuitem" onClick={act(() => toggleSkip(target))}>
            {skipped ? "Undo Not interested" : "Not interested"}
          </button>
          {target.discovery && (
            <button
              type="button"
              role="menuitem"
              onClick={act(() => muteChannel(target.video.channelId, target.video.channelTitle))}
            >
              Don&apos;t recommend {target.video.channelTitle}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Follow / Following, with the category the channel counts as. */
export function FollowButton({
  channel,
  defaultCategory,
}: {
  channel: { id: string; title: string; thumbnail?: string };
  defaultCategory: Category;
}) {
  const settings = useSettings();
  const followed = settings.channels.find((c) => c.id === channel.id);
  const [cat, setCat] = useState<Category>(defaultCategory);
  const selectId = `follow-cat-${channel.id}`;
  return (
    <div className="follow">
      <label htmlFor={selectId} className="sr-only">
        {channel.title} counts as
      </label>
      <select
        id={selectId}
        className="select select-sm"
        value={followed?.category ?? cat}
        onChange={(e) => {
          const c = e.target.value as Category;
          setCat(c);
          if (followed) setChannelCategory(channel.id, c);
        }}
      >
        {CATEGORIES.map((c) => (
          <option key={c} value={c}>
            {CATEGORY_META[c].label}
          </option>
        ))}
      </select>
      {followed ? (
        <button
          type="button"
          className="btn"
          aria-pressed="true"
          title="Unfollow"
          onClick={() => unfollowChannel(channel.id)}
        >
          Following
        </button>
      ) : (
        <button
          type="button"
          className="btn btn-primary"
          onClick={() =>
            followChannel({
              id: channel.id,
              title: channel.title,
              thumbnail: channel.thumbnail ?? "",
              category: cat,
            })
          }
        >
          Follow
        </button>
      )}
    </div>
  );
}

export function useInfinite(total: number, step = 36) {
  const [shown, setShown] = useState(step);
  const sentinel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) setShown((n) => Math.min(total, n + step));
      },
      { rootMargin: "800px" },
    );
    io.observe(el);
    return () => io.disconnect();
    // Re-observe after each step: a sentinel that stays in view fires again.
  }, [total, step, shown]);
  return { shown: Math.min(shown, total), sentinel, reset: () => setShown(step) };
}
