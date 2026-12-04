import { describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));
const { parseCues } = await import("./captions");
const { buildLines } = await import("./transcript");

describe("parseCues", () => {
  it("reads hand-written lines", () => {
    const xml = `<?xml version="1.0" encoding="utf-8" ?><timedtext format="3"><body>
<p t="4220" d="1180">Hello &amp; welcome</p>
<p t="6060" d="760">&gt;&gt; It&#39;s me</p></body></timedtext>`;
    expect(parseCues(xml)).toEqual([
      { t: 4.22, d: 1.18, text: "Hello & welcome" },
      { t: 6.06, d: 0.76, text: ">> It's me" },
    ]);
  });

  it("keeps per-word timing from auto captions", () => {
    const xml = `<timedtext format="3"><body>
<p t="1000" d="3000" w="1"><s ac="0">so</s><s t="400" ac="0"> today</s><s t="900" ac="0"> we</s></p>
<p t="2500" d="1500" w="1" a="1">
</p></body></timedtext>`;
    const cues = parseCues(xml);
    expect(cues).toHaveLength(1);
    expect(cues[0].w).toEqual([
      { o: 0, text: "so" },
      { o: 0.4, text: "today" },
      { o: 0.9, text: "we" },
    ]);
    expect(buildLines(cues)[0].words.map((w) => w.t)).toEqual([1, 1.4, 1.9]);
  });
});
