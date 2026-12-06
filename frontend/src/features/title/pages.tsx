import { Accordion, Anchor, Box, Breadcrumbs, Button, Group, Progress, Stack, Text, Tooltip } from '@mantine/core';
import { IconAdjustments, IconArrowsMaximize, IconArrowsMinimize, IconBookmark, IconBookmarkOff, IconFileOff, IconInfoCircle, IconMovieOff, IconPlayerPlay } from '@tabler/icons-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router';
import { ApiError } from '../../api/client';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { GenerateDialog, type GenerateTargets } from '../../components/GenerateDialog';
import { LoadingState } from '../../components/LoadingState';
import { Page } from '../../components/Page';
import { PageToolbar } from '../../components/PageToolbar';
import { RelativeTime } from '../../components/RelativeTime';
import { StatusBadge } from '../../components/StatusBadge';
import { formatUsd } from '../../lib/format';
import { useLanguages } from '../settings/queries';
import { OverridesModal, useFileActions } from './actions';
import { ActiveJobs, FileSections, HistorySection, Section } from './FileSections';
import { TitleHeader } from './TitleHeader';
import { useFileHistory, useMediaFile, useMovie, useSeries, type EpisodeResource, type SeasonResource } from './data';

const isNotFound = (error: unknown) => error instanceof ApiError && error.status === 404;

function useNames() {
  const languages = useLanguages();
  return new Map((languages.data ?? []).map((l) => [l.code, l.name]));
}

/** Loading, 404 and error states shared by the title pages (03-ui.md §4.1, §5.4). */
function TitleState({ pageId, kind, error, onRetry }: { pageId: string; kind: 'movie' | 'series' | 'file'; error: unknown; onRetry: () => void }) {
  const { t } = useTranslation();
  const back = kind === 'movie' ? '/movies' : '/series';
  return (
    <Page pageId={pageId} title={t(`title:pageTitle.${kind}`)}>
      {!error ? (
        <LoadingState variant="detail" />
      ) : isNotFound(error) ? (
        <EmptyState icon={IconMovieOff} title={t(`title:notFound.${kind}`)} description={t('title:notFound.body')} action={{ label: t(`title:notFound.back.${kind}`), to: back }} />
      ) : (
        <ErrorState error={error} onRetry={onRetry} />
      )}
    </Page>
  );
}

export function MoviePage() {
  const { t } = useTranslation();
  const id = Number(useParams().movieId);
  const names = useNames();
  const movie = useMovie(id);
  const fileId = movie.data?.hasFile && movie.data.file ? movie.data.file.id : null;
  const file = useMediaFile(fileId);
  const title = movie.data;
  const files = useFileActions({ kind: 'movie', title, detail: file.data, subject: title?.title ?? '', targets: { movieIds: [id] } });
  if (!title) return <TitleState pageId="title-movie" kind="movie" error={movie.error} onRetry={() => void movie.refetch()} />;
  let body: ReactNode;
  if (!fileId) body = <EmptyState icon={IconFileOff} title={t('title:noFile.title')} description={t('title:noFile.body')} />;
  else if (file.error) body = <ErrorState error={file.error} onRetry={() => void file.refetch()} section />;
  else if (!file.data) body = <LoadingState variant="detail" />;
  else body = <FileSections detail={file.data} language={title.effectiveLanguage} onReprobe={files.reprobe} reprobing={files.reprobing} />;
  return (
    <Page pageId="title-movie" title={title.title} toolbar={<PageToolbar actions={files.actions} refreshing={movie.isFetching || file.isFetching} />}>
      <TitleHeader title={title} names={names} runtimeMs={title.file?.runtimeMs} onEditLanguage={files.editOverrides} />
      <ActiveJobs jobs={file.data?.jobs ?? title.jobs} />
      {body}
      {files.modals}
    </Page>
  );
}

interface EpisodeTableProps {
  seriesId: number;
  episodes: EpisodeResource[];
  onGenerate: (episode: EpisodeResource) => void;
}

