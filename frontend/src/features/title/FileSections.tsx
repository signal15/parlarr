import { Anchor, Badge, Button, Group, List, Paper, Stack, Text, ThemeIcon, Title, Tooltip } from '@mantine/core';
import { IconDownload, IconEar, IconFlag, IconProgressHelp, IconStar, IconTrash, type Icon } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router';
import { api, mediaUrl } from '../../api/client';
import { keys } from '../../api/keys';
import { ConfirmModal } from '../../components/ConfirmModal';
import { DataTable, type Column } from '../../components/DataTable';
import { ErrorState } from '../../components/ErrorState';
import { trackKey } from '../../components/GenerateDialog';
import { LanguageBadge } from '../../components/LanguageBadge';
import { LoadingState } from '../../components/LoadingState';
import { ProgressCell } from '../../components/ProgressCell';
import { RelativeTime } from '../../components/RelativeTime';
import { StatusBadge } from '../../components/StatusBadge';
import { formatBytes, formatDuration, formatPercent, formatUsd } from '../../lib/format';
import { JobLink, stageLabel } from '../activity/ui';
import { orNull, useLanguages } from '../settings/queries';
import { ACTIVE, useDeleteOutputs, type GeneratedFileResource, type JobSummary, type MediaFileDetail, type SourceChoice, type TrackRef, type TrackVerdict } from './data';
import classes from './title.module.css';

export function Section({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <Paper withBorder radius="md" p="md" className={classes.section} component="section" aria-label={title}>
      <Group justify="space-between" mb="sm" gap="xs" wrap="wrap">
        <Title order={2} size="h4">
          {title}
        </Title>
        {actions}
      </Group>
      {children}
    </Paper>
  );
}

const fileName = (path: string) => path.slice(path.lastIndexOf('/') + 1);

/** A verdict's reasons, in the UI language when the catalogue has the code (03-ui.md §10). */
export function VerdictReasons({ verdict }: { verdict: TrackVerdict }) {
  const { t } = useTranslation();
  if (verdict.reasons.length === 0) return null;
  return (
    <List size="xs" spacing={0} className={classes.reasons}>
      {verdict.reasons.map((r) => (
        <List.Item key={r.code} c={verdict.accepted ? 'var(--parlarr-text-secondary)' : undefined}>
          {t(`enums:verdict.${r.code}`, { ...r.params, defaultValue: r.message })}
        </List.Item>
      ))}
    </List>
  );
}

interface TrackRow {
  key: string;
  label: string;
  kind: 'audio' | 'subtitle' | 'sidecar';
  codec: string;
  language: string | null;
  title: string | null;
  forced: boolean;
  isDefault: boolean;
  hearingImpaired: boolean;
  verdict: TrackVerdict | undefined;
}

function TrackFlags({ row }: { row: TrackRow }) {
  const { t } = useTranslation();
  const flags: [boolean, Icon, string][] = [
    [row.forced, IconFlag, t('title:tracks.forced')],
    [row.isDefault, IconStar, t('title:tracks.default')],
    [row.hearingImpaired, IconEar, t('title:tracks.sdh')],
  ];
  return (
    <Group gap={4} wrap="nowrap">
      {flags
        .filter(([on]) => on)
        .map(([, FlagIcon, label]) => (
          <Tooltip key={label} label={label}>
            <ThemeIcon size={20} variant="light" color="gray" role="img" aria-label={label}>
              <FlagIcon size={13} />
            </ThemeIcon>
          </Tooltip>
        ))}
    </Group>
  );
}

