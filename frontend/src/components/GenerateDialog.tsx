import { Alert, Anchor, Button, Group, Modal, SegmentedControl, Select, SimpleGrid, Stack, Switch, Text } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconAlertTriangle, IconInfoCircle } from '@tabler/icons-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { api } from '../api/client';
import { keys } from '../api/keys';
import type { components } from '../api/schema';
import { hostOf } from '../features/settings/privacy';
import { orNull } from '../features/settings/queries';
import { errorMessage } from '../lib/errors';
import { formatDuration, formatUsd } from '../lib/format';
import { alertStyles } from '../theme/tone';

type Schemas = components['schemas'];
type GenerateResponse = Schemas['GenerateResponse'];
type TrackVerdict = Schemas['TrackVerdict'];
type TrackRef = Schemas['TrackRef'];
type SourceKind = Schemas['SourceKind'];
type LanguageResource = Schemas['LanguageResource'];
type SystemStatus = Schemas['SystemStatus'];
type CostSummary = Schemas['CostSummary'];

/** `POST /estimate` (PR-17; 02-contracts.md §13.2). Typed here until its route is generated. */
interface ItemEstimate {
  costUsd: number | null;
  lowUsd: number | null;
  highUsd: number | null;
  durationSeconds: number;
}
interface EstimateResponse {
  items: { videoPath: string; title: string; estimate: ItemEstimate }[];
  totalCostUsd: number | null;
  totalSeconds: number;
}

export interface GenerateTargets {
  movieIds?: number[];
  seriesIds?: number[];
  episodeIds?: number[];
  mediaFileIds?: number[];
  seasonNumber?: number | null;
}

export type GenerateMode = 'generate' | 'regenerate' | 'source';

interface GenerateDialogProps {
  opened: boolean;
  onClose: () => void;
  mode?: GenerateMode;
  /** What is generated, for the dialog title ("Invented Film (2021)", "3 movies"). */
  subject: string;
  targets: GenerateTargets;
  /** What `POST /estimate` prices when it differs from `targets`: the estimate takes no season,
   * so a season sends the ids of its episodes that have a file (03-ui.md §4.5 "same targets"). */
  estimateTargets?: GenerateTargets;
  /** The title's effective language, offered first. */
  language?: string | null;
  /** Any target already has outputs: shows the regenerate switch. */
  hasOutputs?: boolean;
  /** One file (title detail): estimates by path; Change source picks among its tracks. */
  file?: { path: string; verdicts: TrackVerdict[] };
}

const SOURCE_KINDS: SourceKind[] = ['embedded', 'sidecar', 'bazarr', 'hybrid', 'whisper', 'ocr'];
const PRIORITIES = { high: 10, normal: 0, low: -10 } as const;
const AUTO = 'auto';

export const trackKey = (ref: TrackRef) => (ref.origin === 'embedded' ? `embedded:${ref.streamIndex}` : `${ref.origin}:${ref.path}`);

/**
 * Confirmation for every Generate / Regenerate / Change source action of the library and title
 * detail (03-ui.md §4.5): language, layout, regenerate, priority, the cost estimate and budget,
 * the transcription privacy notice, then `POST /library/generate` (titles) or `POST /generate`
 * (one file with a forced source or track).
 */