function EpisodeTable({ seriesId, episodes, onGenerate }: EpisodeTableProps) {
  const { t } = useTranslation();
  const columns: Column<EpisodeResource>[] = [
    { key: 'number', header: t('title:episodes.number'), width: 56, render: (e) => e.episodeNumber },
    {
      key: 'title',
      header: t('title:episodes.title'),
      primary: true,
      render: (e) => (
        <Text size="sm" c={e.file ? undefined : 'var(--parlarr-text-dimmed)'}>
          {e.title ?? t('title:episodes.untitled', { number: e.episodeNumber })}
        </Text>
      ),
    },
    { key: 'airDate', header: t('title:episodes.airDate'), lowPriority: true, render: (e) => (e.airDateUtc ? <RelativeTime value={e.airDateUtc} /> : '—') },
    {
      key: 'file',
      header: t('title:episodes.file'),
      render: (e) => (e.file ? (e.file.quality ?? t('title:episodes.hasFile')) : <Text size="sm" c="var(--parlarr-text-dimmed)">{t('title:episodes.noFile')}</Text>),
    },
    { key: 'generation', header: t('title:episodes.generation'), render: (e) => (e.generation ? <StatusBadge domain="generationStatus" value={e.generation} /> : '—') },
    { key: 'textTrack', header: t('title:episodes.textTrack'), render: (e) => (e.textTrack ? <StatusBadge domain="textTrack" value={e.textTrack} /> : '—') },
    {
      key: 'actions',
      header: t('common:table.rowActions'),
      render: (e) =>
        e.file ? (
          <Group gap={4} wrap="nowrap">
            <Button size="compact-xs" variant="subtle" leftSection={<IconPlayerPlay size={12} />} onClick={() => onGenerate(e)} aria-label={t('title:episodes.generateEpisode', { number: e.episodeNumber })}>
              {t('title:actions.generate')}
            </Button>
            <Anchor component={Link} to={`/series/${seriesId}/files/${e.file.id}`} size="xs" aria-label={t('title:episodes.detailsOf', { number: e.episodeNumber })}>
              {t('title:episodes.details')}
            </Anchor>
          </Group>
        ) : null,
    },
  ];
  return <DataTable caption={t('title:episodes.caption')} columns={columns} rows={episodes} rowKey={(e) => e.id} />;
}

function SeasonControl({ season }: { season: SeasonResource }) {
  const { t } = useTranslation();
  const label = t('title:seasons.generated', { generated: season.generatedCount, count: season.fileCount });
  return (
    <Group gap="sm" wrap="wrap" justify="space-between" w="100%" pr="sm">
      <Group gap="xs" wrap="nowrap">
        <Tooltip label={t(season.monitored ? 'title:header.monitored' : 'title:header.unmonitored')}>
          <span role="img" aria-label={t(season.monitored ? 'title:header.monitored' : 'title:header.unmonitored')} style={{ display: 'inline-flex' }}>
            {season.monitored ? <IconBookmark size={16} /> : <IconBookmarkOff size={16} />}
          </span>
        </Tooltip>
        <Text fw={600}>{season.seasonNumber === 0 ? t('title:seasons.specials') : t('title:seasons.season', { number: season.seasonNumber })}</Text>
      </Group>
      <Group gap="xs" wrap="nowrap">
        <Progress.Root w={96} size={6} style={{ background: 'var(--parlarr-border)' }}>
          <Progress.Section value={season.fileCount ? (season.generatedCount / season.fileCount) * 100 : 0} color="var(--parlarr-success)" aria-label={label} />
        </Progress.Root>
        <Text size="xs" c="var(--parlarr-text-secondary)">
          {label}
        </Text>
      </Group>
    </Group>
  );
}