function TracksSection({ detail, language }: { detail: MediaFileDetail; language: string | null }) {
  const { t } = useTranslation();
  const names = useLanguages().data ?? [];
  const probe = detail.probe;
  const verdicts = (language && detail.verdicts[language]) || [];
  const verdictOf = (key: string) => verdicts.find((v) => trackKey(v.ref) === key);
  const rows: TrackRow[] = probe
    ? [
        ...probe.tracks
          .filter((tr) => tr.kind !== 'video')
          .map((tr) => ({
            key: `embedded:${tr.index}`,
            label: t('title:tracks.stream', { index: tr.index }),
            kind: tr.kind as 'audio' | 'subtitle',
            codec: tr.codec,
            language: tr.language,
            title: tr.title,
            forced: tr.forced,
            isDefault: tr.default,
            hearingImpaired: tr.hearingImpaired,
            verdict: verdictOf(`embedded:${tr.index}`),
          })),
        ...probe.sidecars.map((sc) => ({
          key: `sidecar:${sc.path}`,
          label: fileName(sc.path),
          kind: 'sidecar' as const,
          codec: sc.format,
          language: sc.language,
          title: null,
          forced: sc.forced,
          isDefault: false,
          hearingImpaired: sc.hearingImpaired,
          verdict: verdictOf(`sidecar:${sc.path}`),
        })),
      ]
    : [];
  const columns: Column<TrackRow>[] = [
    {
      key: 'track',
      header: t('title:tracks.track'),
      primary: true,
      render: (r) => (
        <Stack gap={0}>
          <Text size="sm" fw={500} style={{ overflowWrap: 'anywhere' }}>
            {r.label}
          </Text>
          <Text size="xs" c="var(--parlarr-text-dimmed)">
            {t(`title:tracks.kinds.${r.kind}`)}
          </Text>
        </Stack>
      ),
    },
    { key: 'codec', header: t('title:tracks.codec'), render: (r) => <Text size="sm" ff="monospace">{r.codec}</Text> },
    { key: 'language', header: t('title:tracks.language'), render: (r) => (r.language ? <LanguageBadge code={r.language} /> : t('title:tracks.untagged')) },
    { key: 'title', header: t('title:tracks.title'), lowPriority: true, render: (r) => r.title ?? '—' },
    { key: 'flags', header: t('title:tracks.flags'), render: (r) => <TrackFlags row={r} /> },
    {
      key: 'verdict',
      header: t('title:tracks.verdict'),
      width: '32%',
      render: (r) =>
        r.verdict ? (
          <Stack gap={2}>
            <Group gap={4} wrap="wrap">
              <StatusBadge domain="trackVerdict" value={r.verdict.accepted ? 'accepted' : 'rejected'} />
              {r.verdict.provisional && (
                <Badge
                  size="sm"
                  radius="sm"
                  variant="outline"
                  tt="none"
                  fw={500}
                  h={18}
                  px={6}
                  style={{ color: 'var(--parlarr-text-secondary)', borderColor: 'var(--parlarr-border-input)' }}
                  leftSection={<IconProgressHelp size={12} stroke={2} aria-hidden />}
                >
                  {t('title:tracks.provisional')}
                </Badge>
              )}
            </Group>
            <VerdictReasons verdict={r.verdict} />
          </Stack>
        ) : (
          '—'
        ),
    },
    {
      key: 'cues',
      header: t('title:tracks.cues'),
      render: (r) =>
        r.verdict?.cueCount != null
          ? r.verdict.referenceCueCount != null
            ? t('title:tracks.cuesOf', { cues: r.verdict.cueCount, reference: r.verdict.referenceCueCount })
            : r.verdict.cueCount
          : '—',
    },
    { key: 'share', header: t('title:tracks.share'), lowPriority: true, render: (r) => (r.verdict?.languageShare != null ? formatPercent(r.verdict.languageShare) : '—') },
  ];
  return (
    <Section title={t('title:sections.tracks')}>
      {!probe ? (
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {t('title:tracks.notProbed')}
        </Text>
      ) : (
        <>
          {language && (
            <Text size="xs" c="var(--parlarr-text-secondary)" mb="xs">
              {t('title:tracks.evaluatedFor', { language: names.find((l) => l.code === language)?.name ?? language })}
            </Text>
          )}
          {verdicts.some((v) => v.provisional) && (
            <Text size="xs" c="var(--parlarr-text-secondary)" mb="xs">
              {t('title:tracks.provisionalHint')}
            </Text>
          )}
          <DataTable caption={t('title:sections.tracks')} columns={columns} rows={rows} rowKey={(r) => r.key} />
        </>
      )}
    </Section>
  );
}

function ChainItem({ label, choice, tone }: { label: string; choice: SourceChoice; tone?: 'muted' }) {
  const { t } = useTranslation();
  return (
    <List.Item>
      <Text size="sm" span fw={tone ? 400 : 600}>
        {label}: {t(`enums:sourceKind.${choice.kind}`)}
      </Text>
      {choice.label && (
        <Text size="sm" span c="var(--parlarr-text-secondary)">
          {' · '}
          {choice.label}
        </Text>
      )}
    </List.Item>
  );
}

