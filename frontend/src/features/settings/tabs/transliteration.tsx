import { Alert, Anchor, Badge, Button, Group, Loader, Select, Skeleton, Stack, Switch, Text, TextInput } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconAlertTriangle, IconLanguage, IconRestore } from '@tabler/icons-react';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { api, ApiError, request } from '../../../api/client';
import { keys } from '../../../api/keys';
import type { components } from '../../../api/schema';
import { DataTable, type Column } from '../../../components/DataTable';
import { EmptyState } from '../../../components/EmptyState';
import { ErrorState } from '../../../components/ErrorState';
import { LanguageBadge } from '../../../components/LanguageBadge';
import { errorMessage } from '../../../lib/errors';
import { alertStyles, toneStyle } from '../../../theme/tone';
import type { TabExtensionProps } from '../extension';
import { useLanguages, useTransliterationSchemes } from '../queries';
import classes from '../settings.module.css';
import type { LanguageSchemes } from '../types';
import styles from './transliteration.module.css';

type PreviewRequest = components['schemas']['TranslitPreviewRequest'];
type PreviewResponse = components['schemas']['TranslitPreviewResponse'];
type Values = Record<string, unknown>;
interface LearningLanguage {
  code: string;
  transliteration: boolean;
  scheme: string | null;
}
interface Scheme {
  id: string;
  name: string;
  description: string;
}

/** Same pause as the Output & Style preview (03-ui.md §7.6). */
export const PREVIEW_DEBOUNCE_MS = 600;

/**
 * Invented sample lines (everyday phrases) for the preview, with the vowel-marked form for the
 * scripts written without vowels: the default preview needs no translation-model call.
 */
export const SAMPLES: Record<string, { text: string; vocalized?: string }> = {
  ar: { text: 'صباح الخير، أين المحطة؟', vocalized: 'صَبَاح الْخَيْر، أَيْنَ الْمَحَطَّة؟' },
  he: { text: 'בוקר טוב, איפה התחנה?', vocalized: 'בֹּקֶר טוֹב, אֵיפֹה הַתַּחֲנָה?' },
  th: { text: 'สวัสดีครับ ห้องน้ำอยู่ที่ไหน' },
  lo: { text: 'ສະບາຍດີ ຂອບໃຈ ຫຼາຍໆ' },
  km: { text: 'សួស្ដី អរគុណ' },
  my: { text: 'မင်္ဂလာပါ ကျေးဇူးတင်ပါတယ်' },
  hi: { text: 'नमस्ते, आप कैसे हैं?' },
  mr: { text: 'नमस्कार, तुम्ही कसे आहात?' },
  ne: { text: 'नमस्ते, तपाईंलाई कस्तो छ?' },
  pa: { text: 'ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਤੁਸੀਂ ਕਿਵੇਂ ਹੋ?' },
  bn: { text: 'নমস্কার, আপনি কেমন আছেন?' },
  gu: { text: 'નમસ્તે, તમે કેમ છો?' },
  or: { text: 'ନମସ୍କାର, ଆପଣ କେମିତି ଅଛନ୍ତି?' },
  ta: { text: 'வணக்கம், எப்படி இருக்கிறீர்கள்?' },
  te: { text: 'నమస్కారం, మీరు ఎలా ఉన్నారు?' },
  kn: { text: 'ನಮಸ್ಕಾರ, ನೀವು ಹೇಗಿದ್ದೀರಿ?' },
  ml: { text: 'നമസ്കാരം, സുഖമാണോ?' },
  si: { text: 'ආයුබෝවන්, ඔබට කොහොමද?' },
  ru: { text: 'Привет, как дела?' },
  uk: { text: 'Привіт, як справи?' },
  bg: { text: 'Здравей, как си?' },
  sr: { text: 'Здраво, како си?' },
  ja: { text: 'こんにちは、駅はどこですか？' },
  ko: { text: '안녕하세요, 역이 어디예요?' },
  zh: { text: '你好，火车站在哪里？' },
  yue: { text: '你好，車站喺邊度？' },
  el: { text: 'Καλημέρα, τι κάνεις;' },
};
const VOWEL_SCRIPTS = new Set(['ar', 'he']);
/** Why the preview could not ask the translation model: i18n block and Settings anchor. */
const MODEL_REFUSALS: Record<string, [kind: 'provider' | 'budget' | 'price', anchor: string]> = {
  provider_not_configured: ['provider', ''],
  budget_daily: ['budget', '#budgets'],
  budget_monthly: ['budget', '#budgets'],
  price_unknown: ['price', '#price-table'],
};
const LLM_SCHEME = 'llm.default';

