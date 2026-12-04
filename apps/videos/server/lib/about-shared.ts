/** Shared by the server queue and the browser: what a video is, in plain words. */
export interface About {
  title: string;
  summary: string;
  source: "captions" | "description";
  /** Written from the description because YouTube refused the captions; redo later. */
  retry?: boolean;
  /** When it was written (ms). */
  at: number;
}

export const RETRY_AFTER_MS = 3 * 60 * 60 * 1000;

/** Final, unless it was a stopgap from the description that's old enough to redo. */
export const settled = (a: About | undefined, now = Date.now()): a is About =>
  !!a && !(a.retry && now - a.at > RETRY_AFTER_MS);