/** A track's label: its verdict label when it has one, else "Stream #4 (en)" or the file name. */
function refLabel(t: TFunction, ref: TrackRef, detail: MediaFileDetail): string {
  const key = trackKey(ref);
  const verdict = Object.values(detail.verdicts)
    .flat()
    .find((v) => trackKey(v.ref) === key);
  if (verdict) return verdict.label;
  if (ref.origin !== 'embedded') return fileName(ref.path ?? '');
  const language = detail.probe?.tracks.find((tr) => tr.index === ref.streamIndex)?.language;
  const stream = t('title:tracks.stream', { index: ref.streamIndex });
  return language ? `${stream} (${language})` : stream;
}

function SourceChainSection({ detail, onReprobe, reprobing }: { detail: MediaFileDetail; onReprobe: () => void; reprobing: boolean }) {
  const { t } = useTranslation();
  const plan = detail.plan;
  return (
    <Section title={t('title:sections.sourceChain')}>
      {!plan ? (
        <Group gap="sm">
          <Text size="sm" c="var(--parlarr-text-secondary)">
            {detail.probe ? t('title:chain.noPlan') : t('title:chain.notProbed')}
          </Text>
          <Button size="compact-sm" variant="default" onClick={onReprobe} loading={reprobing}>
            {t('title:actions.reprobe')}
          </Button>
        </Group>
      ) : (
        <List type="ordered" spacing={4} data-testid="source-chain">
          <ChainItem label={t('title:chain.primary')} choice={plan.primary} />
          {plan.reference && <ChainItem label={t('title:chain.reference')} choice={plan.reference} />}
          {plan.nativeReference && (
            <List.Item>
              <Text size="sm">{t('title:chain.nativeReference', { track: refLabel(t, plan.nativeReference, detail) })}</Text>
            </List.Item>
          )}
          {plan.fallbacks.map((f) => (
            <ChainItem key={f.kind + f.label} label={t('title:chain.fallback')} choice={f} tone="muted" />
          ))}
          {plan.skipped.map((s) => (
            <List.Item key={s.kind} c="var(--parlarr-text-dimmed)">
              <Text size="sm" span c="var(--parlarr-text-dimmed)">
                {t('title:chain.skipped', { kind: t(`enums:sourceKind.${s.kind}`), reason: s.reason })}
              </Text>
            </List.Item>
          ))}
        </List>
      )}
    </Section>
  );
}

function OutputsSection({ outputs }: { outputs: GeneratedFileResource[] }) {
  const { t } = useTranslation();
  const del = useDeleteOutputs();
  const [confirm, setConfirm] = useState<GeneratedFileResource[] | null>(null);
  const columns: Column<GeneratedFileResource>[] = [
    { key: 'name', header: t('title:outputs.file'), primary: true, render: (o) => <Text size="sm" style={{ overflowWrap: 'anywhere' }}>{fileName(o.path)}</Text> },
    { key: 'kind', header: t('title:outputs.kind'), render: (o) => o.kind.toUpperCase() },
    { key: 'layout', header: t('title:outputs.layout'), render: (o) => (o.layout ? t(`enums:layout.${o.layout}`, { defaultValue: o.layout }) : '—') },
    { key: 'size', header: t('title:outputs.size'), lowPriority: true, render: (o) => formatBytes(o.size) },
    { key: 'status', header: t('title:outputs.status'), render: (o) => <StatusBadge domain="outputStatus" value={o.status} /> },
    { key: 'updated', header: t('title:outputs.updated'), lowPriority: true, render: (o) => <RelativeTime value={o.updatedAt} /> },
    {
      key: 'actions',
      header: t('common:table.rowActions'),
      render: (o) => (
        <Group gap={4} wrap="nowrap">
          <Tooltip label={t('title:outputs.download')}>
            <Anchor href={mediaUrl(`/outputs/${o.id}/content`)} download aria-label={t('title:outputs.downloadFile', { file: fileName(o.path) })} className={classes.iconLink}>
              <IconDownload size={16} />
            </Anchor>
          </Tooltip>
          <Tooltip label={t('common:actions.delete')}>
            <Button size="compact-xs" variant="subtle" color="red" onClick={() => setConfirm([o])} aria-label={t('title:outputs.deleteFile', { file: fileName(o.path) })} px={6}>
              <IconTrash size={16} />
            </Button>
          </Tooltip>
        </Group>
      ),
    },
  ];
  return (
    <Section
      title={t('title:sections.outputs')}
      actions={
        outputs.length > 1 && (
          <Button size="compact-sm" variant="subtle" color="red" leftSection={<IconTrash size={14} />} onClick={() => setConfirm(outputs)}>
            {t('title:outputs.deleteAll')}
          </Button>
        )
      }
    >
      {outputs.length === 0 ? (
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {t('title:outputs.none')}
        </Text>
      ) : (
        <DataTable caption={t('title:sections.outputs')} columns={columns} rows={outputs} rowKey={(o) => o.id} />
      )}
      <ConfirmModal
        opened={confirm !== null}
        title={t('title:outputs.confirmTitle', { count: confirm?.length ?? 0 })}
        message={confirm?.length === 1 ? t('title:outputs.confirmOne', { file: fileName(confirm[0].path) }) : t('title:outputs.confirmAll', { count: confirm?.length ?? 0 })}
        confirmLabel={t('common:actions.delete')}
        danger
        loading={del.isPending}
        onClose={() => setConfirm(null)}
        onConfirm={() => confirm && del.mutate(confirm.map((o) => o.id), { onSuccess: () => setConfirm(null) })}
      />
    </Section>
  );
}

