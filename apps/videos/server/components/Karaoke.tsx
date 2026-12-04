"use client";

/**
 * Karaoke captions over the video: the line being said, with each word lit
 * as it's spoken and the next line faintly below. Speakers get their own
 * colours; click a word to jump to it. Ported from the youtube-wps-speed
 * extension.
 */
import { useEffect, useRef, useState } from "react";
import { getSettings, saveSettings, useSettings } from "@/lib/store";
import { lineIndexAt, type Line } from "@/lib/transcript";
import type { PacePlayer } from "./Pace";

const GAP = 1.0; // keep a line up this long after it ends
const LEAD = 3.0; // show the next line this far ahead
const PLAYING = 1;
const SPEAKER_COLORS = ["#ffd84a", "#5ad1ff", "#ff7ab6", "#7be08a", "#ffa24a", "#b79bff"];

export const useKaraokeOn = () => useSettings().karaoke ?? true;
export function toggleKaraoke() {
  const s = getSettings();
  saveSettings({ ...s, karaoke: !(s.karaoke ?? true) });
}

interface View {
  cur: number;
  next: number;
  sung: number;
}

function LineText({
  line,
  className,
  sung,
  onSeek,
}: {
  line: Line;
  className: string;
  sung?: number;
  onSeek: (t: number) => void;
}) {
  return (
    <span className={className}>
      {line.words.map((word, k) => (
        <span key={k}>
          {k > 0 && " "}
          <span
            className="kw"
            data-state={sung === undefined ? undefined : k < sung - 1 ? "sung" : k === sung - 1 ? "now" : undefined}
            style={{ "--c": SPEAKER_COLORS[word.s % SPEAKER_COLORS.length] } as React.CSSProperties}
            onClick={() => onSeek(word.t)}
          >
            {word.w}
          </span>
        </span>
      ))}
    </span>
  );
}

export default function Karaoke({
  lines,
  player,
}: {
  lines: Line[];
  player: React.RefObject<PacePlayer | null>;
}) {
  const [view, setView] = useState<View>({ cur: -1, next: -1, sung: 0 });
  const last = useRef(view);

  useEffect(() => {
    // The embedded player reports its time a few times a second; in between,
    // carry it forward at the playback speed so words light up smoothly.
    let reading = -1;
    let readAt = 0;
    let frame = 0;
    const loop = () => {
      frame = requestAnimationFrame(loop);
      const p = player.current;
      if (!p?.getCurrentTime) return;
      const now = performance.now();
      const reported = p.getCurrentTime();
      if (reported !== reading) {
        reading = reported;
        readAt = now;
      }
      const playing = p.getPlayerState() === PLAYING;
      const t = playing ? reading + (Math.min(1000, now - readAt) / 1000) * (p.getPlaybackRate?.() ?? 1) : reading;

      const i = lineIndexAt(lines, t);
      const cur = i >= 0 && t <= lines[i].end + GAP ? i : -1;
      const n = (cur >= 0 ? cur : i) + 1;
      const next = n < lines.length && lines[n].start - t <= LEAD ? n : -1;
      let sung = 0;
      if (cur >= 0) while (sung < lines[cur].words.length && lines[cur].words[sung].t <= t) sung++;
      const v = last.current;
      if (v.cur !== cur || v.next !== next || v.sung !== sung) {
        last.current = { cur, next, sung };
        setView(last.current);
      }
    };
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, [lines, player]);

  const seek = (t: number) => player.current?.seekTo(Math.max(0, t - 0.05), true);
  const cur = lines[view.cur];
  const next = lines[view.next];
  if (!cur && !next) return null;
  return (
    <div className="karaoke" aria-hidden="true">
      {cur && (
        <span className="k-row">
          <LineText line={cur} className="k-line" sung={view.sung} onSeek={seek} />
        </span>
      )}
      {next && (
        <span className="k-row">
          <LineText line={next} className="k-line k-next" onSeek={seek} />
        </span>
      )}
    </div>
  );
}