export function GenerateDialog({ opened, onClose, mode = 'generate', subject, targets, estimateTargets = targets, language, hasOutputs, file }: GenerateDialogProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const mobile = useMediaQuery('(max-width: 48em)');
  const [lang, setLang] = useState(AUTO);
  const [layout, setLayout] = useState(AUTO);
  const [regenerate, setRegenerate] = useState(mode === 'regenerate');
  const [priority, setPriority] = useState<keyof typeof PRIORITIES>('normal');
  const [source, setSource] = useState<string>(AUTO);
  const [track, setTrack] = useState<string>(AUTO);
  // Each opening starts from the defaults (the dialog stays mounted between uses).
  const [wasOpen, setWasOpen] = useState(opened);
  if (opened !== wasOpen) {
    setWasOpen(opened);
    if (opened) {
      setLang(AUTO);
      setLayout(AUTO);
      setRegenerate(mode === 'regenerate');
      setPriority('normal');
      setSource(AUTO);
      setTrack(AUTO);
    }
  }

  // Pages keep the dialog mounted (so closing returns focus to the opener): read only while open.
  const languages = useQuery({
    queryKey: keys.languages(),
    queryFn: ({ signal }) => api.get<LanguageResource[]>('/languages', undefined, signal),
    staleTime: Infinity,
    enabled: opened,
  });
  const learning = useQuery({
    queryKey: keys.settings('languages'),
    queryFn: ({ signal }) => api.get<{ learningLanguages: { code: string }[] }>('/settings/languages', undefined, signal),
    enabled: opened,
  });
  const status = useQuery({
    queryKey: keys.systemStatus(),
    queryFn: ({ signal }) => api.get<SystemStatus>('/system/status', undefined, signal),
    enabled: opened,
  });
  const leaves = opened && status.data?.transcriptionLeavesLocalNetwork === true;
  const transcription = useQuery({
    queryKey: keys.settings('transcription'),
    queryFn: ({ signal }) => api.get<{ remote?: { baseUrl?: string } }>('/settings/transcription', undefined, signal),
    enabled: leaves,
  });
  const summary = useQuery({
    queryKey: keys.costsSummary(),
    queryFn: ({ signal }) => api.get<CostSummary>('/costs/summary', undefined, signal),
    enabled: opened,
  });
  const chosenLanguage = lang === AUTO ? null : lang;
  const estimateBody = {
    videoPaths: file ? [file.path] : [],
    movieIds: file ? [] : (estimateTargets.movieIds ?? []),
    seriesIds: file ? [] : (estimateTargets.seriesIds ?? []),
    episodeIds: file ? [] : (estimateTargets.episodeIds ?? []),
    language: chosenLanguage,
  };
  const estimate = useQuery({
    queryKey: keys.estimate(estimateBody),
    queryFn: () => orNull(api.post<EstimateResponse>('/estimate', estimateBody)),
    enabled: opened,
    retry: false,
  });

  const submit = useMutation({
    mutationFn: () => {
      const common = {
        language: chosenLanguage,
        layout: layout === AUTO ? null : layout,
        regenerate,
        priority: PRIORITIES[priority],
      };
      if (file && mode === 'source') {
        const ref = file.verdicts.find((v) => trackKey(v.ref) === track)?.ref ?? null;
        return api.post<GenerateResponse>('/generate', {
          ...common,
          videoPaths: [file.path],
          source: source === AUTO ? null : source,
          track: ref,
        });
      }
      return api.post<GenerateResponse>('/library/generate', { ...targets, ...common, onlyMissing: true });
    },
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ['queue'] });
      for (const key of ['mediafiles', 'movies', 'series']) void queryClient.invalidateQueries({ queryKey: [key] });
      showResult(result);
      onClose();
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error, t) }),
  });

  const showResult = (result: GenerateResponse) => {
    const created = result.jobs.filter((j) => j.created).length;
    const first = result.jobs[0];
    notifications.show({
      title: t('library:generate.result.title', { count: created }),
      message: (
        <Stack gap={4}>
          {result.jobs.length > created && <Text size="sm">{t('library:generate.result.alreadyQueued', { count: result.jobs.length - created })}</Text>}
          {result.skipped.length > 0 && (
            <details>
              <summary>{t('library:generate.result.skipped', { count: result.skipped.length })}</summary>
              <ul style={{ margin: 0, paddingInlineStart: 16 }}>
                {result.skipped.map((s) => (
                  <li key={s.videoPath} style={{ overflowWrap: 'anywhere' }}>
                    {t('library:generate.result.skippedItem', { path: s.videoPath.split('/').pop(), reason: s.reason })}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {first && (
            <Anchor component="button" type="button" size="sm" ta="start" onClick={() => navigate({ search: `?job=${first.id}` })}>
              {t('library:generate.result.openJob')}
            </Anchor>
          )}
        </Stack>
      ),
    });
  };

  const names = new Map((languages.data ?? []).map((l) => [l.code, l.name]));
  const offered = [...new Set([language, ...(learning.data?.learningLanguages ?? []).map((l) => l.code)].filter((c): c is string => !!c))];
  const languageData = [{ value: AUTO, label: t('library:generate.automatic') }, ...offered.map((code) => ({ value: code, label: `${names.get(code) ?? code} (${code})` }))];
  const tracks = file?.verdicts ?? [];
  const trackData = [
    { value: AUTO, label: t('library:generate.automatic') },
    ...tracks
      .filter((v) => (source !== 'embedded' && source !== 'sidecar') || v.ref.origin === source)
      .map((v) => ({
        value: trackKey(v.ref),
        label: v.accepted ? v.label : t('library:generate.rejectedTrack', { label: v.label, reason: v.reasons.map((r) => t(`enums:verdict.${r.code}`, { ...r.params, defaultValue: r.message })).join('; ') }),
        disabled: !v.accepted,
      })),
  ];

  const est = estimate.data;
  const low = est?.items.reduce((sum, i) => sum + (i.estimate.lowUsd ?? 0), 0) ?? 0;
  const high = est?.items.reduce((sum, i) => sum + (i.estimate.highUsd ?? 0), 0) ?? 0;
  const jobLimit = summary.data?.jobLimitUsd ?? null;
  const remaining = summary.data && summary.data.dailyLimitUsd !== null ? summary.data.dailyLimitUsd - summary.data.todayUsd : null;
  const overJob = jobLimit !== null && !!est?.items.some((i) => (i.estimate.costUsd ?? 0) > jobLimit);
  const overDay = remaining !== null && (est?.totalCostUsd ?? 0) > remaining;

  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={t(`library:generate.title.${mode}`, { subject })}
      centered
      fullScreen={mobile}
      radius="lg"
      size="lg"
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
    >
      <Stack gap="md">
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <Select label={t('library:generate.language')} data={languageData} value={lang} onChange={(v) => setLang(v ?? AUTO)} allowDeselect={false} />
          <Select
            label={t('library:generate.layout')}
            data={[{ value: AUTO, label: t('library:generate.fromSettings') }, ...['inline', 'column', 'both'].map((v) => ({ value: v, label: t(`enums:layout.${v}`) }))]}
            value={layout}
            onChange={(v) => setLayout(v ?? AUTO)}
            allowDeselect={false}
          />
        </SimpleGrid>
        {mode === 'source' && file && (
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <Select
              label={t('library:generate.source')}
              data={[{ value: AUTO, label: t('library:generate.automatic') }, ...SOURCE_KINDS.map((k) => ({ value: k, label: t(`enums:sourceKind.${k}`) }))]}
              value={source}
              onChange={(v) => {
                setSource(v ?? AUTO);
                setTrack(AUTO);
              }}
              allowDeselect={false}
            />
            <Select label={t('library:generate.track')} data={trackData} value={track} onChange={(v) => setTrack(v ?? AUTO)} allowDeselect={false} />
          </SimpleGrid>
        )}
        <div>
          <Text size="sm" fw={500} mb={4} id="generate-priority">
            {t('library:generate.priority')}
          </Text>
          <SegmentedControl
            aria-labelledby="generate-priority"
            value={priority}
            onChange={(v) => setPriority(v as keyof typeof PRIORITIES)}
            data={(Object.keys(PRIORITIES) as (keyof typeof PRIORITIES)[]).map((p) => ({ value: p, label: t(`library:generate.priorities.${p}`) }))}
          />
        </div>
        {(hasOutputs || mode !== 'generate') && (
          <Switch
            checked={regenerate}
            onChange={(e) => setRegenerate(e.currentTarget.checked)}
            label={t('library:generate.regenerate')}
            description={t('library:generate.regenerateHelp')}
          />
        )}
        <div data-testid="generate-estimate">
          {estimate.isLoading ? (
            <Text size="sm" c="var(--parlarr-text-secondary)">
              {t('common:states.estimating')}
            </Text>
          ) : est ? (
            <Stack gap={4}>
              <Text size="sm">
                {est.totalCostUsd === null
                  ? t('library:generate.estimateUnknownPrice', { duration: formatDuration(est.totalSeconds * 1000) })
                  : t('library:generate.estimate', {
                      cost: formatUsd(est.totalCostUsd),
                      low: formatUsd(low),
                      high: formatUsd(high),
                      duration: formatDuration(est.totalSeconds * 1000),
                    })}
              </Text>
              {(overJob || overDay) && (
                <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')} p="xs">
                  {overJob ? t('library:generate.overJobLimit', { limit: formatUsd(jobLimit ?? 0) }) : t('library:generate.overDailyLimit', { remaining: formatUsd(Math.max(remaining ?? 0, 0)) })}
                </Alert>
              )}
            </Stack>
          ) : (
            <Text size="sm" c="var(--parlarr-text-secondary)">
              {t('library:generate.estimateUnavailable')}
            </Text>
          )}
        </div>
        {leaves && (
          <Alert variant="light" icon={<IconInfoCircle size={18} />} styles={alertStyles('info')} p="xs">
            {t('library:generate.privacy', { host: hostOf(transcription.data?.remote?.baseUrl ?? '') || t('library:generate.remoteHost') })}
          </Alert>
        )}
        <Group justify="flex-end" gap="sm">
          <Button variant="default" onClick={onClose} disabled={submit.isPending}>
            {t('common:actions.cancel')}
          </Button>
          <Button onClick={() => submit.mutate()} loading={submit.isPending}>
            {t(`library:generate.submit.${mode}`)}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
