import { ActionIcon, Button, Divider, Menu, Popover, Select, SimpleGrid, Stack, Tooltip } from '@mantine/core';
import { IconAdjustmentsHorizontal, IconArrowDown, IconArrowUp, IconCheck, IconFilter, IconSortAscending } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import type { Sort } from '../../components/DataTable';
import { GENERATION, TEXT_TRACKS, type Kind } from './data';

export const FILTER_KEYS = ['connectionId', 'language', 'monitored', 'flag', 'textTrack', 'generation'] as const;
export type FilterKey = (typeof FILTER_KEYS)[number];
export type Filters = Partial<Record<FilterKey, string>>;
/** Filters that need `flags` (PR-17): hidden until the API returns them (03-ui.md §6.3). */
export const FLAG_FILTERS: FilterKey[] = ['flag', 'textTrack', 'generation'];

const PRESETS: { id: string; filters: Filters; flags?: boolean }[] = [
  { id: 'all', filters: {} },
  { id: 'monitored', filters: { monitored: 'true' } },
  { id: 'foreign', filters: { flag: 'foreign' }, flags: true },
  { id: 'learning', filters: { flag: 'learning' }, flags: true },
  { id: 'notGenerated', filters: { generation: 'none' }, flags: true },
  { id: 'outOfDate', filters: { generation: 'out_of_date' }, flags: true },
  { id: 'failed', filters: { generation: 'failed' }, flags: true },
];

const same = (a: Filters, b: Filters) => FILTER_KEYS.every((k) => (a[k] ?? '') === (b[k] ?? ''));

interface Option {
  value: string;
  label: string;
}

interface FilterMenuProps {
  filters: Filters;
  onChange: (filters: Filters) => void;
  showFlags: boolean;
  connections: Option[];
  languages: Option[];
}

/** Preset list plus a custom panel with a control per API filter (03-ui.md §6.3). */
export function FilterMenu({ filters, onChange, showFlags, connections, languages }: FilterMenuProps) {
  const { t } = useTranslation();
  const set = (key: FilterKey, value: string | null) => onChange({ ...filters, [key]: value ?? undefined });
  const select = (key: FilterKey, data: Option[]) => (
    <Select
      key={key}
      size="xs"
      label={t(`library:filters.${key}`)}
      placeholder={t('library:filters.any')}
      data={data}
      value={filters[key] ?? null}
      onChange={(v) => set(key, v)}
      clearable
      comboboxProps={{ withinPortal: false }}
    />
  );
  const active = FILTER_KEYS.some((k) => filters[k]);
  return (
    <Popover position="bottom-end" shadow="md" width={320} trapFocus>
      <Popover.Target>
        <Tooltip label={t('library:toolbar.filter')}>
          <ActionIcon variant={active ? 'light' : 'subtle'} color={active ? undefined : 'gray'} size={40} aria-label={t('library:toolbar.filter')}>
            <IconFilter size={20} stroke={1.6} />
          </ActionIcon>
        </Tooltip>
      </Popover.Target>
      <Popover.Dropdown>
        <Stack gap={2} role="group" aria-label={t('library:filters.presets')}>
          {PRESETS.filter((p) => showFlags || !p.flags).map((p) => {
            const current = same(filters, p.filters);
            return (
              <Button
                key={p.id}
                variant={current ? 'light' : 'subtle'}
                color={current ? undefined : 'gray'}
                justify="flex-start"
                size="compact-sm"
                aria-pressed={current}
                leftSection={current ? <IconCheck size={14} /> : <span style={{ width: 14 }} />}
                onClick={() => onChange(p.filters)}
              >
                {t(`library:filters.preset.${p.id}`)}
              </Button>
            );
          })}
        </Stack>
        <Divider my="sm" label={t('library:filters.custom')} labelPosition="left" />
        <SimpleGrid cols={2} spacing="xs">
          {select('connectionId', connections)}
          {select('language', languages)}
          {select('monitored', [
            { value: 'true', label: t('library:filters.monitoredOnly') },
            { value: 'false', label: t('library:filters.unmonitoredOnly') },
          ])}
          {showFlags && select('flag', ['foreign', 'learning'].map((v) => ({ value: v, label: t(`library:filters.flagValues.${v}`) })))}
          {showFlags && select('textTrack', TEXT_TRACKS.map((v) => ({ value: v, label: t(`enums:textTrack.${v}`) })))}
          {showFlags && select('generation', GENERATION.map((v) => ({ value: v, label: t(`enums:generationStatus.${v}`) })))}
        </SimpleGrid>
      </Popover.Dropdown>
    </Popover>
  );
}

