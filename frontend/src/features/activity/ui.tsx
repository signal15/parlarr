import { Anchor, Box, Button, Group, Paper, Progress, Stack, Text } from '@mantine/core';
import { useHotkeys, useMediaQuery } from '@mantine/hooks';
import { IconListCheck, IconRefresh } from '@tabler/icons-react';
import type { TFunction } from 'i18next';
import { useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';
import type { Column, Paging, Selection, Sort } from '../../components/DataTable';
import { Page } from '../../components/Page';
import { PageToolbar, type ToolbarAction } from '../../components/PageToolbar';
import { formatUsd } from '../../lib/format';
import type { ToneToken } from '../../theme/tokens';
import { priorityName, useCostSummary } from './data';
import classes from './activity.module.css';

export const formatCount = (n: number) => new Intl.NumberFormat('en-US').format(n);

export const stageLabel = (t: TFunction, stage: string) => t(`enums:stage.${stage}`, { defaultValue: stage });

/** Readable name of a job error code (01-architecture.md §4.8); unknown codes show as they are. */
export const errorLabel = (t: TFunction, code: string) => t(`activity:errorCodes.${code}`, { defaultValue: code });

export function priorityLabel(t: TFunction, priority: number): string {
  const name = priorityName(priority);
  return name ? t(`activity:priority.${name}`) : String(priority);
}

/** `ab…yz` with the full value in the title: keeps both the folder and the file name visible. */
export function middleTruncate(value: string, max = 64): string {
  if (value.length <= max) return value;
  const half = Math.floor((max - 1) / 2);
  return `${value.slice(0, half)}…${value.slice(-half)}`;
}

/** Card view (below `sm`) leaves out the columns the table hides below `md` (03-ui.md §12). */
export function useCardHidden<T>(columns: Column<T>[]): string[] {
  const mobile = useMediaQuery('(max-width: 48em)');
  return mobile ? columns.filter((c) => c.lowPriority).map((c) => c.key) : [];
}

/** Opens the job drawer (`?job=<id>`, D-U4) while keeping the page's own query string. */
export function JobLink({ id, children }: { id: number; children: ReactNode }) {
  const [params] = useSearchParams();
  const next = new URLSearchParams(params);
  next.set('job', String(id));
  return (
    <Anchor component={Link} to={{ search: next.toString() }} size="sm" className={classes.jobLink}>
      {children}
    </Anchor>
  );
}

/** Page, sort and filters in the query string (03-ui.md §2, §6.3); values equal to the default are dropped. */
export function useListParams(defaults: Record<string, string> = {}) {
  const [search, setSearch] = useSearchParams();
  const page = Number(search.get('page')) || 1;
  const pageSize = Number(search.get('pageSize')) || 50;
  const sortKey = search.get('sortKey');
  const direction = search.get('sortDirection') === 'desc' ? 'desc' : 'asc';
  const sort: Sort | undefined = sortKey ? { key: sortKey, direction } : undefined;

  const update = (patch: Record<string, string | number | null>) =>
    setSearch(
      (current) => {
        const next = new URLSearchParams(current);
        for (const [key, value] of Object.entries(patch)) {
          if (value === null || value === '' || String(value) === defaults[key]) next.delete(key);
          else next.set(key, String(value));
        }
        if (!('page' in patch)) next.delete('page');
        return next;
      },
      { replace: true },
    );

  return {
    value: (key: string) => search.get(key) ?? defaults[key] ?? '',
    update,
    sort,
    onSort: (key: string) => update({ sortKey: key, sortDirection: sort?.key === key && sort.direction === 'asc' ? 'desc' : 'asc' }),
    paging: (totalRecords: number): Paging => ({
      page,
      pageSize,
      totalRecords,
      onPageChange: (p) => update({ page: p }),
      onPageSizeChange: (size) => update({ pageSize: size }),
    }),
    apiParams: { page, pageSize, sortKey: sort?.key, sortDirection: sort?.direction },
    clear: () => setSearch((current) => new URLSearchParams(current.has('job') ? { job: current.get('job') ?? '' } : {}), { replace: true }),
  };
}

/** Bulk select mode (03-ui.md §6.5): checkboxes, Shift+click ranges, Esc leaves the mode. */
export function useSelection<K extends number>(rows: { id: K }[] | undefined) {
  const [active, setActive] = useState(false);
  const [selected, setSelected] = useState<Set<K>>(new Set());
  const last = useRef<K | null>(null);
  const ids = (rows ?? []).map((r) => r.id);
  const stop = () => {
    setActive(false);
    setSelected(new Set());
  };
  // Esc also works while a checkbox or the search field has focus (03-ui.md §11). An Esc that
  // closes a modal or drawer belongs to that dialog, so the selection stays.
  useHotkeys(
    [
      [
        'Escape',
        (event) => {
          const inDialog = event.target instanceof Element && event.target.closest('[role="dialog"]');
          if (active && !inDialog && !document.querySelector('[role="dialog"]')) stop();
        },
      ],
    ],
    [],
  );

  const selection: Selection = {
    selected,
    onToggle: (key, range) => {
      const id = key as K;
      const next = new Set(selected);
      const from = last.current === null ? -1 : ids.indexOf(last.current);
      if (range && from >= 0) {
        const to = ids.indexOf(id);
        for (const i of ids.slice(Math.min(from, to), Math.max(from, to) + 1)) next.add(i);
      } else if (next.has(id)) next.delete(id);
      else next.add(id);
      last.current = id;
      setSelected(next);
    },
    onTogglePage: (select) => setSelected(select ? new Set([...selected, ...ids]) : new Set([...selected].filter((i) => !ids.includes(i)))),
  };
  return {
    active,
    toggle: () => (active ? stop() : setActive(true)),
    stop,
    /** Narrows the selection to `keep` (for example the ids a bulk action could not change). */
    keep: (keep: K[]) => setSelected(new Set(keep)),
    ids: [...selected],
    selection: active ? selection : undefined,
  };
}

interface BulkBarProps {
  count: number;
  /** `always`: stays enabled with nothing selected (for example "Select page"). */
  actions: { key: string; label: string; onClick: () => void; danger?: boolean; always?: boolean }[];
  onClear: () => void;
  busy?: boolean;
  /** "3 movies selected": replaces the default "3 jobs selected" (Library, PR-16). */
  label?: string;
}

/** Full-width bar above the table while selecting; wraps on small screens (03-ui.md §12). */
export function BulkBar({ count, actions, onClear, busy, label }: BulkBarProps) {
  const { t } = useTranslation();
  return (
    <Paper withBorder p="xs" mb="sm" className={classes.bulkBar} role="region" aria-label={t('activity:bulk.label')}>
      <Group justify="space-between" gap="xs" wrap="wrap">
        <Text size="sm" fw={600} aria-live="polite">
          {label ?? t('activity:bulk.selected', { count })}
        </Text>
        <Group gap="xs" wrap="wrap">
          {actions.map((a) => (
            <Button
              key={a.key}
              size="xs"
              variant={a.danger ? 'filled' : 'default'}
              style={a.danger ? { background: count ? 'var(--parlarr-danger-filled)' : undefined } : undefined}
              disabled={count === 0 && !a.always}
              loading={busy && !a.always}
              onClick={a.onClick}
            >
              {a.label}
            </Button>
          ))}
          <Button size="xs" variant="subtle" color="gray" onClick={onClear}>
            {t('activity:bulk.exit')}
          </Button>
        </Group>
      </Group>
    </Paper>
  );
}

const meterTone = (ratio: number): ToneToken => (ratio >= 1 ? 'danger' : ratio >= 0.8 ? 'warning' : 'accent');

/** Share of a cap spent; a $0 cap is always reached. */
export const meterRatio = (spent: number, limit: number | null) => (limit === null ? 0 : limit === 0 ? 1 : spent / limit);

/**
 * "$3.20 of $25.00 today" with a small meter; no meter without a limit. `caption` (Costs cards,
 * which show the total above) shows "of $25.00 daily limit · 13 %" in place of that text.
 */
export function CostMeter({
  spent,
  limit,
  period,
  width = 120,
  caption,
}: {
  spent: number;
  limit: number | null;
  period: 'today' | 'month';
  width?: number | string;
  caption?: boolean;
}) {
  const { t } = useTranslation();
  const text =
    limit === null
      ? t(`activity:costs.meter.${period}`, { spent: formatUsd(spent) })
      : t(`activity:costs.meter.${period}Of`, { spent: formatUsd(spent), limit: formatUsd(limit) });
  const ratio = meterRatio(spent, limit);
  const shown =
    caption && limit !== null ? t(`activity:costs.meter.${period}Caption`, { limit: formatUsd(limit), percent: Math.round(ratio * 100) }) : text;
  return (
    <Stack gap={3} miw={0}>
      <Text size="xs" c="var(--parlarr-text-secondary)" className={classes.nowrap}>
        {shown}
      </Text>
      {limit !== null && (
        <Progress.Root size={4} w={width} style={{ background: 'var(--parlarr-border)' }}>
          <Progress.Section value={Math.min(ratio, 1) * 100} color={`var(--parlarr-${meterTone(ratio)})`} aria-label={text} />
        </Progress.Root>
      )}
    </Stack>
  );
}

/** Today and this month against their caps, with a link to Costs (03-ui.md §5.10). */
export function CostStrip() {
  const { t } = useTranslation();
  const { data, isError } = useCostSummary();
  if (isError)
    return (
      <Text size="xs" c="var(--parlarr-text-dimmed)">
        {t('activity:costs.unavailable')}
      </Text>
    );
  if (!data) return null;
  return (
    <Group gap="md" wrap="wrap" data-testid="cost-strip">
      <CostMeter spent={data.todayUsd} limit={data.dailyLimitUsd} period="today" />
      <CostMeter spent={data.monthUsd} limit={data.monthlyLimitUsd} period="month" />
      <Anchor component={Link} to="/activity/costs" size="xs">
        {t('activity:costs.link')}
      </Anchor>
    </Group>
  );
}

interface ActivityPageProps {
  pageId: string;
  title: string;
  onRefresh: () => void;
  refreshing?: boolean;
  /** Bulk mode toggle, when the page has bulk actions. */
  select?: { active: boolean; toggle: () => void };
  actions?: ToolbarAction[];
  /** Filter controls, shown in a wrapping row under the title. */
  filters?: ReactNode;
  /** Costs shows the same totals in its cards, so it turns the strip off. */
  costStrip?: boolean;
  children: ReactNode;
}

/** Frame shared by the Activity pages: toolbar (Refresh, Select, page actions, cost strip), filters, body. */
export function ActivityPage({ pageId, title, onRefresh, refreshing, select, actions = [], filters, costStrip = true, children }: ActivityPageProps) {
  const { t } = useTranslation();
  const narrow = useMediaQuery('(max-width: 62em)');
  const toolbarActions: ToolbarAction[] = [
    { key: 'refresh', label: t('activity:toolbar.refresh'), icon: IconRefresh, onClick: onRefresh },
    ...(select
      ? [{ key: 'select', label: t(select.active ? 'activity:toolbar.selectDone' : 'activity:toolbar.select'), icon: IconListCheck, onClick: select.toggle }]
      : []),
    ...actions,
  ];
  return (
    <Page
      pageId={pageId}
      title={title}
      toolbar={
        <PageToolbar actions={toolbarActions} refreshing={refreshing}>
          {costStrip && !narrow && <CostStrip />}
        </PageToolbar>
      }
    >
      {costStrip && narrow && (
        <Box mb="md">
          <CostStrip />
        </Box>
      )}
      {filters && (
        <Group mb="md" gap="sm" wrap="wrap" align="flex-end">
          {filters}
        </Group>
      )}
      {children}
    </Page>
  );
}
