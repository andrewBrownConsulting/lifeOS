"use client";

/**
 * Pace on the watch page: drives the player's speed from the captions so
 * speech reaches you at the pace you chose (see lib/pace.ts), and the
 * control for choosing it.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import type { Captions } from "@/lib/captions-client";
import {
  approxWpm,
  averagePace,
  chooseRate,
  DEFAULT_PACE,
  PACE_PRESETS,
  paceAt,
  rateFor,
  syllableTimes,
  type PaceSettings,
} from "@/lib/pace";
import { getSettings, saveSettings, useSettings } from "@/lib/store";

export interface PacePlayer {
  getCurrentTime(): number;
  getDuration(): number;
  getPlayerState(): number;
  getPlaybackRate(): number;
  setPlaybackRate(rate: number): void;
  getAvailablePlaybackRates(): number[];
  seekTo(seconds: number, allowSeekAhead: boolean): void;
}

export type PaceStatus =
  | { kind: "off" }
  | { kind: "loading" }
  | { kind: "none" } // no captions to measure from
  | { kind: "blocked" } // YouTube refused the captions for now
  | { kind: "manual" } // you changed the speed yourself
  | { kind: "running"; rate: number; speaker: number; capped: boolean };

const PLAYING = 1;
const TICK_MS = 1000;

export const usePaceSettings = (): PaceSettings => ({ ...DEFAULT_PACE, ...useSettings().pace });
const savePace = (patch: Partial<PaceSettings>) => {
  const s = getSettings();
  saveSettings({ ...s, pace: { ...DEFAULT_PACE, ...s.pace, ...patch } });
};

export function usePace(
  videoId: string,
  player: React.RefObject<PacePlayer | null>,
  captions: Captions | undefined,
): PaceStatus {
  const pace = usePaceSettings();
  // What the running loop last saw, for this video.
  const [live, setLive] = useState<{ id: string; status: PaceStatus } | null>(null);
  const applied = useRef<number | null>(null);
  const manual = useRef(false);
  const settings = useRef(pace);
  useEffect(() => {
    settings.current = pace;
  });
  const times = useMemo(
    () => (captions?.kind === "ready" ? syllableTimes(captions.lines) : null),
    [captions],
  );

  // A new video starts fresh.
  useEffect(() => {
    applied.current = null;
    manual.current = false;
  }, [videoId]);

  const usable = !!times && times.length >= 20;

  useEffect(() => {
    const p = () => player.current;
    if (!pace.on) {
      // Hand the speed back.
      if (applied.current !== null && p()?.getPlaybackRate) p()!.setPlaybackRate(1);
      applied.current = null;
      manual.current = false;
      return;
    }
    if (!usable || !times) return;
    const average = averagePace(times);
    const tick = () => {
      const pl = p();
      if (!pl?.getPlaybackRate || pl.getPlayerState() !== PLAYING) return;
      const current = pl.getPlaybackRate();
      // You picked a speed in the player's own menu: leave it alone for this video.
      if (manual.current || (applied.current !== null && Math.abs(current - applied.current) > 0.01)) {
        manual.current = true;
        return setLive({ id: videoId, status: { kind: "manual" } });
      }
      const s = settings.current;
      const speaker = s.mode === "constant" ? average : paceAt(times, pl.getCurrentTime(), pl.getDuration());
      const { rate, capped } = rateFor(speaker, s);
      const next = chooseRate(rate, current, pl.getAvailablePlaybackRates());
      if (next !== current) pl.setPlaybackRate(next);
      applied.current = next;
      setLive({ id: videoId, status: { kind: "running", rate: next, speaker, capped } });
    };
    const id = window.setInterval(tick, TICK_MS);
    return () => window.clearInterval(id);
  }, [pace.on, times, usable, player, videoId]);

  if (!pace.on) return { kind: "off" };
  if (!captions) return { kind: "loading" };
  if (captions.kind !== "ready" || !usable) return { kind: captions.kind === "blocked" ? "blocked" : "none" };
  return live?.id === videoId ? live.status : { kind: "loading" };
}

function statusLine(status: PaceStatus, target: number): string {
  switch (status.kind) {
    case "off":
      return "Off: videos play at the speed you set in the player.";
    case "loading":
      return "Reading the captions…";
    case "none":
      return "This video has no captions, so its pace can't be measured. Playing at normal speed.";
    case "blocked":
      return "YouTube isn't handing out captions right now. Playing at normal speed; try again later.";
    case "manual":
      return "You set the speed in the player, so Pace is leaving this video alone.";
    case "running": {
      if (status.speaker === 0) return `No speech here: playing at ${status.rate}×.`;
      const heard = Math.min(status.speaker * status.rate, Math.max(target, status.speaker));
      return `Speaker ${status.speaker.toFixed(1)} syl/s · you hear ${heard.toFixed(1)} at ${status.rate}×${
        status.capped ? " (top speed)" : ""
      }`;
    }
  }
}

/** The Pace button and its panel. */
export function PaceControl({ status }: { status: PaceStatus }) {
  const pace = usePaceSettings();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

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

  const label = !pace.on
    ? "Pace off"
    : status.kind === "running"
      ? `Pace · ${status.rate}×`
      : "Pace";

  return (
    <div className="menu-wrap" ref={ref}>
      <button
        type="button"
        className="btn"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((o) => !o)}
        title="Play at the speaking pace you choose"
      >
        {label}
      </button>
      {open && (
        <div className="menu pace-panel" role="dialog" aria-label="Pace">
          <label className="pace-row">
            <span>
              <strong>Pace</strong>
              <span className="small"> sets the speed from how fast they talk</span>
            </span>
            <input type="checkbox" checked={pace.on} onChange={(e) => savePace({ on: e.target.checked })} />
          </label>

          <fieldset className="pace-field" disabled={!pace.on}>
            <legend>
              Hear about {pace.targetSps.toFixed(1)} syllables a second{" "}
              <span className="small">(≈ {approxWpm(pace.targetSps)} words a minute)</span>
            </legend>
            <input
              type="range"
              min={3}
              max={8}
              step={0.1}
              value={pace.targetSps}
              onChange={(e) => savePace({ targetSps: Number(e.target.value) })}
              aria-label="Target pace in syllables per second"
            />
            <div className="pace-presets">
              {PACE_PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  className="chip"
                  aria-pressed={Math.abs(pace.targetSps - p.sps) < 0.05}
                  onClick={() => savePace({ targetSps: p.sps })}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </fieldset>

          <fieldset className="pace-field" disabled={!pace.on}>
            <legend>Follow</legend>
            <label className="pace-radio">
              <input
                type="radio"
                name="pace-mode"
                checked={pace.mode === "dynamic"}
                onChange={() => savePace({ mode: "dynamic" })}
              />
              The speaker, moment to moment
            </label>
            <label className="pace-radio">
              <input
                type="radio"
                name="pace-mode"
                checked={pace.mode === "constant"}
                onChange={() => savePace({ mode: "constant" })}
              />
              The video&apos;s average (one steady speed)
            </label>
          </fieldset>

          <label className="pace-row">
            <span>Top speed</span>
            <select
              className="select-sm"
              value={pace.maxRate}
              disabled={!pace.on}
              onChange={(e) => savePace({ maxRate: Number(e.target.value) })}
            >
              {[1.25, 1.5, 1.75, 2].map((r) => (
                <option key={r} value={r}>
                  {r}×
                </option>
              ))}
            </select>
          </label>

          <p className="small pace-status" role="status">
            {statusLine(status, pace.targetSps)}
          </p>
        </div>
      )}
    </div>
  );
}
