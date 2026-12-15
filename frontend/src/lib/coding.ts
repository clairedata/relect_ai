/** Helpers for coded open questions (precoded, and "Autre, précisez" with its closed list). */

export interface CodingOption {
  id: number;
  caption: string;
}

const normalize = (value: string) =>
  value
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/<[^>]+>/g, " ")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();

/** True for the "Autre" modality itself (Autre, Autres, Autre (précisez)…). */
export const isAutreCaption = (caption: string) => /^autres?\b/.test(normalize(caption));

const STOP_WORDS = new Set(["le", "la", "les", "l", "un", "une", "des", "de", "du", "d", "au", "aux", "a", "en", "et"]);

const meaningfulWords = (value: string) =>
  normalize(value)
    .split(" ")
    .filter((w) => w.length > 1 && !STOP_WORDS.has(w));

/**
 * Modalities of the closed list that the typed "Autre" text seems to name, best match first.
 * Simple text comparison (no AI): the caption's significant words all appear in the text, or the
 * text is the caption. The "Autre" modality itself is never suggested.
 */
export function suggestModalities(text: string, options: CodingOption[]): CodingOption[] {
  const typed = ` ${normalize(text)} `;
  const typedWords = new Set(meaningfulWords(text));
  if (typedWords.size === 0) return [];
  const scored: { option: CodingOption; score: number }[] = [];
  for (const option of options) {
    if (isAutreCaption(option.caption)) continue;
    const caption = normalize(option.caption);
    const words = meaningfulWords(option.caption);
    if (!caption || words.length === 0) continue;
    let score = 0;
    if (typed.trim() === caption) score = 3;
    else if (typed.includes(` ${caption} `)) score = 2;
    else if (words.every((w) => typedWords.has(w))) score = 1;
    if (score > 0) scored.push({ option, score: score * 100 + caption.length });
  }
  return scored.sort((a, b) => b.score - a.score).map((s) => s.option);
}
