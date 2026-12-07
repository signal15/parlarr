import { readFileSync } from 'node:fs';
import path from 'node:path';
import type { UiSettings } from '../../../frontend/src/api/shell-types';
import { errorReply, type HandlerSet, type MockReply } from '../api';
import { shellState } from '../base';
import { MOCK_LANGUAGES, settingsState, storeMasked } from '../fixtures/settings';
import { modelList } from '../../../frontend/src/features/settings/fixtures/models';

type Values = Record<string, unknown>;

/** Style presets and fonts as `GET /style/palettes` and `GET /style/fonts` answer (PR-21). */
export const PALETTES = [{ id: 'parlarr', name: 'Parlarr (colour-blind safe)', colors: ['#7D91E4', '#D78205', '#00B1F9', '#FE632A', '#B975FF', '#1DAD00', '#FF4BC1', '#55FF00'], colorblindSafe: true }];
export const FONTS = [
  { family: 'Noto Naskh Arabic', scripts: ['Arabic'], file: 'NotoNaskhArabic-Regular.ttf', available: true },
  { family: 'Noto Sans', scripts: ['Latin', 'Cyrillic', 'Greek'], file: 'NotoSans-Regular.ttf', available: true },
  { family: 'Noto Sans CJK JP', scripts: ['Han', 'Hiragana', 'Katakana', 'Hangul'], file: 'NotoSansCJK-Regular.ttc', available: true },
  { family: 'Noto Sans Hebrew', scripts: ['Hebrew'], file: 'NotoSansHebrew-Regular.ttf', available: true },
  { family: 'Noto Sans Thai', scripts: [], file: null, available: false },
];
/** Real libass renders of the invented French sample cue (renderer/preview.py), 960 px wide. */
const previewPng = (name: 'inline' | 'column' | 'video') => readFileSync(path.join(__dirname, '..', 'fixtures', 'style-preview', `${name}.png`));

const FOLDERS: Record<string, string[]> = {
  '': ['/media', '/config', '/data'],
  '/media': ['/media/movies', '/media/tv', '/media/tv-kids'],
  '/data': ['/data/tv', '/data/downloads'],
};

/**
 * Settings pages (03-ui.md §5.11): schema, sections, Test, languages, transliteration schemes,
 * filesystem, credentials and API key. List it before `base`, whose empty schema it overrides.
 * States: `empty` = a schema without sections, `error` = the schema fails, `loading` = it never
 * answers.
 */
export const settings: HandlerSet = (context) => {
  const s = () => settingsState(context);
  const shell = () => shellState(context, context.theme);
  const section = (name: string): Values | undefined => (name === 'ui' ? (shell().ui as unknown as Values) : s().values[name]);
  return [
    {
      method: 'GET',
      path: '/api/v1/settings/schema',
      reply: (): MockReply => {
        if (context.state === 'error') return errorReply();
        if (context.state === 'loading') return 'never';
        return { body: context.state === 'empty' ? { ...s().schema, sections: [] } : s().schema };
      },
    },
    {
      method: 'GET',
      path: '/api/v1/settings/:section',
      reply: ({ params }) => {
        const value = section(params.section);
        return value ? { body: value } : errorReply(404, 'not_found', `Unknown settings section '${params.section}'`);
      },
    },
    {
      method: 'PUT',
      path: '/api/v1/settings/:section',
      reply: ({ params, body }) => {
        const name = params.section;
        const reject = s().reject;
        if (reject && reject.section === name) {
          s().reject = null;
          return { status: 422, body: { code: 'validation_error', message: 'Request validation failed', details: reject.details, requestId: 'e2e-422' } };
        }
        s().puts.push({ section: name, body: body as Values });
        const stored = storeMasked(body as Values, section(name));
        if (name === 'ui') shell().ui = stored as unknown as UiSettings;
        else s().values[name] = stored;
        return { body: stored };
      },
    },
    {
      method: 'POST',
      path: '/api/v1/settings/:section/test',
      reply: ({ params, body }) => {
        s().tests.push({ section: params.section, body: body as Values });
        const result = s().testResult[params.section];
        return result ? { body: result } : errorReply(404, 'not_found', `settings section '${params.section}' has no test`);
      },
    },
    {
      method: 'POST',
      path: '/api/v1/settings/translation/models',
      // The model pickers' list (invented IDs): newest first, one deprecated, one retired.
      reply: ({ url }) => ({ body: modelList(url.searchParams.get('provider') ?? 'anthropic') }),
    },
    { method: 'GET', path: '/api/v1/languages', reply: () => ({ body: MOCK_LANGUAGES }) },
    {
      method: 'GET',
      path: '/api/v1/transliteration/schemes',
      reply: () => (s().schemes ? { body: s().schemes } : errorReply(404, 'not_found', 'Not Found')),
    },
    {
      method: 'POST',
      path: '/api/v1/transliteration/preview',
      // PR-23: the Transliteration tab's Japanese sample in Hepburn; other text word by word.
      reply: ({ body }) => {
        const text = String((body as Values).text ?? '');
        if (text === 'こんにちは、駅はどこですか？') {
          return { body: { tokens: ['こんにちは', '、', '駅', 'は', 'どこ', 'です', 'か', '？'], translit: ['konnichiwa', ',', 'eki', 'wa', 'doko', 'desu', 'ka', '?'] } };
        }
        const tokens = text.split(/\s+/).filter(Boolean);
        return { body: { tokens, translit: tokens } };
      },
    },
    {
      method: 'GET',
      path: '/api/v1/filesystem',
      reply: ({ url }) => {
        const path = url.searchParams.get('path') ?? '';
        const children = FOLDERS[path] ?? [];
        const parent = path ? path.slice(0, path.lastIndexOf('/')) : null;
        return {
          body: {
            path: path || null,
            parent,
            entries: children.map((child) => ({ name: child.slice(child.lastIndexOf('/') + 1), path: child, type: 'directory', size: null })),
          },
        };
      },
    },
    {
      method: 'PUT',
      path: '/api/v1/auth/credentials',
      reply: ({ body }) =>
        (body as Values).currentPassword === 'wrong-password' ? errorReply(403, 'forbidden', 'The current password is incorrect') : { status: 204 },
    },
    { method: 'POST', path: '/api/v1/auth/apikey/regenerate', reply: () => ({ body: { apiKey: 'fedcba9876543210fedcba9876543210' } }) },
    { method: 'POST', path: '/api/v1/system/restart', reply: () => ({ status: 202 }) },
    { method: 'GET', path: '/api/v1/style/palettes', reply: () => ({ body: PALETTES }) },
    { method: 'GET', path: '/api/v1/style/fonts', reply: () => ({ body: FONTS }) },
    {
      method: 'POST',
      path: '/api/v1/style/preview',
      reply: ({ body }): MockReply => {
        const request = body as { layout?: string; videoPath?: string | null };
        if (request.videoPath) return { body: previewPng('video'), headers: { 'content-type': 'image/png', 'x-video-duration-ms': '6312000' } };
        return { body: previewPng(request.layout === 'column' ? 'column' : 'inline'), headers: { 'content-type': 'image/png' } };
      },
    },
  ];
};
