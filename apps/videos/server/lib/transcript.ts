/**
 * Captions as timed lines of words, shared by Pace (how fast they talk) and
 * the karaoke captions (which word is being said). Ported from the
 * youtube-wps-speed extension.
 */

/** A caption line as YouTube gives it, times in seconds. `w`: per-word pieces (auto captions). */
export interface Cue {
  t: number;
  d: number;
  text: string;
  w?: { o: number; text: string }[];
}

/** A word, when it's said, and who says it (0 and 1 alternate on ">>"; named speakers from 2). */
export interface Word {
  t: number;
  w: string;
  s: number;
}

export interface Line {
  start: number;
  end: number;
  words: Word[];
}

type Token = { w: string; change?: boolean; name?: string };

const NAME = /^[A-Z][A-Z0-9.'-]{1,20}:$/;

/** Words of a caption, without [Music], (laughs) or ♪; ">>", a leading "- " and "NAME:" mark a new speaker. */
function tokenize(text: string, atLineStart: boolean): Token[] {
  const out: Token[] = [];
  let mark: { change?: boolean; name?: string } | null = null;
  const parts = text.replace(/\[[^\]]*\]|\([^)]*\)|♪/g, " ").split(/\s+/).filter(Boolean);
  parts.forEach((tok, i) => {
    if (tok === ">>" || (atLineStart && i === 0 && (tok === "-" || tok === "–"))) {
      mark = { change: true };
    } else if (NAME.test(tok)) {
      mark = { name: tok.slice(0, -1) };
    } else if (/[\p{L}\p{N}]/u.test(tok)) {
      out.push({ w: tok.replace(/^>>/, ""), ...mark });
      mark = null;
    }
  });
  return out;
}

/** Cues → lines of timed words. Words without their own timing are spread evenly across their piece. */
export function buildLines(cues: Cue[]): Line[] {
  const sorted = [...cues].sort((a, b) => a.t - b.t);
  const names = new Map<string, number>();
  let speaker = 0;
  const lines: Line[] = [];

  sorted.forEach((cue, i) => {
    const nextStart = sorted[i + 1]?.t;
    const end = cue.d > 0 ? cue.t + cue.d : nextStart !== undefined ? Math.max(cue.t, nextStart) : cue.t + 2;
    const pieces = cue.w?.length ? cue.w : [{ o: 0, text: cue.text }];
    const words: Word[] = [];
    pieces.forEach((piece, k) => {
      const t0 = cue.t + piece.o;
      const t1 = k + 1 < pieces.length ? cue.t + pieces[k + 1].o : Math.max(end, t0);
      const toks = tokenize(piece.text, k === 0);
      toks.forEach((tok, j) => {
        if (tok.name) {
          const key = tok.name.toUpperCase();
          if (!names.has(key)) names.set(key, 2 + names.size);
          speaker = names.get(key)!;
        } else if (tok.change) {
          speaker = speaker === 0 ? 1 : 0;
        }
        words.push({ t: t0 + ((t1 - t0) * j) / toks.length, w: tok.w, s: speaker });
      });
    });
    if (words.length) lines.push({ start: words[0].t, end: Math.max(end, words[words.length - 1].t), words });
  });
  return lines;
}

/** The last line that has started by t, or -1. */
export function lineIndexAt(lines: Line[], t: number): number {
  let lo = 0;
  let hi = lines.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid].start <= t) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}
