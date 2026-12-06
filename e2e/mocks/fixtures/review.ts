import type { components } from '../../../frontend/src/api/schema';
import { mediaFileDetail } from './title';

/**
 * Typed factories for the cue review editor (03-ui.md §5.6). Invented dialogue for the invented
 * film of the title fixtures (D18): French hybrid cues where the subtitle had typos the translator
 * fixed (lesson 4), Whisper mishearings, many-to-one glosses (lesson 6); a Mandarin set (unspaced
 * tokens with pinyin) and an Arabic set (right to left, transliterated).
 */
type Schemas = components['schemas'];
export type CueResource = Schemas['CueResource'];
export type CueSetResource = Schemas['CueSetResource'];
export type OutputStyle = Schemas['OutputStyleSettings'];

export const CUE_SET_ID = 12;
export const ZH_CUE_SET_ID = 13;
export const AR_CUE_SET_ID = 14;
const LANGUAGE_OF: Record<number, string> = { [CUE_SET_ID]: 'fr', [ZH_CUE_SET_ID]: 'zh', [AR_CUE_SET_ID]: 'ar' };

/** The languages the editor looks up (script and direction), as GET /languages serves them. */
export const REVIEW_LANGUAGES = [
  { code: 'en', name: 'English', nativeName: 'English', iso639_2b: 'eng', iso639_3: 'eng', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'fr', name: 'French', nativeName: 'français', iso639_2b: 'fre', iso639_3: 'fra', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'zh', name: 'Chinese', nativeName: '中文', iso639_2b: 'chi', iso639_3: 'zho', script: 'Han', rtl: false, needsTransliteration: true },
  { code: 'ar', name: 'Arabic', nativeName: 'العربية', iso639_2b: 'ara', iso639_3: 'ara', script: 'Arabic', rtl: true, needsTransliteration: true },
];

const cue = (index: number, startMs: number, endMs: number, fields: Partial<CueResource> & Pick<CueResource, 'tokens' | 'lit' | 'natural'>): CueResource => ({
  index,
  startMs,
  endMs,
  source: fields.tokens.join(' '),
  translit: null,
  notes: [],
  confidence: null,
  flags: [],
  originalText: null,
  whisperText: null,
  cueSetId: CUE_SET_ID,
  edited: false,
  ...fields,
});

/** Every cue of the set the mocks serve: flagged ones and two that passed every check. */
export function reviewCues(): CueResource[] {
  return [
    cue(3, 12_480, 14_920, {
      tokens: ['Bonjour', 'Mireille', ',', 'bien', 'dormi', '?'],
      lit: [['hello', 0], ['Mireille', 1], ['well', 3], ['slept', 4]],
      natural: 'Morning, Mireille, sleep well?',
      confidence: 0.96,
      originalText: 'Bonjour Mireille , bien dormi ?',
      whisperText: 'Bonjour Mireille, bien dormi ?',
    }),
    cue(14, 61_250, 63_900, {
      tokens: ['Tu', 'viens', 'avec', 'nous', 'ce', 'soir', '?'],
      lit: [['you', 0], ['come', 1], ['with', 2], ['us', 3], ['this', 4], ['evening', 5]],
      natural: 'Are you coming with us tonight?',
      confidence: 0.38,
      flags: ['low_confidence'],
      originalText: 'Tu viens avec nous ce soir ?',
      whisperText: 'Tu viens avec nous se soir',
    }),
    cue(37, 158_040, 161_310, {
      tokens: ['Je', 'sais', 'pas', 'où', 'il', 'est', 'passé'],
      lit: [['I', 0], ['know', 1], ['not', 2], ['where', 3], ['he', 4], ['has', 5], ['gone', 6]],
      natural: "I don't know where he went",
      notes: ['"ou" corrected to "où"', '"passer" corrected to "passé"'],
      confidence: 0.71,
      flags: ['source_fixed'],
      originalText: 'Je sais pas ou il est passer',
      whisperText: 'Je sais pas où il est passé',
    }),
    cue(52, 214_600, 217_050, {
      tokens: ["C'est", 'pas', 'grave', ',', 'on', 'prendra', 'le', 'train'],
      lit: [['it-is', 0], ['not', 1], ['serious', 2], ['we', 4], ['will-take', 5], ['the', 6], ['train', 7]],
      natural: "Never mind, we'll take the train",
      confidence: 0.22,
      flags: ['contamination_suspect', 'low_confidence'],
      originalText: "C'est pas grave , on prendra le train",
      whisperText: "C'est pas grave, on prend le train de",
    }),
    cue(88, 402_110, 405_480, {
      tokens: ['Ne', 'lui', 'dis', 'rien', 'pour', 'la', 'fête'],
      lit: [["don't", 0], ['tell', 2], ['him', 1], ['anything', 3], ['about', 4], ['the', 5], ['party', 6]],
      natural: "Don't tell him anything about the party",
      notes: ['"fete" corrected to "fête"'],
      confidence: 0.64,
      flags: ['source_fixed'],
      originalText: 'Ne lui dis rien pour la fete',
      whisperText: 'Ne lui dis rien pour la fête',
      edited: true,
    }),
    cue(131, 611_900, 613_700, {
      tokens: ['Allez', ',', 'on', 'y', 'va', '!'],
      lit: [['come-on', 0], ['we', 2], ['there', 3], ['go', 4]],
      natural: "Come on, let's go!",
      confidence: 0.97,
      originalText: 'Allez , on y va !',
      whisperText: 'Allez, on y va !',
    }),
    cue(204, 955_320, 957_840, {
      tokens: ['Elle', 'a', 'raté', 'le', 'dernier', 'bus'],
      lit: [['she', 0], ['has', 1], ['missed', 2], ['the', 3], ['last', 4], ['bus', 5]],
      natural: 'She missed the last bus',
      confidence: 0.31,
      flags: ['low_confidence'],
      originalText: null,
      whisperText: 'Elle a raté le dernier bus',
    }),
  ];
}