export function SeriesPage() {
  const { t } = useTranslation();
  const id = Number(useParams().seriesId);
  const names = useNames();
  const series = useSeries(id);
  // The dialogs stay mounted (closed), so closing one returns focus to its opener.
  const [dialog, setDialog] = useState<{ subject: string; targets: GenerateTargets; estimateTargets?: GenerateTargets; hasOutputs: boolean; opened: boolean } | null>(null);
  const [overrides, setOverrides] = useState(false);
  const [expanded, setExpanded] = useState<string[] | null>(null);
  const title = series.data;
  const paths = (title?.episodes ?? []).flatMap((e) => (e.file ? [e.file.path] : []));
  const history = useFileHistory(paths);
  if (!title) return <TitleState pageId="title-series" kind="series" error={series.error} onRetry={() => void series.refetch()} />;
  const seasons = [...title.seasons].sort((a, b) => b.seasonNumber - a.seasonNumber);
  const open = expanded ?? (seasons[0] ? [String(seasons[0].seasonNumber)] : []);
  const allOpen = open.length === seasons.length;
  const generateSeries = () => setDialog({ subject: title.title, targets: { seriesIds: [id] }, hasOutputs: seasons.some((s) => s.generatedCount > 0), opened: true });
  const generateSeason = (season: (typeof seasons)[number]) =>
    setDialog({
      subject: t('title:seasons.subject', { title: title.title, number: season.seasonNumber }),
      targets: { seriesIds: [id], seasonNumber: season.seasonNumber },
      estimateTargets: { episodeIds: title.episodes.filter((e) => e.seasonNumber === season.seasonNumber && e.file).map((e) => e.id) },
      hasOutputs: season.generatedCount > 0,
      opened: true,
    });
  return (
    <Page
      pageId="title-series"
      title={title.title}
      toolbar={
        <PageToolbar
          refreshing={series.isFetching}
          actions={[
            { key: 'generate', label: t('title:actions.generateSeries'), icon: IconPlayerPlay, onClick: generateSeries },
            { key: 'overrides', label: t('title:actions.editOverrides'), icon: IconAdjustments, onClick: () => setOverrides(true) },
            {
              key: 'expand',
              label: t(allOpen ? 'title:actions.collapseAll' : 'title:actions.expandAll'),
              icon: allOpen ? IconArrowsMinimize : IconArrowsMaximize,
              onClick: () => setExpanded(allOpen ? [] : seasons.map((s) => String(s.seasonNumber))),
            },
          ]}
        />
      }
    >
      <TitleHeader title={title} names={names} onEditLanguage={() => setOverrides(true)} />
      <Stack gap="md">
        <Section title={t('title:sections.seasons')}>
          {seasons.length === 0 ? (
            <Text size="sm" c="var(--parlarr-text-secondary)">
              {t('title:seasons.none')}
            </Text>
          ) : (
            <Accordion multiple value={open} onChange={setExpanded} variant="separated" chevronPosition="left">
              {seasons.map((season) => (
                <Accordion.Item key={season.seasonNumber} value={String(season.seasonNumber)}>
                  <Group wrap="nowrap" gap={0}>
                    <Accordion.Control>
                      <SeasonControl season={season} />
                    </Accordion.Control>
                    <Button
                      size="compact-sm"
                      variant="subtle"
                      mr="xs"
                      disabled={season.fileCount === 0}
                      onClick={() => generateSeason(season)}
                      aria-label={t('title:seasons.generateSeason', { number: season.seasonNumber })}
                    >
                      <IconPlayerPlay size={16} />
                    </Button>
                  </Group>
                  <Accordion.Panel>
                    <EpisodeTable
                      seriesId={id}
                      episodes={title.episodes.filter((e) => e.seasonNumber === season.seasonNumber)}
                      onGenerate={(e) => setDialog({ subject: t('title:episodes.subject', { title: title.title, season: e.seasonNumber, number: e.episodeNumber }), targets: { episodeIds: [e.id] }, hasOutputs: e.generation === 'generated' || e.generation === 'out_of_date', opened: true })}
                    />
                  </Accordion.Panel>
                </Accordion.Item>
              ))}
            </Accordion>
          )}
        </Section>
        <Group gap="xs" c="var(--parlarr-text-secondary)">
          <IconInfoCircle size={16} aria-hidden />
          <Text size="sm">{t('title:cost.seriesSpent', { cost: formatUsd(title.costUsd) })}</Text>
        </Group>
        <HistorySection jobs={history.data?.records ?? []} loading={history.isLoading} error={history.error} onRetry={() => void history.refetch()} />
      </Stack>
      <GenerateDialog
        opened={!!dialog?.opened}
        onClose={() => setDialog((d) => d && { ...d, opened: false })}
        subject={dialog?.subject ?? ''}
        targets={dialog?.targets ?? {}}
        estimateTargets={dialog?.estimateTargets}
        hasOutputs={dialog?.hasOutputs}
        language={title.effectiveLanguage}
      />
      <OverridesModal key={`${title.languageOverride}|${title.layoutOverride}`} opened={overrides} onClose={() => setOverrides(false)} kind="series" title={title} />
    </Page>
  );
}

export function EpisodeFilePage() {
  const { t } = useTranslation();
  const params = useParams();
  const seriesId = Number(params.seriesId);
  const fileId = Number(params.mediaFileId);
  const series = useSeries(seriesId);
  const file = useMediaFile(fileId);
  const title = series.data;
  const detail = file.data;
  const episode = title?.episodes.find((e) => e.file?.id === fileId);
  const files = useFileActions({ kind: 'series', title, detail, subject: detail?.displayTitle ?? '', targets: { mediaFileIds: [fileId] } });
  if (!title || !detail) {
    const error = series.error ?? file.error;
    return <TitleState pageId="title-file" kind="file" error={error} onRetry={() => void (series.error ? series.refetch() : file.refetch())} />;
  }
  return (
    <Page pageId="title-file" title={detail.displayTitle} toolbar={<PageToolbar actions={files.actions} refreshing={file.isFetching} />}>
      <Box component="nav" aria-label={t('title:breadcrumb')} mb="md">
        <Breadcrumbs separator="›">
        <Anchor component={Link} to={`/series/${seriesId}`} size="sm">
          {title.title}
        </Anchor>
        {episode && (
          <Text size="sm" c="var(--parlarr-text-secondary)">
            {t('title:seasons.season', { number: episode.seasonNumber })}
          </Text>
        )}
        <Text size="sm" aria-current="page">
          {detail.displayTitle}
        </Text>
        </Breadcrumbs>
      </Box>
      {(episode?.generation || episode?.textTrack) && (
        <Group gap={4} wrap="wrap" mb="md" data-testid="file-badges">
          {episode.generation && <StatusBadge domain="generationStatus" value={episode.generation} />}
          {episode.textTrack && <StatusBadge domain="textTrack" value={episode.textTrack} />}
        </Group>
      )}
      <ActiveJobs jobs={detail.jobs} />
      <FileSections detail={detail} language={title.effectiveLanguage} onReprobe={files.reprobe} reprobing={files.reprobing} />
      {files.modals}
    </Page>
  );
}
