"use client";

import Image from "next/image";
import { useEffect, useState } from "react";
import { ApiError, asApiError, fetchChannelPage, type ChannelPage as Data } from "@/lib/client";
import { isShort } from "@/lib/feed";
import { categorize } from "@/lib/mix";
import { useHydrated, useSettings } from "@/lib/store";
import { KeyMissing } from "./Today";
import { Avatar, FollowButton, targetFor } from "./ui";
import VideoTile from "./VideoTile";

export default function ChannelPage({ channelId }: { channelId: string }) {
  const hydrated = useHydrated();
  const settings = useSettings();
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    let live = true;
    fetchChannelPage(channelId)
      .then((d) => live && setData(d))
      .catch((e) => live && setError(asApiError(e)));
    return () => {
      live = false;
    };
  }, [channelId]);

  if (error?.code === "missing_key") return <main className="home"><KeyMissing /></main>;
  if (error) return <main className="home"><p className="error">{error.message}</p></main>;
  if (!data || !hydrated) return <main className="home"><p className="status">Loading channel…</p></main>;

  const { channel } = data;
  const videos = data.videos.filter((v) => !isShort(v));
  const followed = settings.channels.find((c) => c.id === channel.id);
  const guess = videos[0] ? categorize(videos[0], settings) : "int";
  const now = new Date();

  return (
    <main className="home">
      {channel.banner && (
        <div className="banner">
          <Image src={`${channel.banner}=w2120`} alt="" fill sizes="100vw" unoptimized />
        </div>
      )}
      <header className="channel-head">
        <Avatar src={channel.thumbnail} name={channel.title} size={120} />
        <div className="channel-info">
          <h1 className="page-title">{channel.title}</h1>
          <p className="small">
            {channel.handle}
            {channel.handle && " · "}
            {videos.length} recent videos
          </p>
          {channel.description && <p className="channel-desc">{channel.description}</p>}
          <FollowButton channel={channel} defaultCategory={followed?.category ?? guess} />
        </div>
      </header>
      <h2 className="feed-h">Latest videos</h2>
      <div className="grid">
        {videos.map((v) => (
          <VideoTile
            key={v.id}
            target={targetFor(followed ? { ...v, assignedCategory: followed.category } : v, settings)}
            now={now}
          />
        ))}
      </div>
    </main>
  );
}
