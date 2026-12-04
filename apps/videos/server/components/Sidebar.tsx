"use client";

import Link from "next/link";
import { CATEGORY_META } from "@/lib/categories";
import { localDate, weekDates } from "@/lib/dates";
import { CATEGORIES, type Category, type HistoryEntry, type Mix, type Settings } from "@/lib/types";

const DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export default function Sidebar({
  mix,
  history,
  settings,
}: {
  mix: Mix | null;
  history: HistoryEntry[];
  settings: Settings;
}) {
  const today = localDate();

  // Today's balance: planned (from the mix) vs. watched.
  const planned: Record<Category, number> = { ent: 0, int: 0, edu: 0 };
  const watched: Record<Category, number> = { ent: 0, int: 0, edu: 0 };
  const byId = new Map(history.map((h) => [h.videoId, h]));
  for (const item of mix?.items ?? []) {
    const min = Math.round(item.video.durationSec / 60);
    planned[item.category] += min;
    const h = byId.get(item.video.id);
    if (h?.status === "watched") watched[item.category] += Math.min(h.minutes, min);
  }
  const plannedTotal = CATEGORIES.reduce((a, c) => a + planned[c], 0);
  const watchedTotal = CATEGORIES.reduce((a, c) => a + watched[c], 0);

  // This week, minutes per day per category.
  const days = weekDates();
  const week = days.map((date) => {
    const mins: Record<Category, number> = { ent: 0, int: 0, edu: 0 };
    for (const h of history) {
      if (h.date === date && h.status === "watched") mins[h.category] += h.minutes;
    }
    return { date, mins, total: CATEGORIES.reduce((a, c) => a + mins[c], 0) };
  });
  const maxDay = Math.max(60, ...week.map((d) => d.total));
  const weekTotals = CATEGORIES.map((c) => ({
    c,
    min: week.reduce((a, d) => a + d.mins[c], 0),
  }));
  const weekTotal = weekTotals.reduce((a, x) => a + x.min, 0);
  const sorted = [...weekTotals].sort((a, b) => b.min - a.min);
  const weekNote =
    weekTotal < 30
      ? "Your week is just getting started. Mixes aim for an even balance until there's more to go on."
      : `${CATEGORY_META[sorted[0].c].label} has been ${Math.round(
          (sorted[0].min / weekTotal) * 100,
        )}% of your week, so mixes lean toward ${CATEGORY_META[
          sorted[2].c
        ].label.toLowerCase()}.`;

  return (
    <aside className="sidebar">
      <section className="panel" aria-labelledby="balance-h">
        <div className="panel-head">
          <h3 id="balance-h">Today&apos;s balance</h3>
          <span className="small">
            {watchedTotal} of {plannedTotal} min
          </span>
        </div>
        <div
          className="meter"
          role="img"
          aria-label={CATEGORIES.map(
            (c) => `${CATEGORY_META[c].label}: ${watched[c]} of ${planned[c]} minutes watched`,
          ).join(", ")}
        >
          {CATEGORIES.map((c) => (
            <div
              key={c}
              className="meter-seg"
              style={{ flex: `${Math.max(planned[c], 1)} 1 0`, background: CATEGORY_META[c].tint }}
            >
              <div
                className="meter-fill"
                style={{
                  width: `${planned[c] ? Math.round((watched[c] / planned[c]) * 100) : 0}%`,
                  background: CATEGORY_META[c].color,
                }}
              />
            </div>
          ))}
        </div>
        <div className="legend">
          {CATEGORIES.map((c) => (
            <div key={c} className="legend-row">
              <span className="swatch" style={{ background: CATEGORY_META[c].color }} aria-hidden="true" />
              <span className="label">{CATEGORY_META[c].label}</span>
              <span className="value">
                {watched[c]} / {planned[c]} min
              </span>
            </div>
          ))}
        </div>
      </section>

      <section className="panel" aria-labelledby="week-h">
        <h3 id="week-h">This week</h3>
        <div
          className="week"
          role="img"
          aria-label={week
            .map((d, i) => `${DAY_LABELS[i]}: ${d.total} minutes`)
            .join(", ")}
        >
          {week.map((d, i) => (
            <div key={d.date} className="week-day" data-today={d.date === today}>
              <div className="week-stack">
                {d.total === 0 ? (
                  <div style={{ height: 3, background: "var(--line)" }} />
                ) : (
                  (["ent", "int", "edu"] as Category[])
                    .filter((c) => d.mins[c] > 0)
                    .map((c) => (
                      <div
                        key={c}
                        style={{
                          height: Math.max(3, Math.round((d.mins[c] / maxDay) * 110)),
                          background: CATEGORY_META[c].color,
                        }}
                      />
                    ))
                )}
              </div>
              <span>{DAY_LABELS[i]}</span>
            </div>
          ))}
        </div>
        <p className="body">{weekNote}</p>
      </section>

      <section className="panel" aria-labelledby="int-h">
        <h3 id="int-h">Your intentions</h3>
        {settings.intentions.length ? (
          <ul className="chip-list">
            {settings.intentions.map((i) => (
              <li key={i.id}>
                <span
                  className="dot"
                  style={{ background: CATEGORY_META[i.category].color }}
                  aria-hidden="true"
                />
                {i.text}
              </li>
            ))}
          </ul>
        ) : (
          <p className="body">No intentions yet.</p>
        )}
        <Link href="/setup" style={{ fontSize: 14, fontWeight: 600 }}>
          Edit intentions
        </Link>
      </section>
    </aside>
  );
}