/** Mandarin cues: tokens are edited directly (unspaced script), pinyin under each token. */
export function mandarinCues(): CueResource[] {
  return [
    cue(5, 20_100, 22_400, {
      cueSetId: ZH_CUE_SET_ID,
      source: '你今天去哪儿？',
      tokens: ['你', '今天', '去', '哪儿', '？'],
      translit: ['nǐ', 'jīntiān', 'qù', 'nǎr', ''],
      lit: [['you', 0], ['today', 1], ['go', 2], ['where', 3]],
      natural: 'Where are you off to today?',
      confidence: 0.44,
      flags: ['low_confidence'],
      originalText: '你今天去哪儿？',
      whisperText: '你今天去那儿',
    }),
    cue(9, 47_800, 50_950, {
      cueSetId: ZH_CUE_SET_ID,
      source: '我们明天在车站见',
      tokens: ['我们', '明天', '在', '车站', '见'],
      translit: ['wǒmen', 'míngtiān', 'zài', 'chēzhàn', 'jiàn'],
      lit: [['we', 0], ['tomorrow', 1], ['at', 2], ['station', 3], ['meet', 4]],
      natural: 'See you at the station tomorrow',
      confidence: 0.81,
      flags: ['translit_mismatch'],
      originalText: '我们明天在车站见',
      whisperText: '我们明天在车站见',
    }),
  ];
}

/** Arabic cues: a right-to-left chip row with transliteration inputs. */
export function arabicCues(): CueResource[] {
  return [
    cue(6, 30_200, 32_050, {
      cueSetId: AR_CUE_SET_ID,
      tokens: ['هل', 'أنت', 'جاهز', '؟'],
      translit: ['hal', 'anta', 'jāhiz', ''],
      lit: [['question', 0], ['you', 1], ['ready', 2]],
      natural: 'Are you ready?',
      confidence: 0.52,
      flags: ['low_confidence'],
      originalText: 'هل أنت جاهز ؟',
      whisperText: 'هل انت جاهز',
    }),
    cue(11, 71_400, 74_600, {
      cueSetId: AR_CUE_SET_ID,
      tokens: ['سنذهب', 'إلى', 'السوق', 'غدا'],
      translit: ['sanadhhab', 'ilā', 'as-sūq', 'ghadan'],
      lit: [['we-will-go', 0], ['to', 1], ['the-market', 2], ['tomorrow', 3]],
      natural: "We'll go to the market tomorrow",
      notes: ['"السوك" corrected to "السوق"'],
      confidence: 0.69,
      flags: ['source_fixed'],
      originalText: 'سنذهب إلى السوك غدا',
      whisperText: 'سنذهب إلى السوق غدا',
    }),
  ];
}

const REVIEW_FLAGS = new Set(['low_confidence', 'contamination_suspect', 'translit_mismatch', 'source_fixed']);
export const isFlagged = (c: CueResource) => (c.flags ?? []).some((f) => REVIEW_FLAGS.has(f));

export function reviewCueSet(id: number, cues: CueResource[]): CueSetResource {
  return {
    id,
    videoPath: mediaFileDetail().file.path,
    language: LANGUAGE_OF[id],
    jobId: 77,
    sourceKind: 'hybrid',
    sourceDetail: {},
    cueCount: 1398,
    flaggedCount: cues.filter(isFlagged).length,
    editedCount: cues.filter((c) => c.edited).length,
    isCurrent: true,
    createdAt: '2026-01-12T10:00:00Z',
    // One cue was edited after the last render: the outputs are out of date.
    editedAt: '2026-01-15T11:40:00Z',
    renderedAt: '2026-01-12T10:00:00Z',
  };
}

/** The default Parlarr palette (output_style.DEFAULT_PALETTE). */
export const OUTPUT_STYLE: Pick<OutputStyle, 'palette' | 'naturalColor' | 'glossItalic' | 'sourceBold' | 'spaceUnspacedScripts' | 'layout'> = {
  layout: 'inline',
  palette: ['#7D91E4', '#D78205', '#00B1F9', '#FE632A', '#B975FF', '#1DAD00', '#FF4BC1', '#55FF00'],
  naturalColor: '#FFFFFF',
  glossItalic: true,
  sourceBold: true,
  spaceUnspacedScripts: true,
};