const asRows = (value: unknown): LearningLanguage[] =>
  Array.isArray(value)
    ? value.map((row: Partial<LearningLanguage>) => ({ code: String(row?.code ?? ''), transliteration: row?.transliteration ?? true, scheme: row?.scheme ?? null }))
    : [];

const schemesOf = (entry: LanguageSchemes | undefined): Scheme[] =>
  (entry?.schemes ?? []).map((s) => ({ id: String(s.id), name: String(s.name ?? s.id), description: String(s.description ?? '') }));

/** The scheme line B uses: the configured one if the language offers it, else its default. */
const effectiveScheme = (row: LearningLanguage | undefined, entry: LanguageSchemes | undefined): string | null => {
  const ids = schemesOf(entry).map((s) => s.id);
  return row?.scheme && ids.includes(row.scheme) ? row.scheme : (entry?.defaultScheme ?? null);
};

function useLanguagesSection() {
  return useQuery({
    queryKey: keys.settings('languages'),
    queryFn: ({ signal }) => api.get<Values>('/settings/languages', undefined, signal),
  });
}

/**
 * Settings → Transliteration, below the `transliteration` options (03-ui.md §5.11, §7.6): line B
 * per learning language (switch and scheme, saved to `languages` at once, with the library
 * availability and missing-extra notice) and a live preview of a sample line.
 */
export function After({ values, saved }: TabExtensionProps) {
  const options = values.transliteration;
  if (!options) return null; // no transliteration section (yet): nothing to extend
  return (
    <>
      <LanguagesBlock llmFallback={options.llmFallback !== false} />
      <PreviewBlock vowelRestoration={saved.transliteration?.vowelRestoration === 'none' ? 'none' : 'llm'} pending={options.vowelRestoration !== saved.transliteration?.vowelRestoration} />
    </>
  );
}

