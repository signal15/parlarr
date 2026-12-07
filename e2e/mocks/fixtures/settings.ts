import type { CheckResult, LanguageSchemes, SettingsSchema } from '../../../frontend/src/features/settings/types';
import { lockedUsageSchema, MOCK_LANGUAGES, mockSectionValues, mockSettingsSchema } from '../../../frontend/src/features/settings/fixtures/schema';
import type { MockContext, MockHandle } from '../api';

export { lockedUsageSchema, MOCK_LANGUAGES, mockSectionValues, mockSettingsSchema };

type Values = Record<string, unknown>;

export interface ValidationDetail {
  loc: (string | number)[];
  msg: string;
  type: string;
}

/** What the settings mocks serve and record; specs change it before navigating. */
export interface SettingsState {
  schema: SettingsSchema;
  /** Masked section values as `GET /settings/{section}` returns them (`ui` lives in shellState). */
  values: Record<string, Values>;
  /** Every PUT body, in order. */
  puts: { section: string; body: Values }[];
  /** Every Test body, in order. */
  tests: { section: string; body: Values }[];
  /** Answer of `POST /settings/{section}/test`. */
  testResult: Record<string, CheckResult>;
  /** The next PUT of `section` answers 422 with these details. */
  reject: { section: string; details: ValidationDetail[] } | null;
  /** `GET /transliteration/schemes`; null answers 404 (before PR-22). */
  schemes: LanguageSchemes[] | null;
}

export const SCHEMES: LanguageSchemes[] = [
  {
    language: 'ja',
    name: 'Japanese',
    needsTransliteration: true,
    available: true,
    missingExtra: null,
    defaultScheme: 'Hepburn',
    schemes: [
      { id: 'ja.hepburn', name: 'Hepburn', description: 'Modified Hepburn romanisation', languages: ['ja'] },
      { id: 'ja.kunrei', name: 'Kunrei-shiki', description: 'ISO 3602', languages: ['ja'] },
    ],
  },
];

export function settingsState(target: Pick<MockContext, 'store'> | Pick<MockHandle, 'store'>): SettingsState {
  target.store.settings ??= {
    schema: mockSettingsSchema(),
    values: mockSectionValues(),
    puts: [],
    tests: [],
    testResult: {
      transcription: { ok: true, message: 'Connected to whisper.lan:8080 (whisper.cpp server, model large-v3-turbo).', details: { audioLeavesLocalNetwork: false, latencyMs: 41 } },
      translation: { ok: true, message: 'Anthropic: claude-sonnet-example answered in 0.8 s.', details: {} },
      media_management: { ok: true, message: 'The library root is readable and writable', details: {} },
    },
    reject: null,
    schemes: SCHEMES,
  } satisfies SettingsState;
  return target.store.settings as SettingsState;
}

/**
 * Applies the write-only rules of 01-architecture.md §7 to a PUT body: a typed secret becomes
 * `null` + `<field>Set: true`, `""` clears it, an omitted one keeps the stored flag.
 */
export function storeMasked(body: Values, previous: Values | undefined): Values {
  const out: Values = { ...body };
  const prev = previous ?? {};
  for (const [key, flag] of Object.entries(prev)) {
    if (!key.endsWith('Set') || typeof flag !== 'boolean') continue;
    const field = key.slice(0, -3);
    const sent = body[field];
    out[key] = typeof sent === 'string' ? sent !== '' : flag;
    out[field] = null;
  }
  for (const [key, value] of Object.entries(out)) {
    const before = prev[key];
    if (value && typeof value === 'object' && !Array.isArray(value) && before && typeof before === 'object' && !Array.isArray(before)) {
      out[key] = storeMasked(value as Values, before as Values);
    }
  }
  return out;
}
