import { Badge, Button, CloseButton, Group, Modal, Select, Stack, TextInput } from '@mantine/core';
import { useDebouncedValue, useHotkeys, useMediaQuery } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconListCheck, IconMovie, IconPlayerPlay, IconPlugConnected, IconRefresh, IconRefreshDot, IconSearch } from '@tabler/icons-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';
import { api } from '../../api/client';
import { keys } from '../../api/keys';
import type { UiSettings } from '../../api/shell-types';
import { DataTable, PagingFooter } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { GenerateDialog, type GenerateTargets } from '../../components/GenerateDialog';
import { LoadingState } from '../../components/LoadingState';
import { Page } from '../../components/Page';
import { PageToolbar, type ToolbarAction } from '../../components/PageToolbar';
import { ViewSwitcher, type LibraryView } from '../../components/ViewSwitcher';
import { readStored, writeStored } from '../../lib/storage';
import { useUiSettings, useUiSettingsLoaded } from '../../lib/uiSettings';
import { BulkBar, useListParams, useSelection } from '../activity/ui';
import { useLanguages } from '../settings/queries';
import { SourcePriorityModal } from '../settings/widgets/source-priority';
import type { ConnectionResource } from '../settings/types';
import { FilterMenu, FILTER_KEYS, FLAG_FILTERS, OptionsMenu, POSTER_SIZES, SortMenu, type Filters, type PosterSize } from './controls';
import { flagsOf, LAYOUTS, resourceOf, type LayoutMode, useEditTitles, useSyncLibrary, useTitleList, type Kind, type TitleResource } from './data';
import { OverviewList, PosterGrid, tableColumns, type ItemSelection } from './views';
import classes from './library.module.css';

const VIEWS: LibraryView[] = ['poster', 'table', 'overview'];
/** The editor API takes at most 1000 ids (02-contracts.md §13.2). */
export const MAX_SELECTION = 1000;

/**
 * View of a list page: `?view=` wins, then this page's last choice (localStorage), then the
 * `ui.libraryView` default. A choice is written to all three (03-ui.md §6.1, acceptance 3).
 */
export function useLibraryView(resource: string): [LibraryView, (view: LibraryView) => void] {
  const [params, setParams] = useSearchParams();
  const ui = useUiSettings();
  const loaded = useUiSettingsLoaded();
  const queryClient = useQueryClient();
  const storageKey = `parlarr.view.${resource}`;
  const raw = params.get('view') as LibraryView | null;
  const stored = readStored<LibraryView | null>(storageKey, null);
  const view = raw && VIEWS.includes(raw) ? raw : stored && VIEWS.includes(stored) ? stored : ui.libraryView;
  const set = (next: LibraryView) => {
    writeStored(storageKey, next);
    setParams(
      (current) => {
        const updated = new URLSearchParams(current);
        updated.set('view', next);
        return updated;
      },
      { replace: true },
    );
    if (loaded && loaded.libraryView !== next) {
      api
        .put<UiSettings>('/settings/ui', { ...loaded, libraryView: next })
        .then((saved) => queryClient.setQueryData(keys.settings('ui'), saved))
        .catch(() => undefined); // the local choice still applies
    }
  };
  return [view, set];
}

interface DialogState {
  opened: boolean;
  subject: string;
  targets: GenerateTargets;
  language?: string | null;
  hasOutputs: boolean;
}

const hasOutputs = (title: TitleResource) => ['generated', 'out_of_date'].includes(flagsOf(title)?.generation ?? '');