function LanguagesBlock({ llmFallback }: { llmFallback: boolean }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const section = useLanguagesSection();
  const languages = useLanguages();
  const schemes = useTransliterationSchemes();
  const rows = asRows(section.data?.learningLanguages);
  const byCode = new Map((languages.data ?? []).map((l) => [l.code, l]));
  const schemesByCode = new Map((schemes.data ?? []).map((entry) => [entry.language, entry]));

  const save = useMutation({
    mutationFn: (next: Values) => api.put<Values>('/settings/languages', next),
    onMutate: async (next) => {
      await queryClient.cancelQueries({ queryKey: keys.settings('languages') });
      const previous = queryClient.getQueryData<Values>(keys.settings('languages'));
      queryClient.setQueryData(keys.settings('languages'), next);
      return { previous };
    },
    onError: (error, _next, context) => {
      queryClient.setQueryData(keys.settings('languages'), context?.previous);
      notifications.show({ color: 'red', title: t('transliteration:languages.saveFailed'), message: errorMessage(error, t), closeButtonProps: { 'aria-label': t('common:actions.close') } });
    },
    onSuccess: (result) => {
      queryClient.setQueryData(keys.settings('languages'), result);
      notifications.show({ id: 'transliteration-languages-saved', color: 'teal', message: t('transliteration:languages.saved'), closeButtonProps: { 'aria-label': t('common:actions.close') } });
    },
  });
  const patch = (code: string, change: Partial<LearningLanguage>) => {
    const current = queryClient.getQueryData<Values>(keys.settings('languages')) ?? section.data ?? {};
    save.mutate({ ...current, learningLanguages: asRows(current.learningLanguages).map((row) => (row.code === code ? { ...row, ...change } : row)) });
  };

  const name = (row: LearningLanguage) => byCode.get(row.code)?.name ?? schemesByCode.get(row.code)?.name ?? row.code;
  const missing = rows.filter((row) => schemesByCode.get(row.code)?.missingExtra && row.transliteration);

  const columns: Column<LearningLanguage>[] = [
    {
      key: 'language',
      header: t('transliteration:languages.columns.language'),
      primary: true,
      width: 190,
      render: (row) => {
        const language = byCode.get(row.code);
        return (
          <Group gap={6} wrap="nowrap" className={styles.languageCell}>
            <LanguageBadge code={row.code} name={name(row)} nativeName={language?.nativeName} />
            {language?.rtl && (
              <Badge size="xs" radius="xs" variant="light" style={toneStyle('neutral')}>
                {t('transliteration:languages.rtl')}
              </Badge>
            )}
          </Group>
        );
      },
    },
    {
      key: 'lineB',
      header: t('transliteration:languages.columns.lineB'),
      width: 110,
      render: (row) =>
        schemesByCode.get(row.code)?.needsTransliteration ? (
          <Switch
            size="sm"
            checked={row.transliteration}
            onChange={(event) => patch(row.code, { transliteration: event.currentTarget.checked })}
            aria-label={t('transliteration:languages.toggle', { language: name(row) })}
          />
        ) : (
          <Text size="sm" c="var(--parlarr-text-dimmed)" style={{ whiteSpace: 'nowrap' }}>
            {t('transliteration:languages.notNeeded')}
          </Text>
        ),
    },
    {
      key: 'scheme',
      header: t('transliteration:languages.columns.scheme'),
      width: 230,
      render: (row) => {
        const entry = schemesByCode.get(row.code);
        const list = schemesOf(entry);
        if (!entry?.needsTransliteration || list.length === 0) return <Text size="sm" c="var(--parlarr-text-dimmed)">—</Text>;
        const value = effectiveScheme(row, entry);
        return (
          <Select
            size="xs"
            className={styles.scheme}
            data={list.map((s) => ({ value: s.id, label: s.id === LLM_SCHEME ? t('transliteration:languages.llmScheme') : s.name }))}
            value={value}
            allowDeselect={false}
            disabled={!row.transliteration || list.length < 2}
            onChange={(next) => next && next !== value && patch(row.code, { scheme: next })}
            aria-label={t('transliteration:languages.schemeLabel', { language: name(row) })}
          />
        );
      },
    },
    {
      key: 'source',
      header: t('transliteration:languages.columns.source'),
      width: 190,
      render: (row) => <SourceBadge entry={schemesByCode.get(row.code)} enabled={row.transliteration} llmFallback={llmFallback} />,
    },
    {
      key: 'about',
      header: t('transliteration:languages.columns.about'),
      lowPriority: true,
      render: (row) => {
        const entry = schemesByCode.get(row.code);
        const scheme = schemesOf(entry).find((s) => s.id === effectiveScheme(row, entry));
        return (
          <Text size="xs" c="var(--parlarr-text-secondary)">
            {scheme ? (scheme.id === LLM_SCHEME ? t('transliteration:languages.llmAbout') : scheme.description) : ''}
          </Text>
        );
      },
    },
  ];

  return (
    <fieldset className={`${classes.group} ${classes.section}`} data-testid="translit-languages">
      <legend>{t('transliteration:languages.title')}</legend>
      <Text size="sm" c="var(--parlarr-text-secondary)" mb="sm">
        {t('transliteration:languages.description')}{' '}
        <Anchor component={Link} to="/settings/languages" size="sm" c="var(--parlarr-text)" underline="always">
          {t('transliteration:languages.openLanguages')}
        </Anchor>
      </Text>
      {missing.length > 0 && (
        <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')} mb="sm" title={t('transliteration:languages.extraTitle')} data-testid="translit-missing-extra">
          <Text size="sm">
            {t('transliteration:languages.extraMessage', {
              languages: missing.map(name).join(', '),
              extra: schemesByCode.get(missing[0].code)?.missingExtra ?? 'translit',
            })}
          </Text>
        </Alert>
      )}
      <DataTable
        caption={t('transliteration:languages.caption')}
        columns={columns}
        rows={section.data ? rows : undefined}
        rowKey={(row) => row.code}
        loading={section.isPending || languages.isPending || schemes.isPending}
        error={section.error ?? schemes.error ?? languages.error ?? undefined}
        onRetry={() => {
          void section.refetch();
          void schemes.refetch();
          void languages.refetch();
        }}
        empty={
          <EmptyState
            icon={IconLanguage}
            title={t('transliteration:languages.empty.title')}
            description={t('transliteration:languages.empty.description')}
            action={{ label: t('transliteration:languages.empty.action'), to: '/settings/languages' }}
          />
        }
      />
    </fieldset>
  );
}

