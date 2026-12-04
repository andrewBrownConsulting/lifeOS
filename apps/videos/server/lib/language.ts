const LATIN_LANGS = new Set(
  "en es fr de it pt nl sv da no nb fi pl cs sk sl hr ro hu tr id ms vi ca eu gl et lv lt is ga cy af sw tl".split(" "),
);

/**
 * Is this video in the viewer's language? Uses YouTube's language fields;
 * without them, rejects titles mostly in another script.
 */
export function inLanguage(
  v: { title: string; defaultAudioLanguage?: string; defaultLanguage?: string },
  lang: string,
): boolean {
  const declared = (v.defaultAudioLanguage ?? v.defaultLanguage)?.toLowerCase().split("-")[0];
  if (declared && declared !== "zxx" && declared !== "und") return declared === lang;
  if (!LATIN_LANGS.has(lang)) return true;
  const letters = v.title.match(/\p{L}/gu) ?? [];
  const latin = v.title.match(/\p{Script=Latin}/gu) ?? [];
  return letters.length === 0 || latin.length / letters.length >= 0.5;
}
