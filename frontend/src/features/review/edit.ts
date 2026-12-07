import type { components } from '../../api/schema';

type Schemas = components['schemas'];
export type CueResource = Schemas['CueResource'];
export type CueUpdate = Schemas['CueUpdate'];

/** Scripts written without spaces between words (Chinese, Japanese, Thai, Lao, Khmer, Burmese). */
const UNSPACED = new Set(['Han', 'Hiragana', 'Katakana', 'Thai', 'Lao', 'Khmer', 'Myanmar']);
export const isUnspaced = (script: string | undefined) => script !== undefined && UNSPACED.has(script);

/** What one cue card edits. Times stay text until saved, so a half-typed time is not lost. */
export interface Draft {
  /**
   * Spaced scripts: the source text, re-split into tokens on whitespace. Unspaced scripts: the
   * tokens separated by spaces (03-ui.md §5.6), joined without spaces into the source text.
   */
  text: string;
  translit: string[] | null;
  lit: { gloss: string; token: number | null }[];
  natural: string;
  start: string;
  end: string;
}

const pad = (value: number, size = 2) => String(value).padStart(size, '0');

/** `mm:ss.mmm` (`h:mm:ss.mmm` from one hour on), the card header and time inputs format. */
export function formatCueTime(ms: number): string {
  const h = Math.floor(ms / 3_600_000);
  const m = Math.floor((ms % 3_600_000) / 60_000);
  const s = Math.floor((ms % 60_000) / 1000);
  const rest = `${pad(m)}:${pad(s)}.${pad(ms % 1000, 3)}`;
  return h > 0 ? `${h}:${rest}` : rest;
}

