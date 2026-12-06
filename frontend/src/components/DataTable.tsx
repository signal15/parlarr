import { ActionIcon, Checkbox, Group, Menu, Pagination, Paper, Select, Stack, Table, Text, Tooltip, UnstyledButton } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconArrowDown, IconArrowUp, IconArrowsSort, IconDotsVertical, type Icon } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import classes from './components.module.css';
import { ErrorState } from './ErrorState';
import { LoadingState } from './LoadingState';

type RowKey = string | number;

export interface Column<T> {
  key: string;
  header: string;
  render: (row: T) => ReactNode;
  /** API `sortKey` for a sortable column. */
  sortKey?: string;
  /** Hidden below `md` (quality, size, network, last generated). */
  lowPriority?: boolean;
  /** Card title below `sm`; defaults to the first column. */
  primary?: boolean;
  width?: number | string;
}

export interface RowAction<T> {
  key: string;
  label: string;
  icon: Icon;
  onClick: (row: T) => void;
  danger?: boolean;
}

export interface Sort {
  key: string;
  direction: 'asc' | 'desc';
}

export interface Paging {
  page: number;
  pageSize: number;
  totalRecords: number;
  onPageChange: (page: number) => void;
  onPageSizeChange: (pageSize: number) => void;
}

export interface Selection {
  selected: ReadonlySet<RowKey>;
  /** `range` is true for Shift+click (range selection is the page's business). */
  onToggle: (key: RowKey, range: boolean) => void;
  onTogglePage: (select: boolean) => void;
}

interface DataTableProps<T> {
  /** Accessible table name. */
  caption: string;
  columns: Column<T>[];
  rows: T[] | undefined;
  rowKey: (row: T) => RowKey;
  /** Column keys hidden by the page's Options menu. */
  hiddenColumns?: string[];
  sort?: Sort;
  onSort?: (sortKey: string) => void;
  selection?: Selection;
  paging?: Paging;
  rowActions?: RowAction<T>[];
  loading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  /** Shown when `rows` is empty (an `EmptyState`). */
  empty?: ReactNode;
}

export const PAGE_SIZES = [25, 50, 100, 250];

/**
 * Dense *arr-style table on Mantine `Table` (03-ui.md §6.2): 36 px rows, sortable headers with
 * `aria-sort`, optional selection, server paging and loading/empty/error slots. Below `sm` each row
 * renders as a card. No sticky header: the horizontal scroll container would be the header's
 * scroll parent, so it could never follow the page scroll.
 */