export const sortKeys = (kind: Kind, hasFlags: boolean) => [
  'sortTitle',
  'year',
  'originalLanguage',
  'rating',
  kind === 'movie' ? 'popularity' : 'episodeFileCount',
  ...(hasFlags ? ['lastGeneratedAt'] : []),
];

/** Sort menu: picking the active key flips the direction. */
export function SortMenu({ kind, sort, hasFlags, onSort }: { kind: Kind; sort: Sort; hasFlags: boolean; onSort: (key: string) => void }) {
  const { t } = useTranslation();
  const Arrow = sort.direction === 'asc' ? IconArrowUp : IconArrowDown;
  return (
    <Menu position="bottom-end" closeOnItemClick={false}>
      <Menu.Target>
        <Tooltip label={t('library:toolbar.sort')}>
          <ActionIcon variant="subtle" color="gray" size={40} aria-label={t('library:toolbar.sort')}>
            <IconSortAscending size={20} stroke={1.6} />
          </ActionIcon>
        </Tooltip>
      </Menu.Target>
      <Menu.Dropdown>
        {sortKeys(kind, hasFlags).map((key) => (
          <Menu.Item
            key={key}
            onClick={() => onSort(key)}
            aria-current={sort.key === key || undefined}
            rightSection={sort.key === key ? <Arrow size={14} aria-label={t(`library:sort.${sort.direction}`)} /> : null}
            fw={sort.key === key ? 600 : undefined}
          >
            {t(`library:sort.keys.${key}`)}
          </Menu.Item>
        ))}
      </Menu.Dropdown>
    </Menu>
  );
}

export const POSTER_SIZES = { s: 120, m: 160, l: 200 } as const;
export type PosterSize = keyof typeof POSTER_SIZES;

interface OptionsMenuProps {
  view: 'poster' | 'table' | 'overview';
  posterSize: PosterSize;
  onPosterSize: (size: PosterSize) => void;
  columns: { key: string; header: string }[];
  hidden: string[];
  onToggleColumn: (key: string) => void;
}

/** Poster size (poster view) or visible columns (table view). */
export function OptionsMenu({ view, posterSize, onPosterSize, columns, hidden, onToggleColumn }: OptionsMenuProps) {
  const { t } = useTranslation();
  if (view === 'overview') return null;
  return (
    <Menu position="bottom-end" closeOnItemClick={false}>
      <Menu.Target>
        <Tooltip label={t('library:toolbar.options')}>
          <ActionIcon variant="subtle" color="gray" size={40} aria-label={t('library:toolbar.options')}>
            <IconAdjustmentsHorizontal size={20} stroke={1.6} />
          </ActionIcon>
        </Tooltip>
      </Menu.Target>
      <Menu.Dropdown>
        {view === 'poster' ? (
          <>
            <Menu.Label>{t('library:options.posterSize')}</Menu.Label>
            {(Object.keys(POSTER_SIZES) as PosterSize[]).map((size) => (
              <Menu.Item key={size} onClick={() => onPosterSize(size)} aria-current={size === posterSize || undefined} leftSection={size === posterSize ? <IconCheck size={14} /> : <span style={{ width: 14 }} />}>
                {t(`library:options.sizes.${size}`)}
              </Menu.Item>
            ))}
          </>
        ) : (
          <>
            <Menu.Label>{t('library:options.columns')}</Menu.Label>
            {columns.map((c) => (
              <Menu.Item
                key={c.key}
                onClick={() => onToggleColumn(c.key)}
                leftSection={hidden.includes(c.key) ? <span style={{ width: 14 }} /> : <IconCheck size={14} />}
                aria-label={t(hidden.includes(c.key) ? 'library:options.columnHidden' : 'library:options.columnShown', { column: c.header })}
              >
                {c.header}
              </Menu.Item>
            ))}
          </>
        )}
      </Menu.Dropdown>
    </Menu>
  );
}