function CueSetsSection({ detail }: { detail: MediaFileDetail }) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  return (
    <Section title={t('title:sections.cueSets')}>
      {detail.cueSets.length === 0 ? (
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {t('title:cueSets.none')}
        </Text>
      ) : (
        <Stack gap="xs">
          {detail.cueSets.map((c) => (
            <Group key={c.id} justify="space-between" gap="xs" wrap="wrap" className={classes.cueSet}>
              <Group gap="xs" wrap="wrap">
                <LanguageBadge code={c.language} />
                <Text size="sm">{t(`enums:sourceKind.${c.sourceKind}`, { defaultValue: c.sourceKind })}</Text>
                <Text size="sm" c="var(--parlarr-text-secondary)">
                  {t('title:cueSets.cues', { count: c.cueCount })}
                </Text>
                {c.isCurrent && (
                  <Badge size="sm" variant="light" tt="none">
                    {t('title:cueSets.current')}
                  </Badge>
                )}
                <Text size="xs" c="var(--parlarr-text-dimmed)">
                  <RelativeTime value={c.createdAt} />
                </Text>
              </Group>
              {c.flaggedCount > 0 ? (
                <Anchor component={Link} to={`/cuesets/${c.id}/review`} state={{ from: pathname }} size="sm">
                  {t('title:cueSets.review', { count: c.flaggedCount })}
                </Anchor>
              ) : (
                <Text size="sm" c="var(--parlarr-text-dimmed)">
                  {t('title:cueSets.nothingFlagged')}
                </Text>
              )}
            </Group>
          ))}
        </Stack>
      )}
    </Section>
  );
}

/** `POST /estimate` (PR-17) for this file; hidden while the route answers 404 (03-ui.md §1). */
function CostSection({ detail, language }: { detail: MediaFileDetail; language: string | null }) {
  const { t } = useTranslation();
  const body = { videoPaths: [detail.file.path], movieIds: [], seriesIds: [], episodeIds: [], language };
  const estimate = useQuery({
    queryKey: keys.estimate(body),
    queryFn: () => orNull(api.post<{ totalCostUsd: number | null; totalSeconds: number }>('/estimate', body)),
    retry: false,
  });
  return (
    <Section title={t('title:sections.cost')}>
      <Stack gap={4}>
        <Text size="sm">{t('title:cost.spent', { cost: formatUsd(detail.costUsd) })}</Text>
        {estimate.data && (
          <Text size="sm" c="var(--parlarr-text-secondary)">
            {estimate.data.totalCostUsd === null
              ? t('title:cost.nextUnknown', { duration: formatDuration(estimate.data.totalSeconds * 1000) })
              : t('title:cost.next', { cost: formatUsd(estimate.data.totalCostUsd), duration: formatDuration(estimate.data.totalSeconds * 1000) })}
          </Text>
        )}
      </Stack>
    </Section>
  );
}

