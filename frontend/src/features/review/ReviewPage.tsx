import { Alert, Anchor, Button, Group, Pagination, SegmentedControl, Select, Stack, Text } from '@mantine/core';
import { useHotkeys, useMediaQuery } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconAlertTriangle, IconArrowLeft, IconChecks, IconFileOff, IconRefresh } from '@tabler/icons-react';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useBlocker, useLocation, type Location, useNavigate, useParams, useSearchParams } from 'react-router';
import { ApiError } from '../../api/client';
import { ConfirmModal } from '../../components/ConfirmModal';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { LoadingState } from '../../components/LoadingState';
import { Page } from '../../components/Page';
import { PageToolbar } from '../../components/PageToolbar';
import { errorMessage } from '../../lib/errors';
import { alertStyles } from '../../theme/tone';
import { useLanguages } from '../settings/queries';
import { CueCard } from './CueCard';
import { PAGE_SIZE, useCues, useCueSet, useOutputStyle, useRenderCueSet, type CueFilter } from './data';
import { isUnspaced, type CueResource } from './edit';
import classes from './review.module.css';

const LAYOUTS = ['inline', 'column', 'both'] as const;
const fileName = (path: string) => path.slice(path.lastIndexOf('/') + 1);

/** Focuses the next (`step` 1) or previous (-1) cue card: the `j` / `k` keys (03-ui.md §5.6). */
function moveFocus(step: 1 | -1) {
  const cards = [...document.querySelectorAll<HTMLElement>('[data-cue-card]')];
  const current = cards.findIndex((card) => card.contains(document.activeElement));
  const next = current === -1 ? cards[step > 0 ? 0 : cards.length - 1] : cards[current + step];
  next?.focus();
}

/**
 * Cue review editor `/cuesets/:cueSetId/review` (03-ui.md §5.6): flagged (or all) cues of one cue
 * set, each editable and saved on its own, then "Re-render" writes the edits into the outputs.
 */
