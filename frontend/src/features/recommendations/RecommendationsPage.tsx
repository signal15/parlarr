import { ActionIcon, Box, Group, Input, Popover, SegmentedControl, Select, Slider, Stack, Text } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconFilter, IconListCheck, IconRefresh, IconSparkles, IconWorld } from '@tabler/icons-react';
import { useState } from 'react';
import { Trans, useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { LanguageBadge } from '../../components/LanguageBadge';
import { Page } from '../../components/Page';
import { PageToolbar, type ToolbarAction } from '../../components/PageToolbar';
import { RelativeTime } from '../../components/RelativeTime';
import { useListParams, useSelection } from '../activity/ui';
import { useLanguages } from '../settings/queries';
import {
  announceGenerate,
  recommendationKey,
  useGenerate,
  useLanguageSettings,
  useLibraryConnections,
  useRecommendations,
  useRefreshNow,
  useRefreshTask,
  type Recommendation,
} from './data';
import { GenerateConfirm } from './GenerateConfirm';
import { EstimateCell, FlagBadges, GenerateCell, ScoreCell, SelectionBar, TitleCell } from './parts';
import classes from './recommendations.module.css';

const FILTER_KEYS = ['language', 'kind', 'minScore', 'connectionId'];

/** Opens the job drawer (`?job=<id>`, D-U4) from a toast. */
function useOpenJob() {
  const [, setSearch] = useSearchParams();
  return (id: number) =>
    setSearch((current) => {
      const next = new URLSearchParams(current);
      next.set('job', String(id));
      return next;
    });
}

/**
 * Recommendations (03-ui.md §5.7): ranked titles worth generating, each score explained, cost and
 * time estimated; one-click Generate per row and bulk Generate through `GenerateConfirm`.
 */
export function RecommendationsPage() {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const list = useListParams();
  const filters = Object.fromEntries(FILTER_KEYS.map((key) => [key, list.value(key) || undefined]));
  const params = { ...list.apiParams, ...filters };
  const query = useRecommendations(params);
  const languages = useLanguages();
  const settings = useLanguageSettings();
  const connections = useLibraryConnections();
  const task = useRefreshTask();
  const refresh = useRefreshNow();
  const generate = useGenerate();
  const openJob = useOpenJob();
  const rows = query.data?.records;
  const select = useSelection(rows);
  const [queued, setQueued] = useState<Set<string>>(new Set());
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<Recommendation[] | null>(null);
  const [minScore, setMinScore] = useState<number>(Number(list.value('minScore')) || 0);

  const learning = settings.data?.learningLanguages ?? [];
  const nameOf = (code: string) => languages.data?.find((l) => l.code === code)?.name ?? code;
  const markQueued = (items: Recommendation[]) => setQueued((current) => new Set([...current, ...items.map(recommendationKey)]));

  const generateOne = (r: Recommendation) => {
    const key = recommendationKey(r);
    setBusyKey(key);
    generate.mutate(
      { [r.titleKind === 'movie' ? 'movieIds' : 'seriesIds']: [r.titleId], language: r.language, priority: 0 },
      {
        onSuccess: (result) => {
          if (result.jobs.length) markQueued([r]);
          announceGenerate(result, openJob);
        },
        onSettled: () => setBusyKey(null),
      },
    );
  };

  const columns: Column<Recommendation>[] = [
    { key: 'title', header: t('recommendations:columns.title'), primary: true, render: (r) => <TitleCell r={r} /> },
    { key: 'language', header: t('recommendations:columns.language'), render: (r) => <LanguageBadge code={r.language} name={nameOf(r.language)} /> },
    { key: 'score', header: t('recommendations:columns.score'), width: 140, render: (r) => <ScoreCell score={r.score} factors={r.factors} /> },
    { key: 'estimate', header: t('recommendations:columns.estimate'), render: (r) => <EstimateCell estimate={r.estimate} /> },
    { key: 'status', header: t('recommendations:columns.status'), lowPriority: true, render: (r) => <FlagBadges flags={r.flags} /> },
    {
      key: 'action',
      header: t('recommendations:columns.action'),
      width: 120,
      render: (r) => (
        <GenerateCell r={r} queued={queued.has(recommendationKey(r))} busy={busyKey === recommendationKey(r)} onGenerate={() => generateOne(r)} />
      ),
    },
  ];

  const actions: ToolbarAction[] = [
    { key: 'refresh', label: t('recommendations:toolbar.refresh'), icon: IconRefresh, onClick: () => refresh.mutate(), loading: refresh.isPending },
    { key: 'select', label: t(select.active ? 'recommendations:toolbar.selectDone' : 'recommendations:toolbar.select'), icon: IconListCheck, onClick: select.toggle },
  ];
  const activeFilters = FILTER_KEYS.filter((key) => list.value(key)).length;
  const filtered = activeFilters > 0;
  // One label plus one control row per filter, so the labels share a baseline; 40 px+ touch
  // targets on mobile (03-ui.md section 12), where the filters sit in the toolbar's popover.
  const size = mobile ? 'md' : 'sm';
  const row = mobile ? 42 : 36;
  const width = mobile ? '100%' : 180;
  const comboboxProps = { withinPortal: !mobile }; // inside the popover: a click on an option stays inside it
  const filterControls = (
    <>
      <Select
        size={size}
        w={width}
        label={t('recommendations:filters.language')}
        placeholder={t('recommendations:filters.allLanguages')}
        clearable
        comboboxProps={comboboxProps}
        value={list.value('language') || null}
        onChange={(value) => list.update({ language: value })}
        data={learning.map((l) => ({ value: l.code, label: nameOf(l.code) }))}
      />
      <Input.Wrapper size={size} label={t('recommendations:filters.kind')} labelElement="div" labelProps={{ id: 'recommendations-kind' }}>
        <Box h={row} display="flex" style={{ alignItems: 'center' }}>
          <SegmentedControl
            size={size}
            fullWidth={mobile}
            styles={{ root: { height: row }, label: { height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' } }}
            w={mobile ? '100%' : undefined}
            aria-labelledby="recommendations-kind"
            value={list.value('kind') || 'all'}
            onChange={(value) => list.update({ kind: value === 'all' ? null : value })}
            data={(['all', 'movie', 'series'] as const).map((value) => ({ value, label: t(`recommendations:filters.kinds.${value}`) }))}
          />
        </Box>
      </Input.Wrapper>
      <Input.Wrapper
        size={size}
        className={classes.slider}
        w={mobile ? '100%' : undefined}
        label={t('recommendations:filters.minScoreValue', { value: minScore })}
        labelElement="div"
        labelProps={{ id: 'recommendations-min-score' }}
      >
        <Box h={row} display="flex" style={{ alignItems: 'center' }}>
          <Slider
            w="100%"
            size={mobile ? 'lg' : 'md'}
            thumbSize={mobile ? 28 : 18}
            aria-labelledby="recommendations-min-score"
            min={0}
            max={100}
            step={5}
            value={minScore}
            onChange={setMinScore}
            onChangeEnd={(value) => list.update({ minScore: value || null })}
            label={null}
            color="var(--parlarr-accent)"
            thumbLabel={t('recommendations:filters.minScore')}
          />
        </Box>
      </Input.Wrapper>
      {(connections.data?.length ?? 0) > 1 && (
        <Select
          size={size}
          w={width}
          label={t('recommendations:filters.connection')}
          placeholder={t('recommendations:filters.allConnections')}
          clearable
          comboboxProps={comboboxProps}
          value={list.value('connectionId') || null}
          onChange={(value) => list.update({ connectionId: value })}
          data={(connections.data ?? []).map((c) => ({ value: String(c.id), label: c.name }))}
        />
      )}
    </>
  );
  const selectedRows = (rows ?? []).filter((r) => select.ids.includes(r.id));

  const empty = filtered ? (
    <EmptyState
      icon={IconSparkles}
      title={t('recommendations:empty.filtered.title')}
      description={t('recommendations:empty.filtered.body')}
      action={{
        label: t('common:actions.clearFilters'),
        onClick: () => {
          setMinScore(0);
          list.update(Object.fromEntries(FILTER_KEYS.map((key) => [key, null])));
        },
      }}
    />
  ) : settings.data && learning.length === 0 ? (
    <EmptyState
      icon={IconWorld}
      title={t('recommendations:empty.noLearning.title')}
      description={t('recommendations:empty.noLearning.body')}
      action={{ label: t('recommendations:empty.noLearning.action'), to: '/settings/languages' }}
    />
  ) : (
    <EmptyState
      icon={IconSparkles}
      title={t('recommendations:empty.none.title')}
      description={t('recommendations:empty.none.body')}
      action={{ label: t('recommendations:empty.none.action'), onClick: () => refresh.mutate() }}
    >
      <Text size="xs" c="var(--parlarr-text-dimmed)">
        {task.data?.lastFinishedAt ? (
          <Trans i18nKey="recommendations:empty.none.refreshed" components={{ when: <RelativeTime value={task.data.lastFinishedAt} /> }} />
        ) : (
          t('recommendations:empty.none.never')
        )}
      </Text>
    </EmptyState>
  );

  return (
    <Page
      pageId="recommendations"
      title={t('recommendations:titles.recommendations')}
      toolbar={
        <PageToolbar actions={actions} refreshing={query.isFetching && !query.isLoading}>
          {mobile && (
            <Popover position="bottom-end" width={300} trapFocus shadow="md">
              <Popover.Target>
                <ActionIcon
                  className={classes.filterButton}
                  variant="subtle"
                  color="gray"
                  size={40}
                  aria-label={t('recommendations:toolbar.filtersActive', { count: activeFilters })}
                >
                  <IconFilter size={20} stroke={1.6} />
                  {activeFilters > 0 && (
                    <span className={classes.filterCount} aria-hidden>
                      {activeFilters}
                    </span>
                  )}
                </ActionIcon>
              </Popover.Target>
              <Popover.Dropdown>
                <Stack gap="sm">{filterControls}</Stack>
              </Popover.Dropdown>
            </Popover>
          )}
        </PageToolbar>
      }
    >
      {!mobile && (
        <Group className={classes.filters} gap="sm" wrap="wrap" align="flex-end">
          {filterControls}
        </Group>
      )}
      <Box>
        <DataTable
          caption={t('recommendations:titles.recommendations')}
          columns={columns}
          rows={rows}
          rowKey={(r) => r.id}
          loading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
          selection={select.selection}
          paging={list.paging(query.data?.totalRecords ?? 0)}
          empty={empty}
        />
        {select.active && (
          <SelectionBar count={select.ids.length} onGenerate={() => setConfirming(selectedRows)} onExit={select.stop} />
        )}
      </Box>
      {confirming && (
        <GenerateConfirm
          items={confirming}
          onClose={() => setConfirming(null)}
          onDone={(result) => {
            markQueued(confirming);
            setConfirming(null);
            select.stop();
            announceGenerate(result, openJob);
          }}
        />
      )}
    </Page>
  );
}