export function DataTable<T>(props: DataTableProps<T>) {
  const { caption, columns, rows, rowKey, hiddenColumns = [], sort, onSort, selection, paging, rowActions } = props;
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');

  if (props.error) return <ErrorState error={props.error} onRetry={props.onRetry} />;
  if (props.loading && !rows) return <LoadingState variant="table" />;

  const visible = columns.filter((c) => !hiddenColumns.includes(c.key));
  const list = rows ?? [];
  const pageKeys = list.map(rowKey);
  const allSelected = !!selection && pageKeys.length > 0 && pageKeys.every((k) => selection.selected.has(k));
  const someSelected = !!selection && pageKeys.some((k) => selection.selected.has(k));

  const actionsFor = (row: T) =>
    rowActions?.length ? (
      mobile ? (
        <Menu position="bottom-end">
          <Menu.Target>
            <ActionIcon variant="subtle" color="gray" size={40} aria-label={t('common:table.rowActions')}>
              <IconDotsVertical size={18} />
            </ActionIcon>
          </Menu.Target>
          <Menu.Dropdown>
            {rowActions.map((a) => (
              <Menu.Item key={a.key} leftSection={<a.icon size={16} />} color={a.danger ? 'red' : undefined} onClick={() => a.onClick(row)}>
                {a.label}
              </Menu.Item>
            ))}
          </Menu.Dropdown>
        </Menu>
      ) : (
        <Group gap={2} wrap="nowrap" justify="flex-end">
          {rowActions.map((a) => (
            <Tooltip key={a.key} label={a.label}>
              <ActionIcon variant="subtle" color={a.danger ? 'red' : 'gray'} size={28} aria-label={a.label} onClick={() => a.onClick(row)}>
                <a.icon size={16} />
              </ActionIcon>
            </Tooltip>
          ))}
        </Group>
      )
    ) : null;

  const rowCheckbox = (row: T) => {
    if (!selection) return null;
    const key = rowKey(row);
    return (
      <Checkbox
        size="xs"
        aria-label={t('common:table.selectRow')}
        checked={selection.selected.has(key)}
        onChange={(e) => selection.onToggle(key, (e.nativeEvent as MouseEvent).shiftKey === true)}
      />
    );
  };

  let body: ReactNode;
  if (list.length === 0) {
    body = props.empty ?? null;
  } else if (mobile) {
    const primary = visible.find((c) => c.primary) ?? visible[0];
    body = (
      <Stack gap="xs" role="list" aria-label={caption}>
        {list.map((row) => (
          <Paper key={rowKey(row)} withBorder p="sm" radius="md" role="listitem">
            <Group justify="space-between" wrap="nowrap" align="flex-start" gap="xs">
              <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
                {rowCheckbox(row)}
                <Text fw={600} size="sm" style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
                  {primary.render(row)}
                </Text>
              </Group>
              {actionsFor(row)}
            </Group>
            <dl className={classes.cardFields}>
              {visible
                .filter((c) => c !== primary && c.header)
                .map((c) => (
                  <div key={c.key}>
                    <dt>{c.header}</dt>
                    <dd>{c.render(row)}</dd>
                  </div>
                ))}
            </dl>
          </Paper>
        ))}
      </Stack>
    );
  } else {
    body = (
      <Table.ScrollContainer minWidth={0} type="native">
        <Table className={classes.table} highlightOnHover verticalSpacing={0} aria-label={caption}>
          <Table.Thead>
            <Table.Tr>
              {selection && (
                <Table.Th scope="col" w={36}>
                  <Checkbox
                    size="xs"
                    aria-label={t('common:table.selectPage')}
                    checked={allSelected}
                    indeterminate={someSelected && !allSelected}
                    onChange={() => selection.onTogglePage(!allSelected)}
                  />
                </Table.Th>
              )}
              {visible.map((c) => {
                const active = sort && c.sortKey === sort.key;
                const SortIcon = active ? (sort.direction === 'asc' ? IconArrowUp : IconArrowDown) : IconArrowsSort;
                return (
                  <Table.Th
                    key={c.key}
                    scope="col"
                    w={c.width}
                    className={c.lowPriority ? classes.lowPriority : undefined}
                    aria-sort={c.sortKey ? (active ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'none') : undefined}
                  >
                    {c.sortKey && onSort ? (
                      <UnstyledButton className={classes.sortButton} onClick={() => onSort(c.sortKey as string)}>
                        {c.header}
                        <SortIcon size={12} aria-hidden style={{ opacity: active ? 1 : 0.5 }} />
                      </UnstyledButton>
                    ) : (
                      c.header
                    )}
                  </Table.Th>
                );
              })}
              {rowActions?.length ? (
                <Table.Th scope="col" w={rowActions.length * 30 + 12}>
                  <span className={classes.visuallyHidden}>{t('common:table.rowActions')}</span>
                </Table.Th>
              ) : null}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {list.map((row) => (
              <Table.Tr key={rowKey(row)} data-selected={selection?.selected.has(rowKey(row)) || undefined}>
                {selection && <Table.Td>{rowCheckbox(row)}</Table.Td>}
                {visible.map((c) => (
                  <Table.Td key={c.key} className={c.lowPriority ? classes.lowPriority : undefined}>
                    {c.render(row)}
                  </Table.Td>
                ))}
                {rowActions?.length ? <Table.Td>{actionsFor(row)}</Table.Td> : null}
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    );
  }

  return (
    <Stack gap="sm">
      {body}
      {paging && paging.totalRecords > 0 && <PagingFooter paging={paging} />}
    </Stack>
  );
}

/** Server paging footer, also used under the poster and overview views. */
export function PagingFooter({ paging }: { paging: Paging }) {
  const { t } = useTranslation();
  const from = (paging.page - 1) * paging.pageSize + 1;
  const to = Math.min(paging.page * paging.pageSize, paging.totalRecords);
  const fmt = (n: number) => new Intl.NumberFormat('en-US').format(n);
  return (
    <Group justify="space-between" gap="sm" wrap="wrap">
      <Text size="sm" c="var(--parlarr-text-secondary)">
        {t('common:table.range', { from: fmt(from), to: fmt(to), total: fmt(paging.totalRecords) })}
      </Text>
      <Group gap="sm" wrap="wrap">
        <Select
          size="xs"
          w={88}
          aria-label={t('common:table.pageSize')}
          data={PAGE_SIZES.map(String)}
          value={String(paging.pageSize)}
          onChange={(v) => v && paging.onPageSizeChange(Number(v))}
          allowDeselect={false}
        />
        <Pagination
          size="sm"
          total={Math.max(1, Math.ceil(paging.totalRecords / paging.pageSize))}
          value={paging.page}
          onChange={paging.onPageChange}
          siblings={1}
          boundaries={1}
          getControlProps={(control) => ({ 'aria-label': t(`common:table.${control}Page`) })}
        />
      </Group>
    </Group>
  );
}