/** Movies and Series (03-ui.md §5.3, §6): poster/table/overview, filters, sort, search, bulk. */
export function LibraryPage({ kind }: { kind: Kind }) {
  const { t } = useTranslation();
  const resource = resourceOf(kind);
  const mobile = useMediaQuery('(max-width: 48em)');
  const list = useListParams();
  const [view, setView] = useLibraryView(resource);
  const [posterSize, setPosterSize] = useState<PosterSize>(() => readStored(`parlarr.posterSize.${resource}`, 'm'));
  const [hidden, setHidden] = useState<string[]>(() => readStored(`parlarr.columns.${resource}`, []));
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [overrideField, setOverrideField] = useState<'language' | 'layout' | null>(null);
  const [overrideValue, setOverrideValue] = useState<string | null>(null);
  const [priorityOpen, setPriorityOpen] = useState(false);
  // One value state serves both fields, so it is reset on every open and close: a cancelled
  // language choice must never be sent as a layout (or the reverse).
  const openOverride = (field: 'language' | 'layout') => {
    setOverrideValue(null);
    setOverrideField(field);
  };
  const closeOverride = () => {
    setOverrideField(null);
    setOverrideValue(null);
  };
  const urlSearch = list.value('search');
  const [searchText, setSearchText] = useState(urlSearch);
  const [debounced] = useDebouncedValue(searchText, 300);

  const filters: Filters = Object.fromEntries(FILTER_KEYS.map((k) => [k, list.value(k) || undefined]).filter(([, v]) => v));
  const sort = list.sort ?? { key: 'sortTitle', direction: 'asc' as const };
  const params = { ...list.apiParams, sortKey: sort.key, sortDirection: sort.direction, search: urlSearch || undefined, ...filters };
  const query = useTitleList(kind, params);
  const rows = query.data?.records;
  const select = useSelection(rows);
  const languages = useLanguages();
  const connections = useQuery({
    queryKey: keys.connections({ category: 'library' }),
    queryFn: ({ signal }) => api.get<ConnectionResource[]>('/connections', { category: 'library' }, signal),
  });
  const sync = useSyncLibrary();
  const edit = useEditTitles(kind);

  // The top search's "Search movies for …" changes the URL: follow it (state adjusted while
  // rendering, as React recommends over an effect).
  const [seenSearch, setSeenSearch] = useState(urlSearch);
  if (seenSearch !== urlSearch) {
    setSeenSearch(urlSearch);
    setSearchText(urlSearch);
  }
  useEffect(() => {
    if (debounced.trim() === urlSearch) return;
    list.update({ search: debounced.trim() });
    select.keep([]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);
  useHotkeys([['shift+S', () => select.toggle()]]);

  const names = new Map((languages.data ?? []).map((l) => [l.code, l.name]));
  const filtered = Boolean(urlSearch) || Object.keys(filters).length > 0;
  const hasFlags = Boolean(rows?.some((r) => r.flags)) || FLAG_FILTERS.some((k) => filters[k]);
  const columns = tableColumns(t, kind, names, hasFlags);
  const ownKind = kind === 'movie' ? 'radarr' : 'sonarr';
  const libraryConnections = (connections.data ?? []).filter((c) => c.kind === ownKind);

  // Sort, filter and search changes go back to page 1 (useListParams) and clear the selection.
  const onSort = (key: string) => {
    list.onSort(key);
    select.keep([]);
  };
  const setFilters = (next: Filters) => {
    list.update(Object.fromEntries(FILTER_KEYS.map((k) => [k, next[k] ?? null])));
    select.keep([]);
  };
  const toggle = (id: number, range: boolean) => {
    if (!select.ids.includes(id) && select.ids.length >= MAX_SELECTION) {
      notifications.show({ color: 'yellow', message: t('library:bulk.limit', { count: MAX_SELECTION }) });
      return;
    }
    select.selection?.onToggle(id, range);
  };
  const itemSelection: ItemSelection = { active: select.active, selected: new Set(select.ids), toggle };
  /** `titles`: the rows of `ids` on this page (a selection can span pages). */
  const openGenerate = (ids: number[], titles: TitleResource[]) => {
    const one = ids.length === 1 && titles.length === 1 ? titles[0] : null;
    setDialog({
      opened: true,
      subject: one ? one.title : t(`library:bulk.subject.${kind}`, { count: ids.length }),
      targets: kind === 'movie' ? { movieIds: ids } : { seriesIds: ids },
      language: one?.effectiveLanguage,
      hasOutputs: titles.some(hasOutputs),
    });
  };
  const generateOne = (title: TitleResource) => openGenerate([title.id], [title]);

  const actions: ToolbarAction[] = [
    { key: 'sync', label: t('library:toolbar.sync'), icon: IconRefresh, onClick: () => sync.mutate(false), loading: sync.isPending && sync.variables === false },
    { key: 'fullSync', label: t('library:toolbar.fullSync'), icon: IconRefreshDot, onClick: () => sync.mutate(true), loading: sync.isPending && sync.variables === true },
    { key: 'select', label: t(select.active ? 'library:toolbar.selectDone' : 'library:toolbar.select'), icon: IconListCheck, onClick: select.toggle },
  ];

  const filterChips = FILTER_KEYS.filter((k) => filters[k]).map((k) => {
    const value = filters[k] as string;
    const shown =
      k === 'connectionId'
        ? (libraryConnections.find((c) => String(c.id) === value)?.name ?? value)
        : k === 'language'
          ? (names.get(value) ?? value)
          : k === 'monitored'
            ? t(value === 'true' ? 'library:filters.monitoredOnly' : 'library:filters.unmonitoredOnly')
            : k === 'flag'
              ? t(`library:filters.flagValues.${value}`)
              : t(`enums:${k === 'textTrack' ? 'textTrack' : 'generationStatus'}.${value}`, { defaultValue: value });
    // A badge with a real close button: Mantine's Pill hides its remove button from keyboards.
    return (
      <Badge
        key={k}
        variant="light"
        radius="sm"
        tt="none"
        size="lg"
        fw={500}
        pr={2}
        rightSection={
          <CloseButton
            size="xs"
            onClick={() => setFilters({ ...filters, [k]: undefined })}
            aria-label={t('library:filters.remove', { filter: t(`library:filters.${k}`) })}
          />
        }
      >
        {t('library:filters.chip', { filter: t(`library:filters.${k}`), value: shown })}
      </Badge>
    );
  });

  const clear = () => {
    setSearchText('');
    list.clear();
    select.keep([]);
  };
  let empty;
  if (filtered) {
    empty = <EmptyState icon={IconSearch} title={t('library:empty.filtered.title')} description={t('library:empty.filtered.body')} action={{ label: t('common:actions.clearFilters'), onClick: clear }} />;
  } else if (connections.data && libraryConnections.length === 0) {
    empty = (
      <EmptyState
        icon={IconPlugConnected}
        title={t(`library:empty.noConnection.${kind}.title`)}
        description={t(`library:empty.noConnection.${kind}.body`)}
        action={{ label: t(`library:empty.noConnection.${kind}.action`), to: '/settings/connect' }}
      />
    );
  } else {
    empty = <EmptyState icon={IconMovie} title={t(`library:empty.noTitles.${kind}.title`)} description={t('library:empty.noTitles.body')} action={{ label: t('library:toolbar.sync'), onClick: () => sync.mutate(false) }} />;
  }

  const paging = list.paging(query.data?.totalRecords ?? 0);
  let body;
  if (query.error) body = <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  else if (!rows) body = <LoadingState variant={view === 'poster' ? 'posters' : 'table'} />;
  else if (view === 'table') {
    body = (
      <div className={classes.titleTable}>
        <DataTable
        caption={t(`library:title.${kind}`)}
        columns={columns}
        hiddenColumns={mobile ? [...hidden, ...columns.filter((c) => c.lowPriority).map((c) => c.key)] : hidden}
        rows={rows}
        rowKey={(r) => r.id}
        sort={sort}
        onSort={onSort}
        selection={select.selection && { ...select.selection, onToggle: (key, range) => toggle(key as number, range) }}
        paging={paging}
        rowActions={[{ key: 'generate', label: t('library:actions.generate'), icon: IconPlayerPlay, onClick: generateOne }]}
        empty={empty}
        />
      </div>
    );
  } else if (rows.length === 0) body = empty;
  else {
    body = (
      <Stack gap="md">
        {view === 'poster' ? (
          <PosterGrid kind={kind} rows={rows} selection={itemSelection} size={mobile ? 110 : POSTER_SIZES[posterSize]} onGenerate={generateOne} />
        ) : (
          <OverviewList kind={kind} rows={rows} selection={itemSelection} names={names} onGenerate={generateOne} />
        )}
        <PagingFooter paging={paging} />
      </Stack>
    );
  }

  const overrideData =
    overrideField === 'language'
      ? (languages.data ?? []).map((l) => ({ value: l.code, label: `${l.name} (${l.code})` }))
      : LAYOUTS.map((v) => ({ value: v, label: t(`enums:layout.${v}`) }));

  return (
    <Page
      pageId={`library-${resource}`}
      title={t(`library:title.${kind}`)}
      toolbar={
        <PageToolbar actions={actions} refreshing={query.isFetching && !query.isLoading}>
          <ViewSwitcher value={view} onChange={setView} />
          <SortMenu kind={kind} sort={sort} hasFlags={hasFlags} onSort={onSort} />
          <FilterMenu
            filters={filters}
            onChange={setFilters}
            showFlags={hasFlags}
            connections={libraryConnections.map((c) => ({ value: String(c.id), label: c.name }))}
            languages={(languages.data ?? []).map((l) => ({ value: l.code, label: l.name }))}
          />
          {!mobile && (
            <OptionsMenu
              view={view}
              posterSize={posterSize}
              onPosterSize={(size) => {
                setPosterSize(size);
                writeStored(`parlarr.posterSize.${resource}`, size);
              }}
              columns={columns}
              hidden={hidden}
              onToggleColumn={(key) => {
                const next = hidden.includes(key) ? hidden.filter((k) => k !== key) : [...hidden, key];
                setHidden(next);
                writeStored(`parlarr.columns.${resource}`, next);
              }}
            />
          )}
        </PageToolbar>
      }
    >
      <Group mb="md" gap="sm" wrap="wrap" align="center">
        <TextInput
          size="xs"
          w={mobile ? '100%' : 260}
          leftSection={<IconSearch size={14} aria-hidden />}
          aria-label={t(`library:search.${kind}`)}
          placeholder={t(`library:search.${kind}`)}
          value={searchText}
          onChange={(e) => setSearchText(e.currentTarget.value)}
        />
        {filterChips}
        {filtered && (
          <Button size="compact-xs" variant="subtle" color="gray" onClick={clear}>
            {t('common:actions.clearFilters')}
          </Button>
        )}
      </Group>
      {body}
      {select.active && (
        <div className={classes.bulkSticky}>
        <BulkBar
          count={select.ids.length}
          label={t(`library:bulk.selected.${kind}`, { count: select.ids.length })}
          busy={edit.isPending}
          onClear={select.stop}
          actions={[
            { key: 'page', label: t('library:bulk.selectPage'), always: true, onClick: () => select.selection?.onTogglePage(true) },
            { key: 'none', label: t('library:bulk.clearSelection'), always: true, onClick: () => select.keep([]) },
            { key: 'generate', label: t('library:bulk.generate'), onClick: () => openGenerate(select.ids, (rows ?? []).filter((r) => select.ids.includes(r.id))) },
            { key: 'language', label: t('library:bulk.setLanguage'), onClick: () => openOverride('language') },
            { key: 'layout', label: t('library:bulk.setLayout'), onClick: () => openOverride('layout') },
            { key: 'priority', label: t('sources:bulk.setPriority'), onClick: () => setPriorityOpen(true) },
            {
              key: 'clear',
              label: t('library:bulk.clearOverrides'),
              onClick: () => edit.mutate({ ids: select.ids, languageOverride: null, layoutOverride: null, sourcePriorityOverride: null }),
            },
          ]}
        />
        </div>
      )}
      {/* Always mounted (closed), so closing returns focus to the opener. */}
      <GenerateDialog
        opened={!!dialog?.opened}
        onClose={() => setDialog((d) => d && { ...d, opened: false })}
        subject={dialog?.subject ?? ''}
        targets={dialog?.targets ?? {}}
        language={dialog?.language}
        hasOutputs={dialog?.hasOutputs}
      />
      <SourcePriorityModal
        opened={priorityOpen}
        onClose={() => setPriorityOpen(false)}
        help={t('sources:bulk.help', { count: select.ids.length })}
        saving={edit.isPending}
        onSave={(value) => edit.mutate({ ids: select.ids, sourcePriorityOverride: value }, { onSuccess: () => setPriorityOpen(false) })}
      />
      <Modal
        opened={overrideField !== null}
        onClose={closeOverride}
        title={t(`library:bulk.${overrideField === 'layout' ? 'setLayout' : 'setLanguage'}`)}
        centered
        fullScreen={mobile}
        radius="lg"
        closeButtonProps={{ 'aria-label': t('common:actions.close') }}
      >
        <Stack gap="md">
          <Select
            label={t(`library:bulk.${overrideField === 'layout' ? 'layoutLabel' : 'languageLabel'}`)}
            description={t('library:bulk.overrideHelp', { count: select.ids.length })}
            data={overrideData}
            value={overrideValue}
            onChange={setOverrideValue}
            searchable={overrideField === 'language'}
            placeholder={t('library:bulk.noOverride')}
            clearable
          />
          <Group justify="flex-end" gap="sm">
            <Button variant="default" onClick={closeOverride}>
              {t('common:actions.cancel')}
            </Button>
            <Button
              loading={edit.isPending}
              onClick={() =>
                edit.mutate(
                  { ids: select.ids, ...(overrideField === 'layout' ? { layoutOverride: overrideValue as LayoutMode | null } : { languageOverride: overrideValue }) },
                  { onSuccess: closeOverride },
                )
              }
            >
              {t('common:actions.save')}
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Page>
  );
}
