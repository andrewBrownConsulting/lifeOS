"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { rate, type Target } from "@/lib/actions";
import { ApiError, asApiError, fetchVideo } from "@/lib/client";
import { formatMinutes, timeAgo } from "@/lib/dates";
import { isFinished } from "@/lib/feed";
import { useAbout } from "@/lib/about";
import { useFeed } from "@/lib/library";
import {
  logWatch,
  minutesToday,
  toggleLater,
  useHistory,
  useHydrated,
  useLater,
  useMix,
  useSettings,
} from "@/lib/store";
import type { Video, Worth } from "@/lib/types";
import DiscoveryFollowUp from "./DiscoveryFollowUp";
import Karaoke, { toggleKaraoke, useKaraokeOn } from "./Karaoke";
import { PaceControl, usePace, usePaceSettings, type PacePlayer } from "./Pace";
import { useCaptions } from "@/lib/captions-client";
import { KeyMissing } from "./Today";
import { Avatar, CategoryTag, FollowButton, targetFor } from "./ui";
import { WORTH_OPTIONS } from "./VideoCard";

interface YTPlayer extends PacePlayer {
  destroy(): void;
  /** Undocumented, long-standing: turns the player's own captions off. */
  unloadModule?(name: string): void;
}
interface YTNamespace {
  Player: new (
    el: HTMLElement,
    opts: {
      videoId: string;
      playerVars?: Record<string, number | string>;
      events?: { onStateChange?: (e: { data: number }) => void };
    },
  ) => YTPlayer;
  PlayerState: { ENDED: number; PLAYING: number; PAUSED: number };
}
declare global {
  interface Window {
    YT?: YTNamespace;
    onYouTubeIframeAPIReady?: () => void;
  }
}

/** Watching less than this doesn't count as watching. */
const MIN_COUNTED_SEC = 30;
const SAVE_EVERY_SEC = 15;

let apiPromise: Promise<YTNamespace> | null = null;
function loadYouTubeApi(): Promise<YTNamespace> {
  if (window.YT?.Player) return Promise.resolve(window.YT);
  apiPromise ??= new Promise((resolve) => {
    const prev = window.onYouTubeIframeAPIReady;
    window.onYouTubeIframeAPIReady = () => {
      prev?.();
      resolve(window.YT!);
    };
    const script = document.createElement("script");
    script.src = "https://www.youtube.com/iframe_api";
    document.head.appendChild(script);
  });
  return apiPromise;
}

/** The honest title, with the creator's original a click away. */
function WatchTitle({ video }: { video: Video }) {
  const { title, original } = useAbout(video, true);
  const [showOriginal, setShowOriginal] = useState(false);
  const differs = title !== original;
  return (
    <div className="watch-heading">
      <h1 className="watch-title">{showOriginal ? original : title}</h1>
      {differs && (
        <button
          type="button"
          className="link-btn small"
          aria-pressed={showOriginal}
          onClick={() => setShowOriginal((o) => !o)}
        >
          {showOriginal ? "Show the plain title" : "Show the creator's title"}
        </button>
      )}
    </div>
  );
}

/** The summary, written from the captions (or the description). */
function InShort({ video }: { video: Video }) {
  const { about } = useAbout(video, true);
  return (
    <section className="in-short" aria-labelledby="in-short-h" aria-busy={!about || undefined}>
      <h2 id="in-short-h">In short</h2>
      {about?.summary ? (
        <>
          <p>{about.summary}</p>
          <p className="small">
            Written by your local model from the video&apos;s{" "}
            {about.source === "captions"
              ? "captions"
              : about.retry
                ? "description for now. YouTube is limiting caption downloads; it will redo this from the captions later"
                : "description (no captions available)"}
            .
          </p>
        </>
      ) : (
        <p className="small">Summarising…</p>
      )}
    </section>
  );
}

