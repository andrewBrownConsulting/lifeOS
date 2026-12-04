"use client";

import Link from "next/link";
import { useState } from "react";
import { CATEGORY_META } from "@/lib/categories";
import { formatMinutes } from "@/lib/dates";
import { filterFeed, isFinished, type FeedFilter } from "@/lib/feed";
import { hasSources, useFeed, useTodaysMix } from "@/lib/library";
import { getSettings, minutesToday, saveSettings, useHistory, useHydrated, useSettings } from "@/lib/store";
import { CATEGORIES } from "@/lib/types";
import DetailCard from "./DetailCard";
import { KeyMissing } from "./Today";
import { useInfinite } from "./ui";
import VideoTile from "./VideoTile";

const same = (a: FeedFilter, b: FeedFilter) => JSON.stringify(a) === JSON.stringify(b);

function Chips({ value, onChange }: { value: FeedFilter; onChange: (f: FeedFilter) => void }) {
  const settings = useSettings();
  const chips: { label: string; filter: FeedFilter }[] = [
    { label: "All", filter: { kind: "all" } },
    ...CATEGORIES.map((c) => ({
      label: CATEGORY_META[c].label,
      filter: { kind: "category", category: c } as FeedFilter,
    })),
    { label: "From your channels", filter: { kind: "following" } },
    { label: "New to you", filter: { kind: "new" } },
    ...settings.intentions.map((i) => ({
      label: i.text,
      filter: { kind: "intention", id: i.id } as FeedFilter,
    })),
  ];
  return (
    <div className="chips" role="group" aria-label="Filter the feed">
      {chips.map((c) => (
        <button
          key={c.label + c.filter.kind}
          type="button"
          className="chip"
          aria-pressed={same(c.filter, value)}
          onClick={() => onChange(c.filter)}
        >
          {c.label}
        </button>
      ))}
    </div>
  );
}

function ViewSwitch({ view }: { view: "one" | "grid" }) {
  const set = (homeView: "one" | "grid") => saveSettings({ ...getSettings(), homeView });
  return (
    <div className="view-switch" role="group" aria-label="Show the feed">
      <button type="button" className="chip" aria-pressed={view === "one"} onClick={() => set("one")}>
        Detailed
      </button>
      <button type="button" className="chip" aria-pressed={view === "grid"} onClick={() => set("grid")}>
        Grid
      </button>
    </div>
  );
}

function MixShelf({ now }: { now: Date }) {
  const mix = useTodaysMix();
  const history = useHistory();
  if (!mix.items.length) return null;
  const byId = new Map(history.map((h) => [h.videoId, h]));
  const left = mix.items.filter((i) => !isFinished(byId.get(i.video.id), i.video.durationSec));
  const leftMin = Math.round(left.reduce((a, i) => a + i.video.durationSec, 0) / 60);
  return (
    <section className="shelf" aria-labelledby="shelf-h">
      <div className="shelf-head">
        <div>
          <h2 id="shelf-h">Today&apos;s mix</h2>
          <p className="small">
            {left.length
              ? `${left.length} of ${mix.items.length} left · ${formatMinutes(leftMin)} · balanced for your week`
              : "All done for today."}
          </p>
        </div>
        <Link href="/mix" className="btn">
          Open the mix
        </Link>
      </div>
      <div className="shelf-row">
        {mix.items.map((item) => (
          <VideoTile
            key={item.video.id}
            target={item}
            now={now}
            dim={isFinished(byId.get(item.video.id), item.video.durationSec)}
          />
        ))}
      </div>
    </section>
  );
}

export default function Home() {
  const hydrated = useHydrated();
  const settings = useSettings();
  const history = useHistory();
  const feed = useFeed();
  const [filter, setFilter] = useState<FeedFilter>({ kind: "all" });
  const items = filterFeed(feed.items, filter, settings);
  const view = settings.homeView ?? "one";
  // Detailed cards are tall, so they come in smaller steps.
  const { shown, sentinel, reset } = useInfinite(items.length, view === "one" ? 10 : 36);

  if (!hydrated) return <main className="home" />;
  const now = new Date();

  if (!hasSources(settings)) {
    return (
      <main className="home">
        <div className="notice onboarding">
          <h2>Welcome to mediaOS</h2>
          <p className="body">
            Your feed is built from channels you trust and what you want more of (your intentions),
            then balanced across entertainment, interests and education. Start with a few of each.
          </p>
          <div>
            <Link href="/setup" className="btn btn-primary">
              Set intentions and channels
            </Link>
          </div>
        </div>
      </main>
    );
  }

  const watchedToday = minutesToday(history);
  const overBudget = watchedToday >= settings.budgetMin;

  let status: React.ReactNode = null;
  if (feed.error?.code === "missing_key") status = <KeyMissing />;
  else if (feed.error) {
    status = (
      <div className="notice">
        <h2>Couldn&apos;t load your feed</h2>
        <p className="error">{feed.error.message}</p>
        <div>
          <button type="button" className="btn btn-primary" onClick={feed.retry}>
            Try again
          </button>
        </div>
      </div>
    );
  }

  return (
    <main className="home" data-view={view}>
      <div className="home-bar">
        <Chips
          value={filter}
          onChange={(f) => {
            setFilter(f);
            reset();
            window.scrollTo({ top: 0 });
          }}
        />
        <ViewSwitch view={view} />
      </div>
      {status}
      {overBudget && (
        <div className="budget-note" role="status">
          <strong>That&apos;s your {formatMinutes(settings.budgetMin)} for today.</strong> The feed is
          still here if you want it, but this is a good place to stop.
        </div>
      )}
      {filter.kind === "all" && view === "grid" && <MixShelf now={now} />}

      {!feed.videos.length && feed.loading ? (
        <div className="grid" aria-busy="true" aria-label="Loading your feed">
          {Array.from({ length: 12 }, (_, i) => (
            <div key={i} className="tile-skeleton" />
          ))}
        </div>
      ) : (
        <>
          {filter.kind === "all" && items.length > 0 && (
            <h2 className="feed-h">
              Your feed <span className="small">· {items.length} videos, balanced as you go</span>
            </h2>
          )}
          {view === "one" ? (
            <div className="focus">
              {items.slice(0, shown).map((item) => (
                <DetailCard key={item.video.id} item={item} now={now} />
              ))}
            </div>
          ) : (
            <div className="grid">
              {items.slice(0, shown).map((item) => (
                <VideoTile key={item.video.id} target={item} now={now} />
              ))}
            </div>
          )}
          {shown < items.length ? (
            <div ref={sentinel} className="sentinel" aria-hidden="true" />
          ) : (
            feed.videos.length > 0 && (
              <div className="end-card">
                <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="#1C1B19" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
                </svg>
                <h2>{items.length ? "You've reached the end." : "Nothing here right now."}</h2>
                <p>
                  That&apos;s everything new from your channels, intentions and discoveries today.
                  The feed refills tomorrow, shaped by what you found worth it.
                </p>
              </div>
            )
          )}
        </>
      )}
    </main>
  );
}
