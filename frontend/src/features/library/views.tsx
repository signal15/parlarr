import { Anchor, Box, Button, Group, Stack, Text, Tooltip, UnstyledButton } from '@mantine/core';
import { IconCheck, IconPencil, IconPlayerPlay } from '@tabler/icons-react';
import type { TFunction } from 'i18next';
import type { MouseEvent, ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import type { Column } from '../../components/DataTable';
import { LanguageBadge } from '../../components/LanguageBadge';
import { PosterImage } from '../../components/PosterImage';
import { RelativeTime } from '../../components/RelativeTime';
import { StatusBadge } from '../../components/StatusBadge';
import { formatBytes } from '../../lib/format';
import { statusStyle } from '../../theme/status';
import { TitleBadges } from './Badges';
import { coverSrc, flagsOf, generatedCount, isMovie, resourceOf, type Kind, type TitleResource } from './data';
import classes from './library.module.css';

export interface ItemSelection {
  /** Select mode: clicking an item toggles it instead of opening it (03-ui.md §6.5). */
  active: boolean;
  selected: ReadonlySet<number>;
  toggle: (id: number, range: boolean) => void;
}

interface ViewProps {
  kind: Kind;
  rows: TitleResource[];
  selection: ItemSelection;
  onGenerate: (title: TitleResource) => void;
}

const NO_NAMES = new Map<string, string>();
const detailPath = (kind: Kind, id: number) => `/${resourceOf(kind)}/${id}`;

/** Effective language with a pencil marker when the user overrode it. */
export function EffectiveLanguage({ title, names }: { title: TitleResource; names: Map<string, string> }) {
  const { t } = useTranslation();
  if (!title.effectiveLanguage) return null;
  return (
    <Group gap={4} wrap="nowrap" component="span" display="inline-flex">
      <LanguageBadge code={title.effectiveLanguage} name={names.get(title.effectiveLanguage)} />
      {title.languageOverride && (
        <Tooltip label={t('library:overrideMarker')}>
          <IconPencil size={13} role="img" aria-label={t('library:overrideMarker')} style={{ color: 'var(--parlarr-accent)' }} />
        </Tooltip>
      )}
    </Group>
  );
}

/** The clickable part of a card or row: a link, or a toggle in select mode. */
function ItemMain({ kind, title, selection, className, children }: { kind: Kind; title: TitleResource; selection: ItemSelection; className: string; children: ReactNode }) {
  if (selection.active) {
    const checked = selection.selected.has(title.id);
    return (
      <UnstyledButton
        className={className}
        role="checkbox"
        aria-checked={checked}
        aria-label={title.title}
        data-checked={checked || undefined}
        onClick={(e: MouseEvent) => selection.toggle(title.id, e.shiftKey)}
      >
        {children}
        <span className={classes.check} aria-hidden>
          {checked && <IconCheck size={14} stroke={3} />}
        </span>
      </UnstyledButton>
    );
  }
  return (
    <Link to={detailPath(kind, title.id)} className={className}>
      {children}
    </Link>
  );
}

/** Generation colour and icon along the poster's bottom edge (03-ui.md §6.1). */
function StatusStrip({ title }: { title: TitleResource }) {
  const { t } = useTranslation();
  const flags = flagsOf(title);
  if (!flags) return null;
  const { tone, icon: Icon } = statusStyle('generationStatus', flags.generation);
  const label = t(`enums:generationStatus.${flags.generation}`, { defaultValue: flags.generation });
  return (
    <span className={classes.strip} style={{ background: `var(--parlarr-${tone})` }} role="img" aria-label={label} title={label}>
      <Icon size={12} stroke={2.4} aria-hidden />
    </span>
  );
}

/** Poster cards show the language code only (narrow cards); the name is in the other views. */
export function PosterGrid({ kind, rows, selection, size }: ViewProps & { size: number }) {
  return (
    <div className={classes.posterGrid} style={{ ['--poster-min' as string]: `${size}px` }} data-testid="poster-grid">
      {rows.map((title) => (
        <div key={title.id} className={classes.card} data-selected={selection.selected.has(title.id) || undefined} data-selecting={selection.active || undefined}>
          <ItemMain kind={kind} title={title} selection={selection} className={classes.cardMain}>
            <span className={classes.posterWrap}>
              <PosterImage title={title.title} src={coverSrc(title.posterUrl)} width={size} />
              <StatusStrip title={title} />
            </span>
            <Text size="sm" fw={600} lineClamp={2} mt={6} className={classes.cardTitle}>
              {title.title}
            </Text>
          </ItemMain>
          <Group gap={6} mt={2} wrap="wrap">
            {title.year != null && (
              <Text size="xs" c="var(--parlarr-text-secondary)">
                {title.year}
              </Text>
            )}
            <EffectiveLanguage title={title} names={NO_NAMES} />
          </Group>
          <Box className={classes.cardBadges}>
            <TitleBadges flags={flagsOf(title)} max={4} generation={false} />
          </Box>
        </div>
      ))}
    </div>
  );
}

/** "12 / 24 episodes generated" for series, "1080p · 2.1 GiB" for movies. */
export function fileStats(t: TFunction, title: TitleResource): string | null {
  if (isMovie(title)) {
    if (!title.file) return t('library:noFile');
    return [title.file.quality, formatBytes(title.file.size)].filter(Boolean).join(' · ');
  }
  const generated = generatedCount(title);
  const episodes =
    generated === null
      ? t('library:episodes', { count: title.episodeFileCount })
      : t('library:episodesGenerated', { generated, count: title.episodeFileCount });
  return `${t('library:seasons', { count: title.seasonCount })} · ${episodes}`;
}

export function OverviewList({ kind, rows, selection, onGenerate, names }: ViewProps & { names: Map<string, string> }) {
  const { t } = useTranslation();
  return (
    <Stack gap="sm" data-testid="overview-list">
      {rows.map((title) => (
        <div key={title.id} className={classes.overviewRow} data-selected={selection.selected.has(title.id) || undefined}>
          <ItemMain kind={kind} title={title} selection={selection} className={classes.overviewPoster}>
            <PosterImage title={title.title} src={coverSrc(title.posterUrl)} width={100} />
          </ItemMain>
          <Stack gap={6} className={classes.overviewBody}>
            <Group gap="xs" wrap="wrap" align="baseline">
              <Anchor component={Link} to={detailPath(kind, title.id)} fw={600} size="lg" c="var(--parlarr-text)">
                {title.title}
              </Anchor>
              {title.year != null && (
                <Text size="sm" c="var(--parlarr-text-secondary)">
                  {title.year}
                </Text>
              )}
              <EffectiveLanguage title={title} names={names} />
            </Group>
            {title.overview && (
              <Text size="sm" c="var(--parlarr-text-secondary)" lineClamp={3}>
                {title.overview}
              </Text>
            )}
            <TitleBadges flags={flagsOf(title)} />
            <Group justify="space-between" gap="xs" wrap="wrap">
              <Text size="xs" c="var(--parlarr-text-dimmed)">
                {fileStats(t, title)}
              </Text>
              <Button
                size="compact-sm"
                variant="default"
                leftSection={<IconPlayerPlay size={14} />}
                onClick={() => onGenerate(title)}
                aria-label={t('library:actions.generateTitle', { title: title.title })}
              >
                {t('library:actions.generate')}
              </Button>
            </Group>
          </Stack>
        </div>
      ))}
    </Stack>
  );
}

const dash = '—';

/** Table columns of 03-ui.md §6.1 (order fixed; the Options menu hides some). */
export function tableColumns(t: TFunction, kind: Kind, names: Map<string, string>, hasFlags: boolean): Column<TitleResource>[] {
  const flag = (render: (title: TitleResource) => ReactNode) => (title: TitleResource) => (flagsOf(title) ? render(title) : dash);
  const generation: Column<TitleResource> = {
    key: 'generation',
    header: t('library:columns.generation'),
    width: 130,
    render: flag((r) => <StatusBadge domain="generationStatus" value={flagsOf(r)?.generation ?? 'none'} />),
  };
  const title: Column<TitleResource> = {
    key: 'title',
    header: t('library:columns.title'),
    sortKey: 'sortTitle',
    primary: true,
    render: (r) => (
      <Anchor component={Link} to={detailPath(kind, r.id)} size="sm" fw={500}>
        {r.title}
      </Anchor>
    ),
  };
  const language = (key: 'originalLanguage' | 'effectiveLanguage'): Column<TitleResource> => ({
    key,
    header: t(`library:columns.${key}`),
    sortKey: key === 'originalLanguage' ? 'originalLanguage' : undefined,
    render: (r) =>
      key === 'effectiveLanguage' ? (
        <EffectiveLanguage title={r} names={names} />
      ) : r.originalLanguage ? (
        <LanguageBadge code={r.originalLanguage} name={names.get(r.originalLanguage)} />
      ) : (
        dash
      ),
  });
  const textTrack: Column<TitleResource> = {
    key: 'textTrack',
    header: t('library:columns.textTrack'),
    render: flag((r) => <StatusBadge domain="textTrack" value={flagsOf(r)?.textTrack ?? 'unknown'} />),
  };
  const lastGenerated: Column<TitleResource> = {
    key: 'lastGenerated',
    header: t('library:columns.lastGenerated'),
    sortKey: hasFlags ? 'lastGeneratedAt' : undefined,
    lowPriority: true,
    render: (r) => {
      const at = flagsOf(r)?.lastGeneratedAt;
      return at ? <RelativeTime value={at} /> : dash;
    },
  };
  const year: Column<TitleResource> = { key: 'year', header: t('library:columns.year'), sortKey: 'year', width: 72, render: (r) => r.year ?? dash };
  if (kind === 'movie') {
    return [
      generation,
      title,
      year,
      language('originalLanguage'),
      language('effectiveLanguage'),
      textTrack,
      {
        key: 'needsWhisper',
        header: t('library:columns.needsWhisper'),
        render: flag((r) => (flagsOf(r)?.needsWhisper ? t('library:yes') : t('library:no'))),
      },
      { key: 'quality', header: t('library:columns.quality'), lowPriority: true, render: (r) => (isMovie(r) && r.file?.quality) || dash },
      { key: 'size', header: t('library:columns.size'), lowPriority: true, render: (r) => (isMovie(r) && r.file ? formatBytes(r.file.size) : dash) },
      lastGenerated,
    ];
  }
  return [
    generation,
    title,
    { key: 'network', header: t('library:columns.network'), lowPriority: true, render: (r) => (!isMovie(r) && r.network) || dash },
    { key: 'seasons', header: t('library:columns.seasons'), render: (r) => (isMovie(r) ? dash : r.seasonCount) },
    {
      key: 'episodes',
      header: t('library:columns.episodes'),
      sortKey: 'episodeFileCount',
      render: (r) => {
        if (isMovie(r)) return dash;
        const generated = generatedCount(r);
        return generated === null ? r.episodeFileCount : `${generated} / ${r.episodeFileCount}`;
      },
    },
    language('originalLanguage'),
    language('effectiveLanguage'),
    textTrack,
    lastGenerated,
  ];
}