/** Who writes line B for a language: the library, the translation model, or nobody. */
function SourceBadge({ entry, enabled, llmFallback }: { entry: LanguageSchemes | undefined; enabled: boolean; llmFallback: boolean }) {
  const { t } = useTranslation();
  if (!entry?.needsTransliteration) return <Text size="sm" c="var(--parlarr-text-dimmed)">—</Text>;
  let tone: 'success' | 'info' | 'warning' | 'neutral' = 'success';
  let label = t('transliteration:languages.sources.library');
  let hint: string | null = null;
  if (!enabled) {
    tone = 'neutral';
    label = t('transliteration:languages.sources.off');
  } else if (!entry.available && !llmFallback) {
    tone = 'warning';
    label = t('transliteration:languages.sources.none');
    hint = t('transliteration:languages.fallbackOff');
  } else if (entry.missingExtra) {
    tone = 'warning';
    label = t('transliteration:languages.sources.model');
    hint = t('transliteration:languages.missingExtra', { extra: entry.missingExtra });
  } else if (!entry.available) {
    tone = 'info';
    label = t('transliteration:languages.sources.model');
  }
  return (
    <Stack gap={2} data-testid="translit-source">
      <Badge size="sm" radius="sm" variant="light" style={toneStyle(tone)} className={styles.badge}>
        {label}
      </Badge>
      {hint && (
        <Text size="xs" c="var(--parlarr-text-secondary)">
          {hint}
        </Text>
      )}
    </Stack>
  );
}

/**
 * Mirrors the server's test for a vocalised line (api/routes/transliteration.py `_marked`): harakat
 * or niqqud on at least half the letters. Tanwin alone (شكرًا جزيلًا) still asks the model.
 */
function vocalised(text: string): boolean {
  const letters = text.match(/\p{L}/gu)?.length ?? 0;
  const marks = text.match(/\p{Mn}/gu)?.length ?? 0;
  return letters > 0 && letters <= 2 * marks;
}

const fetchPreview = (body: PreviewRequest, signal?: AbortSignal) => request<PreviewResponse>('POST', '/transliteration/preview', { body, signal });