/** `loading` / `error`: the series page reads the history separately (`GET /history`). */
export function HistorySection({ jobs, loading, error, onRetry }: { jobs: JobSummary[]; loading?: boolean; error?: unknown; onRetry?: () => void }) {
  const { t } = useTranslation();
  const columns: Column<JobSummary>[] = [
    { key: 'status', header: t('title:history.status'), width: 120, render: (j) => <StatusBadge domain="jobStatus" value={j.status} /> },
    { key: 'title', header: t('title:history.job'), primary: true, render: (j) => <JobLink id={j.id}>{j.title}</JobLink> },
    { key: 'language', header: t('title:history.language'), render: (j) => (j.language ? <LanguageBadge code={j.language} /> : '—') },
    { key: 'cost', header: t('title:history.cost'), render: (j) => formatUsd(j.costUsd) },
    { key: 'when', header: t('title:history.when'), render: (j) => <RelativeTime value={j.finishedAt ?? j.createdAt} /> },
  ];
  return (
    <Section title={t('title:sections.history')}>
      {loading ? (
        <LoadingState variant="table" />
      ) : error ? (
        <ErrorState error={error} onRetry={onRetry} section />
      ) : jobs.length === 0 ? (
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {t('title:history.none')}
        </Text>
      ) : (
        <DataTable caption={t('title:sections.history')} columns={columns} rows={jobs} rowKey={(j) => j.id} />
      )}
    </Section>
  );
}

/** Running or queued jobs of the file, live from `job.progress` (03-ui.md §5.4 "Live"). */
export function ActiveJobs({ jobs }: { jobs: JobSummary[] }) {
  const { t } = useTranslation();
  const active = jobs.filter((j) => ACTIVE.includes(j.status));
  if (active.length === 0) return null;
  return (
    <Stack gap="xs" mb="md" data-testid="active-jobs">
      {active.map((j) => (
        <Paper key={j.id} withBorder radius="md" p="sm" className={classes.activeJob}>
          <Group justify="space-between" wrap="wrap" gap="sm">
            <Group gap="xs" wrap="wrap">
              <StatusBadge domain="jobStatus" value={j.status} />
              <JobLink id={j.id}>{j.title}</JobLink>
            </Group>
            <ProgressCell
              value={j.progress}
              label={j.currentStage ? stageLabel(t, j.currentStage) : t(`enums:jobStatus.${j.status}`)}
              running={j.status === 'running'}
              etaSeconds={j.status === 'running' ? j.etaSeconds : undefined}
              detail={j.progressMessage ?? undefined}
            />
          </Group>
        </Paper>
      ))}
    </Stack>
  );
}

interface FileSectionsProps {
  detail: MediaFileDetail;
  /** The title's effective language; the plan's language wins once probed. */
  language: string | null;
  onReprobe: () => void;
  reprobing: boolean;
}

/** Sections 1–7 of title detail for one file (03-ui.md §5.4). */
export function FileSections({ detail, language, onReprobe, reprobing }: FileSectionsProps) {
  const { t } = useTranslation();
  const evaluated = detail.plan?.language ?? (language && detail.verdicts[language] ? language : (Object.keys(detail.verdicts)[0] ?? language));
  const f = detail.file;
  return (
    <Stack gap="md">
      <Section title={t('title:sections.file')}>
        <dl className={classes.facts}>
          <div>
            <dt>{t('title:file.path')}</dt>
            <dd className={classes.mono}>{f.path}</dd>
          </div>
          <div>
            <dt>{t('title:file.size')}</dt>
            <dd>{formatBytes(f.size)}</dd>
          </div>
          <div>
            <dt>{t('title:file.quality')}</dt>
            <dd>{f.quality ?? '—'}</dd>
          </div>
          <div>
            <dt>{t('title:file.runtime')}</dt>
            <dd>{f.runtimeMs ? formatDuration(f.runtimeMs) : '—'}</dd>
          </div>
          <div>
            <dt>{t('title:file.audio')}</dt>
            <dd>{f.audioLanguages.join(', ') || '—'}</dd>
          </div>
          <div>
            <dt>{t('title:file.subtitles')}</dt>
            <dd>{f.subtitleLanguages.join(', ') || '—'}</dd>
          </div>
        </dl>
      </Section>
      <TracksSection detail={detail} language={evaluated} />
      <SourceChainSection detail={detail} onReprobe={onReprobe} reprobing={reprobing} />
      <OutputsSection outputs={detail.outputs} />
      <CueSetsSection detail={detail} />
      <CostSection detail={detail} language={evaluated} />
      <HistorySection jobs={detail.jobs} />
    </Stack>
  );
}