function Description({ video, target, now }: { video: Video; target: Target; now: Date }) {
  const [open, setOpen] = useState(false);
  const text = video.description.trim();
  return (
    <section className="desc" data-open={open || undefined}>
      <p className="desc-meta">
        {timeAgo(video.publishedAt, now)}
        <span aria-hidden="true"> · </span>
        <CategoryTag category={target.category} />
        {target.discovery && <span className="new-pill">New to you</span>}
      </p>
      {text ? (
        <>
          <p className="desc-text">{text}</p>
          {text.length > 240 && (
            <button type="button" className="link-btn" onClick={() => setOpen((o) => !o)}>
              {open ? "Show less" : "…more"}
            </button>
          )}
        </>
      ) : (
        <p className="desc-text small">No description.</p>
      )}
    </section>
  );
}

export default function Player({ videoId }: { videoId: string }) {
  const hydrated = useHydrated();
  const settings = useSettings();
  const history = useHistory();
  const mix = useMix();
  const later = useLater();
  const feed = useFeed();

  const host = useRef<HTMLDivElement>(null);
  const player = useRef<YTPlayer | null>(null);
  const paceOn = usePaceSettings().on;
  const karaokeOn = useKaraokeOn();
  const captions = useCaptions(videoId, paceOn || karaokeOn);
  const pace = usePace(videoId, player, captions);
  const showKaraoke = karaokeOn && captions?.kind === "ready";
  // Ours replace YouTube's own captions while they're showing (theirs still
  // work when ours aren't available).
  const karaokeShown = useRef(showKaraoke);
  useEffect(() => {
    karaokeShown.current = showKaraoke;
    if (showKaraoke) player.current?.unloadModule?.("captions");
  }, [showKaraoke]);
  const furthest = useRef(0);
  const target = useRef<Target | null>(null);
  const [ended, setEnded] = useState(false);
  const [fetched, setFetched] = useState<Video | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);

  // Full details (description, avatar) for any video, including ones from outside the feed.
  useEffect(() => {
    let live = true;
    fetchVideo(videoId)
      .then((v) => live && setFetched(v))
      .catch((e) => live && setLoadError(asApiError(e)));
    return () => {
      live = false;
    };
  }, [videoId]);

  const mixItem = mix?.items.find((i) => i.video.id === videoId);
  const known =
    mixItem?.video ??
    feed.videos.find((v) => v.id === videoId) ??
    later.find((v) => v.id === videoId);
  const video: Video | null = known
    ? fetched
      ? { ...known, description: fetched.description, channelThumb: fetched.channelThumb ?? known.channelThumb }
      : known
    : fetched;
  const current: Target | null = video
    ? mixItem
      ? { ...mixItem, video }
      : targetFor(video, settings)
    : null;

  useEffect(() => {
    target.current = current;
  });

  // The player, plus noting how far you get (for today's balance only).
  useEffect(() => {
    let cancelled = false;
    let saved = 0;
    const save = () => {
      const t = target.current;
      if (!t || furthest.current < MIN_COUNTED_SEC || furthest.current - saved < 1) return;
      logWatch(t.video, t.category, !!t.discovery, furthest.current);
      saved = furthest.current;
    };
    const sample = () => {
      const p = player.current;
      if (!p?.getCurrentTime) return;
      furthest.current = Math.max(furthest.current, p.getCurrentTime());
    };

    loadYouTubeApi().then((YT) => {
      if (cancelled || !host.current) return;
      const el = document.createElement("div");
      host.current.replaceChildren(el);
      player.current = new YT.Player(el, {
        videoId,
        playerVars: { autoplay: 1, rel: 0, playsinline: 1, modestbranding: 1 },
        events: {
          onStateChange: (e) => {
            if (e.data === YT.PlayerState.ENDED) {
              furthest.current = Math.max(furthest.current, player.current?.getDuration() ?? 0);
              setEnded(true);
              save();
            } else if (e.data === YT.PlayerState.PAUSED) {
              sample();
              save();
            } else if (e.data === YT.PlayerState.PLAYING) {
              setEnded(false);
              if (karaokeShown.current) player.current?.unloadModule?.("captions");
            }
          },
        },
      });
    });

    const tick = window.setInterval(() => {
      if (player.current?.getPlayerState?.() !== 1) return;
      sample();
      if (furthest.current - saved >= SAVE_EVERY_SEC) save();
    }, 5000);
    window.addEventListener("pagehide", save);

    return () => {
      cancelled = true;
      sample();
      save();
      window.clearInterval(tick);
      window.removeEventListener("pagehide", save);
      player.current?.destroy();
      player.current = null;
    };
  }, [videoId]);

  const byId = new Map(history.map((h) => [h.videoId, h]));
  const entry = byId.get(videoId);
  const answered = entry?.status === "watched" && !!entry.worth;
  const saved = later.some((v) => v.id === videoId);
  const now = hydrated ? new Date() : null;

  const nextInMix = mixItem
    ? mix?.items.find(
        (i) => i.video.id !== videoId && !isFinished(byId.get(i.video.id), i.video.durationSec),
      )
    : undefined;
  const overBudget = hydrated && minutesToday(history) >= settings.budgetMin;

  const answer = (worth: Worth) => {
    if (!current) return;
    rate(current, worth, entry?.status === "watched" ? undefined : Math.round(furthest.current / 60));
  };

  return (
    <main className="watch">
      <div className="player-stage">
        <div className="player-wrap" style={{ position: "relative" }}>
          <div ref={host} />
          {showKaraoke && <Karaoke lines={captions.lines} player={player} />}
          {ended && (
            <div className="ended">
              <p>That&apos;s the end. No autoplay here.</p>
              {nextInMix && (
                <Link href={`/watch/${nextInMix.video.id}`} className="btn btn-primary">
                  Next in today&apos;s mix
                </Link>
              )}
            </div>
          )}
        </div>
      </div>

      <div className="watch-primary">
        {overBudget && (
          <div className="budget-note" role="status">
            <strong>You&apos;ve reached today&apos;s {formatMinutes(settings.budgetMin)}.</strong>{" "}
            Nothing plays next on its own. Stopping here is a good call.
          </div>
        )}
        {loadError?.code === "missing_key" && <KeyMissing />}
        {loadError && loadError.code !== "missing_key" && !video && (
          <p className="error">{loadError.message}</p>
        )}
        {video && current && (
          <>
            <WatchTitle video={video} />
            <div className="watch-bar">
              <Link href={`/channel/${video.channelId}`} className="channel-link">
                <Avatar src={video.channelThumb} name={video.channelTitle} size={40} />
                <span>{video.channelTitle}</span>
              </Link>
              <FollowButton
                channel={{ id: video.channelId, title: video.channelTitle, thumbnail: video.channelThumb }}
                defaultCategory={current.category}
              />
              <div className="watch-tools">
                <PaceControl status={pace} />
                <button
                  type="button"
                  className="btn"
                  aria-pressed={karaokeOn}
                  onClick={toggleKaraoke}
                  title={
                    captions?.kind === "none"
                      ? "This video has no captions"
                      : captions?.kind === "blocked"
                        ? "YouTube isn't handing out captions right now"
                        : "Captions that light up word by word"
                  }
                >
                  Captions
                </button>
                <button
                  type="button"
                  className="btn"
                  aria-pressed={saved}
                  onClick={() => toggleLater(video)}
                >
                  {saved ? "Saved" : "Watch later"}
                </button>
              </div>
            </div>

            <InShort video={video} />

            <section className="worth" aria-labelledby="worth-h">
              {answered ? (
                <>
                  <h2 id="worth-h">Thanks. That shapes what you see next.</h2>
                  <div className="actions" role="group" aria-label="Change your answer">
                    {WORTH_OPTIONS.map((o) => (
                      <button
                        key={o.value}
                        type="button"
                        className="btn"
                        aria-pressed={entry?.worth === o.value}
                        onClick={() => answer(o.value)}
                      >
                        {o.label}
                      </button>
                    ))}
                  </div>
                  <DiscoveryFollowUp item={current} entry={entry} />
                </>
              ) : (
                <>
                  <h2 id="worth-h">{ended ? "Was it worth your time?" : "Finished, or had enough?"}</h2>
                  <p className="body">
                    Your answer is how mediaOS learns. It never treats how long you watched as a sign
                    you liked something.
                  </p>
                  <div className="actions" role="group" aria-label="Was it worth it?">
                    {WORTH_OPTIONS.map((o) => (
                      <button key={o.value} type="button" className="btn" onClick={() => answer(o.value)}>
                        {o.label}
                      </button>
                    ))}
                  </div>
                </>
              )}
            </section>

            {now && <Description video={video} target={current} now={now} />}
          </>
        )}
      </div>

    </main>
  );
}
