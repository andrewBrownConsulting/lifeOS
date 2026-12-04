"use client";

import Image from "next/image";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { CATEGORY_META } from "@/lib/categories";
import { ApiError, lookupChannel } from "@/lib/client";
import { localDate } from "@/lib/dates";
import { todaysSearch } from "@/lib/discovery";
import { discoveryShare } from "@/lib/mix";
import {
  getSettings,
  saveMix,
  saveSettings,
  unmuteChannel,
  useHistory,
  useHydrated,
  useSettings,
} from "@/lib/store";
import { CATEGORIES, type Category, type Settings } from "@/lib/types";
import { KeyMissing } from "./Today";

const BUDGETS = [30, 60, 90, 120, 180];
const MAX_INTENTIONS = 5;

function update(patch: (s: Settings) => Settings) {
  saveSettings(patch(getSettings()));
}

function CategorySelect({
  id,
  value,
  onChange,
  label,
}: {
  id: string;
  value: Category;
  onChange: (c: Category) => void;
  label: string;
}) {
  return (
    <>
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <select
        id={id}
        className="select"
        value={value}
        onChange={(e) => onChange(e.target.value as Category)}
      >
        {CATEGORIES.map((c) => (
          <option key={c} value={c}>
            {CATEGORY_META[c].label}
          </option>
        ))}
      </select>
    </>
  );
}

