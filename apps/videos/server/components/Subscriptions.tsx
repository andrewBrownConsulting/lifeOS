"use client";

import Link from "next/link";
import { isShort } from "@/lib/feed";
import { useLibrary } from "@/lib/library";
import { useHydrated, useSettings } from "@/lib/store";
import { Avatar, targetFor, useInfinite } from "./ui";
import VideoTile from "./VideoTile";

/** Everything new from channels you follow, newest first. */
export default function Subscriptions() {
  const hydrated = useHydrated();
  const settings = useSettings();
  const library = useLibrary();
  const followed = new Set(settings.channels.map((c) => c.id));
  const avatars = new Map(library.videos.map((v) => [v.channelId, v.channelThumb]));
  const videos = library.videos
    .filter((v) => followed.has(v.channelId) && !isShort(v))
    .sort((a, b) => b.publishedAt.localeCompare(a.publishedAt));
  const { shown, sentinel } = useInfinite(videos.length);

  if (!hydrated) return <main className="home" />;
  const now = new Date();

  return (
    <main className="home">
      <h1 className="page-title">Subscriptions</h1>
      {settings.channels.length === 0 ? (
        <div className="notice">
          <p className="body">You don&apos;t follow any channels yet.</p>
          <div>
            <Link href="/setup" className="btn btn-primary">
              Add channels
            </Link>
          </div>
        </div>
      ) : (
        <>
          <div className="channel-strip">
            {settings.channels.map((c) => (
              <Link key={c.id} href={`/channel/${c.id}`} className="strip-item">
                <Avatar src={c.thumbnail || avatars.get(c.id)} name={c.title} size={56} />
                <span>{c.title}</span>
              </Link>
            ))}
          </div>
          {!videos.length && library.loading && <p className="status">Loading…</p>}
          <div className="grid">
            {videos.slice(0, shown).map((v) => (
              <VideoTile key={v.id} target={targetFor(v, settings)} now={now} />
            ))}
          </div>
          {shown < videos.length && <div ref={sentinel} className="sentinel" aria-hidden="true" />}
        </>
      )}
    </main>
  );
}