function PreviewBlock({ vowelRestoration, pending }: { vowelRestoration: 'llm' | 'none'; pending: boolean }) {
  const { t } = useTranslation();
  const section = useLanguagesSection();
  const languages = useLanguages();
  const schemes = useTransliterationSchemes();
  const rows = asRows(section.data?.learningLanguages);
  const byCode = new Map((languages.data ?? []).map((l) => [l.code, l]));
  const entries = (schemes.data ?? []).filter((entry) => entry.needsTransliteration && entry.schemes.length > 0);
  const learning = rows.filter((row) => entries.some((entry) => entry.language === row.code));
  const codes = learning.length ? learning.map((row) => row.code) : entries.map((entry) => entry.language);

  const [chosen, setChosen] = useState<string | null>(null);
  const [edits, setEdits] = useState<Record<string, { text: string; vocalized: string }>>({});
  const language = chosen && codes.includes(chosen) ? chosen : (codes[0] ?? null);
  const entry = entries.find((e) => e.language === language);
  const row = rows.find((r) => r.code === language);
  const scheme = effectiveScheme(row, entry);
  const sample = language ? SAMPLES[language] : undefined;
  const edit = language ? edits[language] : undefined;
  const text = edit?.text ?? sample?.text ?? '';
  const vocalized = edit?.vocalized ?? sample?.vocalized ?? '';
  const vowels = !!language && VOWEL_SCRIPTS.has(language);

  const body: PreviewRequest | null =
    language && scheme && text.trim() ? { language, scheme, text: text.trim(), vocalized: vowels && vocalized.trim() ? vocalized.trim() : null } : null;
  const [debounced] = useDebouncedValue(body ? JSON.stringify(body) : null, PREVIEW_DEBOUNCE_MS);
  const preview = useQuery({
    queryKey: keys.transliterationPreview(debounced, vowelRestoration),
    queryFn: ({ signal }) => fetchPreview(JSON.parse(debounced ?? '{}') as PreviewRequest, signal),
    enabled: !!debounced,
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: Infinity,
    gcTime: 60_000,
  });

  const setText = (next: Partial<{ text: string; vocalized: string }>) => {
    if (!language) return;
    // A changed line no longer matches the sample's vowel marks: they are dropped with it.
    const vocalizedNext = next.vocalized ?? (next.text !== undefined && edit?.vocalized === undefined ? '' : vocalized);
    setEdits((current) => ({ ...current, [language]: { text: next.text ?? text, vocalized: vocalizedNext } }));
  };

  const error = preview.error instanceof ApiError ? preview.error : null;
  const busy = preview.isFetching || (body !== null && JSON.stringify(body) !== debounced);
  const usesModel = scheme === LLM_SCHEME || (vowels && !vocalized.trim() && vowelRestoration === 'llm' && !vocalised(text));
  const options = codes.map((code) => {
    const found = byCode.get(code);
    return { value: code, label: found ? `${found.name} · ${found.nativeName}` : (entries.find((e) => e.language === code)?.name ?? code) };
  });

  let output;
  if (!language) {
    output = <Text size="sm" c="var(--parlarr-text-secondary)">{t('transliteration:preview.noLanguages')}</Text>;
  } else if (error && Object.hasOwn(MODEL_REFUSALS, error.code)) {
    const [kind, anchor] = MODEL_REFUSALS[error.code];
    output = (
      <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')} title={t(`transliteration:preview.${kind}.title`)} data-testid="translit-preview-model">
        <Text size="sm">{kind === 'provider' ? t('transliteration:preview.provider.message') : error.message}</Text>
        <Anchor component={Link} to={`/settings/translation${anchor}`} size="sm" fw={500} underline="always" c="var(--parlarr-text)">
          {t('transliteration:preview.openTranslation')}
        </Anchor>
      </Alert>
    );
  } else if (preview.isError && error?.code !== 'validation_error') {
    output = <ErrorState error={preview.error} onRetry={() => void preview.refetch()} section />;
  } else if (!preview.data) {
    output = (
      <Stack gap={6} data-loading aria-busy="true" role="status" aria-label={t('common:states.loading')}>
        <Skeleton h={22} maw={420} />
        <Skeleton h={16} maw={360} />
      </Stack>
    );
  } else {
    output = (
      <ol className={styles.words} dir={byCode.get(language)?.rtl ? 'rtl' : 'ltr'} aria-label={t('transliteration:preview.result')} data-testid="translit-preview">
        {preview.data.tokens.map((token, i) => (
          <li key={`${i}-${token}`} className={styles.word}>
            <span className={styles.token} lang={language}>
              {token}
            </span>
            <span className={styles.translit} dir="ltr">
              {preview.data.translit[i] ?? ''}
            </span>
          </li>
        ))}
      </ol>
    );
  }

  return (
    <fieldset className={`${classes.group} ${classes.section}`} data-testid="translit-preview-block">
      <legend>
        <Group gap="xs" component="span">
          {t('transliteration:preview.title')}
          {busy && preview.data && <Loader size={14} aria-label={t('transliteration:preview.updating')} role="status" />}
        </Group>
      </legend>
      <div className={styles.panel}>
        <div className={styles.controls}>
          <Select
            label={t('transliteration:preview.language')}
            data={options}
            value={language}
            onChange={setChosen}
            allowDeselect={false}
            searchable={options.length > 8}
            disabled={options.length === 0}
            className={styles.language}
          />
          <TextInput
            label={t('transliteration:preview.text')}
            value={text}
            maxLength={300}
            dir={language && byCode.get(language)?.rtl ? 'rtl' : undefined}
            onChange={(event) => setText({ text: event.currentTarget.value })}
            disabled={!language}
            className={styles.text}
            rightSectionWidth={36}
            rightSection={
              edit && sample ? (
                <Button
                  variant="subtle"
                  color="gray"
                  size="compact-xs"
                  px={6}
                  aria-label={t('transliteration:preview.resetSample')}
                  title={t('transliteration:preview.resetSample')}
                  onClick={() => language && setEdits((current) => Object.fromEntries(Object.entries(current).filter(([code]) => code !== language)))}
                >
                  <IconRestore size={14} />
                </Button>
              ) : null
            }
          />
          {vowels && (
            <TextInput
              label={t('transliteration:preview.vocalized')}
              description={t(vowelRestoration === 'llm' ? 'transliteration:preview.vocalizedHelpModel' : 'transliteration:preview.vocalizedHelpNone')}
              inputWrapperOrder={['label', 'input', 'description']}
              value={vocalized}
              maxLength={300}
              dir="rtl"
              onChange={(event) => setText({ vocalized: event.currentTarget.value })}
              className={styles.text}
            />
          )}
        </div>
        {scheme && entry && (
          <Text size="xs" c="var(--parlarr-text-secondary)" mt={6}>
            {t('transliteration:preview.scheme', { scheme: scheme === LLM_SCHEME ? t('transliteration:languages.llmScheme') : (schemesOf(entry).find((s) => s.id === scheme)?.name ?? scheme) })}
            {usesModel && ` · ${t('transliteration:preview.usesModel')}`}
            {pending && vowels && ` · ${t('transliteration:preview.saveFirst')}`}
          </Text>
        )}
        <div className={styles.output}>{output}</div>
        {error?.code === 'validation_error' && (
          <Text size="xs" c="var(--parlarr-warning)" role="status" mt={6}>
            {error.message}
          </Text>
        )}
      </div>
    </fieldset>
  );
}