export default function Setup() {
  const hydrated = useHydrated();
  const settings = useSettings();
  const history = useHistory();
  const router = useRouter();

  const [intentText, setIntentText] = useState("");
  const [intentCat, setIntentCat] = useState<Category>("edu");
  const [channelQ, setChannelQ] = useState("");
  const [channelCat, setChannelCat] = useState<Category>("int");
  const [adding, setAdding] = useState(false);
  const [channelError, setChannelError] = useState<ApiError | null>(null);

  if (!hydrated) return <main className="narrow" />;

  const search = todaysSearch(settings.intentions, localDate());
  const share = Math.round(discoveryShare(history, new Date()) * 100);

  const addIntention = (e: React.FormEvent) => {
    e.preventDefault();
    const text = intentText.trim();
    if (!text || settings.intentions.length >= MAX_INTENTIONS) return;
    update((s) => ({
      ...s,
      intentions: [...s.intentions, { id: crypto.randomUUID(), text, category: intentCat }],
    }));
    setIntentText("");
  };

  const addChannel = async (e: React.FormEvent) => {
    e.preventDefault();
    const q = channelQ.trim();
    if (!q) return;
    setAdding(true);
    setChannelError(null);
    try {
      const ch = await lookupChannel(q);
      update((s) => ({
        ...s,
        channels: [
          ...s.channels.filter((c) => c.id !== ch.id),
          { ...ch, category: channelCat },
        ],
      }));
      setChannelQ("");
    } catch (err) {
      setChannelError(err instanceof ApiError ? err : new ApiError("unknown", String(err)));
    } finally {
      setAdding(false);
    }
  };

  const rebuild = () => {
    saveMix(null);
    router.push("/mix");
  };

  return (
    <main className="narrow">
      <div className="intro">
        <h1 className="title">Intentions &amp; channels</h1>
        <p className="lede">
          These shape your daily mix. Changes apply to tomorrow&apos;s mix, or you can rebuild
          today&apos;s now.
        </p>
      </div>

      <section className="panel" aria-labelledby="budget-h">
        <h3 id="budget-h">Daily budget</h3>
        <p className="body">The most time a day&apos;s mix will ask of you.</p>
        <div className="pills" role="group" aria-labelledby="budget-h">
          {BUDGETS.map((b) => (
            <button
              key={b}
              type="button"
              className="btn"
              aria-pressed={settings.budgetMin === b}
              onClick={() => update((s) => ({ ...s, budgetMin: b }))}
            >
              {b < 60 ? `${b} min` : `${b / 60}h`}
            </button>
          ))}
        </div>
      </section>

      <section className="panel" aria-labelledby="int-h">
        <div className="panel-head">
          <h3 id="int-h">Intentions</h3>
          <span className="small">
            {settings.intentions.length} of {MAX_INTENTIONS}
          </span>
        </div>
        <p className="body">
          What do you want more of? Videos that match get priority, and each day one intention is
          searched in rotation to find new videos beyond your channels.
        </p>
        {search && (
          <p className="small">
            Today&apos;s search: &ldquo;{search.query}&rdquo;
          </p>
        )}
        {settings.intentions.map((i) => (
          <div key={i.id} className="row-item">
            <span className="grow">{i.text}</span>
            <CategorySelect
              id={`int-${i.id}`}
              label={`Category for ${i.text}`}
              value={i.category}
              onChange={(category) =>
                update((s) => ({
                  ...s,
                  intentions: s.intentions.map((x) => (x.id === i.id ? { ...x, category } : x)),
                }))
              }
            />
            <button
              type="button"
              className="btn"
              aria-label={`Remove ${i.text}`}
              onClick={() =>
                update((s) => ({ ...s, intentions: s.intentions.filter((x) => x.id !== i.id) }))
              }
            >
              Remove
            </button>
          </div>
        ))}
        {settings.intentions.length < MAX_INTENTIONS && (
          <form className="form-row" onSubmit={addIntention}>
            <label htmlFor="new-intention" className="sr-only">
              New intention
            </label>
            <input
              id="new-intention"
              className="input"
              placeholder="e.g. Understand how the brain learns"
              value={intentText}
              maxLength={100}
              onChange={(e) => setIntentText(e.target.value)}
            />
            <CategorySelect
              id="new-intention-cat"
              label="Category for new intention"
              value={intentCat}
              onChange={setIntentCat}
            />
            <button type="submit" className="btn btn-primary" disabled={!intentText.trim()}>
              Add
            </button>
          </form>
        )}
      </section>

      <section className="panel" aria-labelledby="ch-h">
        <h3 id="ch-h">Channels</h3>
        <p className="body">
          Channels you trust. Tag each one so the mix knows how it fits your balance.
        </p>
        {settings.channels.map((c) => (
          <div key={c.id} className="row-item">
            {c.thumbnail && (
              <Image src={c.thumbnail} alt="" width={36} height={36} className="avatar" />
            )}
            <span className="grow">{c.title}</span>
            <CategorySelect
              id={`ch-${c.id}`}
              label={`Category for ${c.title}`}
              value={c.category}
              onChange={(category) =>
                update((s) => ({
                  ...s,
                  channels: s.channels.map((x) => (x.id === c.id ? { ...x, category } : x)),
                }))
              }
            />
            <button
              type="button"
              className="btn"
              aria-label={`Remove ${c.title}`}
              onClick={() =>
                update((s) => ({ ...s, channels: s.channels.filter((x) => x.id !== c.id) }))
              }
            >
              Remove
            </button>
          </div>
        ))}
        <form className="form-row" onSubmit={addChannel}>
          <label htmlFor="new-channel" className="sr-only">
            Channel handle or URL
          </label>
          <input
            id="new-channel"
            className="input"
            placeholder="@handle or youtube.com/@channel"
            value={channelQ}
            onChange={(e) => setChannelQ(e.target.value)}
          />
          <CategorySelect
            id="new-channel-cat"
            label="Category for new channel"
            value={channelCat}
            onChange={setChannelCat}
          />
          <button type="submit" className="btn btn-primary" disabled={adding || !channelQ.trim()}>
            {adding ? "Finding…" : "Add"}
          </button>
        </form>
        {channelError?.code === "missing_key" ? (
          <KeyMissing />
        ) : (
          channelError && (
            <p className="error" role="alert">
              {channelError.message}
            </p>
          )
        )}
      </section>

      <section className="panel" aria-labelledby="disc-h">
        <div className="toggle-row">
          <h3 id="disc-h">Something new each day</h3>
          <button
            type="button"
            className="btn"
            aria-pressed={settings.discovery}
            onClick={() => update((s) => ({ ...s, discovery: !s.discovery }))}
          >
            {settings.discovery ? "On" : "Off"}
          </button>
        </div>
        <p className="body">
          One or two videos a day from channels you don&apos;t follow yet: ones your channels
          recommend, or found by today&apos;s search. Keep a channel you found worth it, and two
          &ldquo;Not worth it&rdquo; answers mute it.
        </p>
        {settings.discovery && (
          <p className="small">
            Right now: about {share}% of your budget. This grows when discoveries are worth it and
            shrinks when they aren&apos;t.
          </p>
        )}
        {settings.mutedChannels.length > 0 && (
          <>
            <h4 style={{ margin: "6px 0 0", fontSize: 15, fontWeight: 600 }}>Muted channels</h4>
            {settings.mutedChannels.map((m) => (
              <div key={m.id} className="row-item">
                <span className="grow">{m.title}</span>
                <button
                  type="button"
                  className="btn"
                  aria-label={`Unmute ${m.title}`}
                  onClick={() => unmuteChannel(m.id)}
                >
                  Unmute
                </button>
              </div>
            ))}
          </>
        )}
      </section>

      <div className="actions">
        <button type="button" className="btn btn-primary" onClick={rebuild}>
          Rebuild today&apos;s mix
        </button>
        <span className="small">Videos you&apos;ve already watched or skipped won&apos;t come back.</span>
      </div>
    </main>
  );
}
