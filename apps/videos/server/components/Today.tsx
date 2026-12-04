"use client";

import Link from "next/link";
import { isFinished } from "@/lib/feed";
import { hasSources as sourcesIn, useTodaysMix } from "@/lib/library";
import { useHistory, useHydrated, useMix, useSettings } from "@/lib/store";
import Sidebar from "./Sidebar";
import VideoCard from "./VideoCard";

function greeting(d: Date) {
  const h = d.getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

function aboutTime(min: number) {
  if (min < 60) return `about ${min} minutes`;
  const h = Math.round((min / 60) * 2) / 2;
  return `about ${h} ${h === 1 ? "hour" : "hours"}`;
}

export function KeyMissing() {
  return (
    <div className="notice">
      <h2>Connect YouTube</h2>
      <p className="body">mediaOS needs a YouTube Data API key to find videos. It&apos;s free.</p>
      <ol>
        <li>In Google Cloud Console, create a project.</li>
        <li>Enable <strong>YouTube Data API v3</strong>.</li>
        <li>Under Credentials, create an API key.</li>
        <li>
          Put it in <code>.env.local</code> as <code>YOUTUBE_API_KEY=…</code> and restart{" "}
          <code>npm run dev</code>.
        </li>
      </ol>
    </div>
  );
}

export default function Today() {
  const hydrated = useHydrated();
  const settings = useSettings();
  const history = useHistory();
  const mix = useMix();
  const today = useTodaysMix();
  const { error, loading } = today;
  const hasSources = sourcesIn(settings);

  const now = hydrated ? new Date() : null;
  const items = today.items;
  const byId = new Map(history.map((h) => [h.videoId, h]));
  const totalMin = Math.round(items.reduce((a, i) => a + i.video.durationSec, 0) / 60);
  const done = items.filter((i) => isFinished(byId.get(i.video.id), i.video.durationSec)).length;
  const leftMin = Math.round(
    items
      .filter((i) => !isFinished(byId.get(i.video.id), i.video.durationSec))
      .reduce((a, i) => a + i.video.durationSec, 0) / 60,
  );
  const finished = items.length > 0 && done === items.length;

  let body: React.ReactNode;
  if (!hydrated) {
    body = null;
  } else if (!hasSources) {
    body = (
      <div className="notice">
        <h2>Let&apos;s set up your first mix</h2>
        <p className="body">
          Tell mediaOS what you want more of (your intentions) and a few channels you trust. Each
          day you&apos;ll get a short, balanced mix that ends.
        </p>
        <div>
          <Link href="/setup" className="btn btn-primary">
            Set intentions and channels
          </Link>
        </div>
      </div>
    );
  } else if (error?.code === "missing_key") {
    body = <KeyMissing />;
  } else if (error) {
    body = (
      <div className="notice">
        <h2>Couldn&apos;t build today&apos;s mix</h2>
        <p className="error">{error.message}</p>
        <div>
          <button type="button" className="btn btn-primary" onClick={today.retry}>
            Try again
          </button>
        </div>
      </div>
    );
  } else if (loading) {
    body = <p className="status" role="status">Building today&apos;s mix…</p>;
  } else if (!items.length) {
    body = (
      <div className="notice">
        <h2>Nothing fit today&apos;s rules</h2>
        <p className="body">
          None of the new videos fit your budget and balance. Add a few more channels or
          intentions and rebuild.
        </p>
        <div>
          <Link href="/setup" className="btn btn-primary">
            Add channels
          </Link>
        </div>
      </div>
    );
  } else {
    body = (
      <>
        {items.map((item) => (
          <VideoCard key={item.video.id} item={item} entry={byId.get(item.video.id)} />
        ))}
        <div className="end-card">
          <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#1C1B19" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
          </svg>
          <h2>{finished ? "You're done for today." : "That's the whole mix for today."}</h2>
          <p>
            This is the balanced day: nothing more loads below it. The full feed is on{" "}
            <Link href="/">Home</Link> if you want it. Tomorrow&apos;s mix is built fresh, tuned by
            what you found worth it and what you skipped.
          </p>
        </div>
      </>
    );
  }

  return (
    <main className="page">
      <section className="feed" aria-label="Today's mix">
        <div className="intro">
          <p className="eyebrow">
            {now?.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}
          </p>
          <h1 className="title">
            {now ? `${greeting(now)}. Here's today's mix.` : "Today's mix"}
          </h1>
          {items.length > 0 && (
            <>
              <p className="lede">
                {items.length} videos, chosen to balance entertainment, your interests and
                learning. {aboutTime(totalMin).replace(/^a/, "A")} in total. When you reach the end,
                you&apos;re done: no autoplay, no endless scroll.
              </p>
              <p className="progress">
                {done} of {items.length} watched · {leftMin} min left in today&apos;s mix
              </p>
            </>
          )}
        </div>
        {body}
      </section>
      {hydrated && <Sidebar mix={mix} history={history} settings={settings} />}
    </main>
  );
}