/** Inverse of `formatCueTime`; also takes `m:ss`, a comma and fewer digits. null when invalid. */
export function parseCueTime(text: string): number | null {
  const match = /^(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?$/.exec(text.trim());
  if (!match) return null;
  const [, h = '0', m, s, frac = '0'] = match;
  if (Number(m) > 59 || Number(s) > 59) return null;
  return Number(h) * 3_600_000 + Number(m) * 60_000 + Number(s) * 1000 + Number(frac.padEnd(3, '0'));
}

/**
 * `transliterated`: the set's language has a transliteration line. A cue flagged `needs_gloss`
 * whose transliteration the verify stage left out then starts with one empty input per token,
 * so the editor can add it back.
 */
export function draftOf(cue: CueResource, unspaced: boolean, transliterated = false): Draft {
  return {
    text: unspaced ? cue.tokens.join(' ') : cue.source,
    translit: cue.translit ?? (transliterated && cue.flags?.includes('needs_gloss') ? cue.tokens.map(() => '') : null),
    lit: cue.lit.map(([gloss, token]) => ({ gloss, token })),
    natural: cue.natural,
    start: formatCueTime(cue.startMs),
    end: formatCueTime(cue.endMs),
  };
}

const words = (text: string) => text.split(/\s+/).filter(Boolean);

/** The draft's tokens: the stored ones until the text changes (no surprise re-split). */
export function tokensOf(draft: Draft, cue: CueResource, unspaced: boolean): string[] {
  return draft.text === draftOf(cue, unspaced).text ? cue.tokens : words(draft.text);
}

/**
 * The draft after its source (or token) text changes. Transliterations and gloss links follow
 * their token through the re-split (`alignTokens`), not its position: a new token gets an empty
 * transliteration, and a gloss whose token was removed points at none (Save is blocked until the
 * user picks one, lesson 6). Pass the draft from before the run of typing, not the previous
 * keystroke's: half-typed states would chain links onto the wrong token (CueCard `setText`).
 */
export function withText(draft: Draft, text: string, cue: CueResource, unspaced: boolean): Draft {
  const before = tokensOf(draft, cue, unspaced);
  const next = { ...draft, text };
  const after = tokensOf(next, cue, unspaced);
  if (after === before) return next;
  const map = alignTokens(before, after);
  const origin = new Map(map.map((j, i) => [j, i]));
  return {
    ...next,
    translit: draft.translit && after.map((_, j) => draft.translit?.[origin.get(j) ?? -1] ?? ''),
    lit: draft.lit.map((pair) => ({ ...pair, token: pair.token === null ? null : (map[pair.token] ?? null) })),
  };
}

/**
 * The brief §2 rules the server re-checks (lesson 6), keyed like the 422 `loc` paths so client
 * and server messages land on the same field: every gloss points at a token, at least one token,
 * valid times with the end after the start.
 */
export function validate(draft: Draft, tokens: string[]): Record<string, { key: string; params?: Record<string, unknown> }> {
  const errors: Record<string, { key: string; params?: Record<string, unknown> }> = {};
  if (tokens.length === 0) errors.tokens = { key: 'review:errors.noTokens' };
  draft.lit.forEach((pair, i) => {
    if (pair.token === null) errors[`lit.${i}.token`] = { key: 'review:errors.noToken' };
    else if (pair.token >= tokens.length) errors[`lit.${i}.token`] = { key: 'review:errors.missingToken', params: { token: pair.token + 1, count: tokens.length } };
  });
  const start = parseCueTime(draft.start);
  const end = parseCueTime(draft.end);
  if (start === null) errors.startMs = { key: 'review:errors.time' };
  if (end === null) errors.endMs = { key: 'review:errors.time' };
  else if (start !== null && end <= start) errors.endMs = { key: 'review:errors.endBeforeStart' };
  return errors;
}

/** The `PUT` body: the whole edited cue (fields the server merges and re-validates). */
export function toUpdate(draft: Draft, cue: CueResource, unspaced: boolean): CueUpdate {
  const tokens = tokensOf(draft, cue, unspaced);
  const changed = tokens !== cue.tokens;
  return {
    source: !changed ? cue.source : unspaced ? tokens.join('') : draft.text.trim(),
    tokens,
    // One transliteration per token: withText keeps them with their tokens through a re-split.
    // All left blank (an offered line not filled in, or every entry cleared): no transliteration.
    translit: draft.translit?.some((t) => t.trim()) ? tokens.map((_, i) => draft.translit?.[i] ?? '') : null,
    lit: draft.lit.map(({ gloss, token }) => ({ gloss, token: token ?? 0 })),
    natural: draft.natural,
    startMs: parseCueTime(draft.start) ?? cue.startMs,
    endMs: parseCueTime(draft.end) ?? cue.endMs,
  };
}

export type DiffOp = 'same' | 'added' | 'removed';

/**
 * Word diff of `from` → `to` (longest common subsequence; cues are a few words long). `removed`
 * words are in `from` only, `added` words in `to` only. Unspaced scripts diff by character.
 */
export function diffWords(from: string, to: string, unspaced: boolean): { text: string; op: DiffOp }[] {
  const split = (text: string) => (unspaced ? Array.from(text.replace(/\s+/g, '')) : words(text));
  const a = split(from);
  const b = split(to);
  return lcsDiff(a, b).map(([op, i, j]) => ({ text: op === 'added' ? b[j] : a[i], op }));
}

/** `[op, index in a, index in b]` steps of the longest-common-subsequence diff of `a` → `b`. */
function lcsDiff(a: string[], b: string[]): [DiffOp, number, number][] {
  const lcs = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--) lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
  const out: [DiffOp, number, number][] = [];
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) out.push(['same', i++, j++]);
    else if (i < a.length && (j === b.length || lcs[i + 1][j] >= lcs[i][j + 1])) out.push(['removed', i++, j]);
    else out.push(['added', i, j++]);
  }
  return out;
}

/**
 * Where each token of `from` went in `to` (null: removed), by the token LCS. Between two kept
 * tokens, changed tokens pair up in order, so a word edited in place (a typo fixed, a letter being
 * typed) keeps its links; extra tokens on either side are new or removed.
 */
export function alignTokens(from: string[], to: string[]): (number | null)[] {
  const map = new Array<number | null>(from.length).fill(null);
  let removed: number[] = [];
  let added: number[] = [];
  const pair = () => {
    removed.forEach((i, k) => (map[i] = added[k] ?? null));
    removed = [];
    added = [];
  };
  for (const [op, i, j] of lcsDiff(from, to)) {
    if (op === 'same') {
      pair();
      map[i] = j;
    } else if (op === 'removed') removed.push(i);
    else added.push(j);
  }
  pair();
  return map;
}

/** The palette colour of token `index`, as the renderer picks it (`renderer.style.token_color`). */
export const tokenColor = (palette: string[], index: number) => palette[index % palette.length];

/** 1-4 bars for a 0..1 confidence (03-ui.md §5.6 "4-step meter"). */
export const confidenceSteps = (confidence: number) => Math.min(4, Math.max(1, Math.ceil(confidence * 4)));