export function ReviewPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  // The title page's review link passes its path, so Back returns there (filter and page changes
  // replace the history entry, so they never stand between the editor and the title).
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from;
  const mobile = useMediaQuery('(max-width: 48em)');
  const id = Number(useParams().cueSetId);
  const [params, setParams] = useSearchParams();
  const filter: CueFilter = params.get('filter') === 'all' ? 'all' : 'review';
  const page = Math.max(1, Math.floor(Number(params.get('page'))) || 1);
  const cueSet = useCueSet(id);
  const cues = useCues(id, filter, page);
  const style = useOutputStyle();
  const languages = useLanguages();
  const render = useRenderCueSet(id);
  const [layout, setLayout] = useState<string | null>(null);
  // Cards with unsaved edits. Cards report from their change handlers and the guards read this set
  // when a navigation or unload starts, so they are armed as soon as the handler returns, whatever
  // React has rendered by then (#149). `armed` only renders the `data-guard-armed` signal.
  const dirtyCards = useRef(new Set<number>());
  const [armed, setArmed] = useState(false);
  // Cues saved here stay on the page even when the edit took them off the review filter.
  const [kept, setKept] = useState<{ key: string; cues: Map<number, CueResource> }>({ key: '', cues: new Map() });
  const viewKey = `${id}/${filter}/${page}`;

  const onDirtyChange = useCallback((index: number, isDirty: boolean) => {
    if (isDirty) dirtyCards.current.add(index);
    else dirtyCards.current.delete(index);
    setArmed(dirtyCards.current.size > 0);
  }, []);
  const onSaved = useCallback((cue: CueResource) => setKept((k) => ({ key: viewKey, cues: new Map(k.key === viewKey ? k.cues : []).set(cue.index, cue) })), [viewKey]);

  const records = cues.data?.records;
  const shown = useMemo(() => {
    const byIndex = new Map((records ?? []).map((c) => [c.index, c]));
    if (kept.key === viewKey) for (const [index, cue] of kept.cues) if (!byIndex.has(index)) byIndex.set(index, cue);
    return [...byIndex.values()].sort((a, b) => a.index - b.index);
  }, [records, kept, viewKey]);

  useHotkeys([
    ['j', () => moveFocus(1)],
    ['k', () => moveFocus(-1)],
  ]);
  // Stable, so the router keeps the function it registered on mount.
  const blocker = useBlocker(
    useCallback(({ currentLocation, nextLocation }: { currentLocation: Location; nextLocation: Location }) => {
      if (dirtyCards.current.size === 0) return false;
      const view = (search: string) => {
        const p = new URLSearchParams(search);
        return `${p.get('filter')}/${p.get('page')}`;
      };
      return currentLocation.pathname !== nextLocation.pathname || view(currentLocation.search) !== view(nextLocation.search);
    }, []),
  );
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (dirtyCards.current.size > 0) event.preventDefault();
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, []);

  const setView = (next: { filter?: CueFilter; page?: number }) =>
    setParams((current) => {
      const updated = new URLSearchParams(current);
      updated.set('filter', next.filter ?? filter);
      updated.set('page', String(next.page ?? (next.filter ? 1 : page)));
      return updated;
    }, { replace: true, state: location.state });

  const rerender = () =>
    render.mutate(layout, {
      onSuccess: (ref) =>
        notifications.show({
          message: (
            <Stack gap={4}>
              <Text size="sm">{t(ref.created ? 'review:toast.rerenderQueued' : 'review:toast.rerenderRunning')}</Text>
              <Anchor component="button" type="button" size="sm" ta="start" onClick={() => navigate({ search: `?job=${ref.id}` })}>
                {t('review:toast.openJob')}
              </Anchor>
            </Stack>
          ),
        }),
      onError: (error) => notifications.show({ color: 'red', message: errorMessage(error, t), autoClose: false }),
    });

  const rerenderAction = { key: 'rerender', label: t('review:actions.rerender'), icon: IconRefresh, onClick: rerender, loading: render.isPending, disabled: !cueSet.data };
  const toolbar = (
    <PageToolbar
      refreshing={(cueSet.isFetching || cues.isFetching) && !!cues.data}
      actions={[
        { key: 'back', label: t(from ? 'review:actions.back' : 'review:actions.backLibrary'), icon: IconArrowLeft, onClick: () => navigate(from ?? '/movies') },
        // Mobile: an icon in the toolbar, its layout select under the toolbar.
        ...(mobile ? [rerenderAction] : []),
      ]}
    >
      <SegmentedControl
        size="xs"
        aria-label={t('review:filter.label')}
        value={filter}
        onChange={(value) => setView({ filter: value as CueFilter })}
        data={[
          { value: 'review', label: t('review:filter.review') },
          { value: 'all', label: t('review:filter.all') },
        ]}
      />
      {!mobile && (
        <Group gap="xs" wrap="nowrap">
          <LayoutSelect label={t('review:layout.label')} value={layout} onChange={setLayout} />
          <Button size="xs" variant="default" leftSection={<IconRefresh size={14} />} onClick={rerender} loading={render.isPending} disabled={!cueSet.data}>
            {rerenderAction.label}
          </Button>
        </Group>
      )}
    </PageToolbar>
  );

  // Full-page states only without data: a failed background refetch keeps the cards (and their
  // unsaved drafts) mounted and shows the error above them.
  if (!cueSet.data) {
    const notFound = cueSet.error instanceof ApiError && cueSet.error.status === 404;
    return (
      <Page pageId="review" title={t('review:pageTitle')} toolbar={toolbar}>
        {!cueSet.error ? (
          <LoadingState variant="detail" />
        ) : notFound ? (
          <EmptyState icon={IconFileOff} title={t('review:notFound.title')} description={t('review:notFound.body')} action={{ label: t('review:actions.backLibrary'), to: '/movies' }} />
        ) : (
          <ErrorState error={cueSet.error} onRetry={() => void cueSet.refetch()} />
        )}
      </Page>
    );
  }

  const set = cueSet.data;
  const language = (languages.data ?? []).find((l) => l.code === set.language);
  const outOfDate = set.editedAt !== null && (set.renderedAt === null || set.editedAt > set.renderedAt);
  const total = cues.data?.totalRecords ?? 0;

  const refetchError = cueSet.error ?? (cues.data ? cues.error : null);
  let body;
  // Cards build their draft from the language's script on mount, so they wait for the language
  // list: mounted earlier, a Chinese card would draft unspaced text and then read as dirty.
  if (!cues.data || languages.isPending) body = cues.error ? <ErrorState error={cues.error} onRetry={() => void cues.refetch()} section /> : <LoadingState variant="detail" />;
  else if (shown.length === 0 && filter === 'review')
    body = <EmptyState icon={IconChecks} title={t('review:empty.title')} description={t('review:empty.body')} action={{ label: t('review:actions.showAll'), onClick: () => setView({ filter: 'all' }) }} />;
  else
    body = (
      <Stack gap="md" data-guard-armed={armed || undefined}>
        {shown.map((cue) => (
          <CueCard
            key={cue.index}
            cue={cue}
            unspaced={isUnspaced(language?.script)}
            rtl={language?.rtl ?? false}
            transliterated={language?.needsTransliteration ?? false}
            style={style.data}
            onDirtyChange={onDirtyChange}
            onSaved={onSaved}
          />
        ))}
        {total > PAGE_SIZE && (
          <Group justify="center">
            <Pagination total={Math.ceil(total / PAGE_SIZE)} value={page} onChange={(p) => setView({ page: p })} size="sm" />
          </Group>
        )}
      </Stack>
    );

  return (
    <Page pageId="review" title={t('review:pageTitle')} toolbar={toolbar}>
      {mobile && (
        <Group mb="sm">
          <LayoutSelect label={t('review:layout.mobileLabel')} value={layout} onChange={setLayout} />
        </Group>
      )}
      <Group justify="space-between" gap="xs" mb="md" wrap="wrap" className={classes.summary}>
        <Text size="sm" c="var(--parlarr-text-secondary)" className={classes.fileLine}>
          {t('review:subtitle', { file: fileName(set.videoPath), language: language?.name ?? set.language })}
        </Text>
        <Text size="sm" fw={600} data-testid="review-counters">
          {t('review:counters', { flagged: set.flaggedCount, edited: set.editedCount })}
        </Text>
      </Group>
      {outOfDate && (
        <Alert icon={<IconAlertTriangle size={18} />} title={t('review:outOfDate.title')} styles={alertStyles('warning')} mb="md" data-testid="out-of-date">
          {t('review:outOfDate.body')}
        </Alert>
      )}
      {refetchError && (
        <div className={classes.refetchError}>
          <ErrorState
            error={refetchError}
            onRetry={() => {
              void cueSet.refetch();
              void cues.refetch();
            }}
            section
          />
        </div>
      )}
      {body}
      <ConfirmModal
        opened={blocker.state === 'blocked'}
        title={t('review:guard.title')}
        message={t('review:guard.message')}
        confirmLabel={t('review:guard.discard')}
        danger
        onConfirm={() => blocker.proceed?.()}
        onClose={() => blocker.reset?.()}
      />
    </Page>
  );
}

/** The layout "Re-render" writes, with a visible label (03-ui.md §5.6). */
function LayoutSelect({ label, value, onChange }: { label: string; value: string | null; onChange: (value: string | null) => void }) {
  const { t } = useTranslation();
  const id = useId();
  return (
    <Group gap={6} wrap="nowrap">
      <Text component="label" htmlFor={id} size="sm" fw={500}>
        {label}
      </Text>
      <Select
        id={id}
        size="xs"
        w={170}
        value={value ?? ''}
        onChange={(v) => onChange(v || null)}
        allowDeselect={false}
        data={[{ value: '', label: t('review:layout.default') }, ...LAYOUTS.map((l) => ({ value: l, label: t(`enums:layout.${l}`) }))]}
      />
    </Group>
  );
}
