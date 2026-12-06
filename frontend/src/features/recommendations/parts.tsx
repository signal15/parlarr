import { Anchor, Box, Button, Group, Paper, Popover, Progress, Stack, Text, UnstyledButton } from '@mantine/core';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { mediaUrl } from '../../api/client';
import { placeholderGradient } from '../../components/PosterImage';
import { StatusBadge } from '../../components/StatusBadge';
import { formatDuration, formatUsd } from '../../lib/format';
import type { ToneToken } from '../../theme/tokens';
import type { ItemEstimate, Recommendation, ScoreFactor, TitleFlags } from './data';
import classes from './recommendations.module.css';

/** Accent for a good score, warning in the middle, neutral at the bottom. */
export const scoreTone = (score: number): ToneToken => (score >= 70 ? 'success' : score >= 45 ? 'accent' : 'warning');

const ACTIVE = ['queued', 'running'];

export const titlePath = (r: Pick<Recommendation, 'titleKind' | 'titleId'>) =>
  r.titleKind === 'movie' ? `/movies/${r.titleId}` : `/series/${r.titleId}`;

/**
 * 32 × 48 poster in inline elements only (the card view renders the primary cell inside a
 * paragraph); the placeholder is the title's generated gradient, never an external image.
 */
export function Thumb({ title, src }: { title: string; src: string | null }) {
  const [failed, setFailed] = useState(false);
  return src && !failed ? (
    <img className={classes.thumb} src={mediaUrl(src)} alt="" width={32} height={48} loading="lazy" decoding="async" onError={() => setFailed(true)} />
  ) : (
    <span className={classes.thumb} style={{ background: placeholderGradient(title) }} aria-hidden />
  );
}

/** Poster, linked title, year and kind (inline markup, see `Thumb`). */
export function TitleCell({ r }: { r: Recommendation }) {
  const { t } = useTranslation();
  return (
    <span className={classes.titleCell}>
      <Thumb title={r.title} src={r.posterUrl} />
      <span className={classes.titleText}>
        <Anchor component={Link} to={titlePath(r)} fw={600} size="sm" className={classes.titleLink}>
          {r.title}
        </Anchor>
        <span className={classes.titleMeta}>{t(`recommendations:kind.${r.titleKind}`)}</span>
      </span>
    </span>
  );
}

function FactorRow({ factor }: { factor: ScoreFactor }) {
  const { t } = useTranslation();
  const ratio = factor.maxPoints ? factor.points / factor.maxPoints : 0;
  const points = t('recommendations:score.points', { points: format(factor.points), max: format(factor.maxPoints) });
  return (
    <Box component="li" className={classes.factor}>
      <Group justify="space-between" gap="xs" wrap="nowrap">
        <Text size="sm" fw={600}>
          {t(`recommendations:factors.${factor.name}`)}
        </Text>
        <Text size="sm" ff="monospace" c="var(--parlarr-text-secondary)">
          {points}
        </Text>
      </Group>
      <Progress.Root size={4} my={4} style={{ background: 'var(--parlarr-border)' }} aria-hidden>
        <Progress.Section value={ratio * 100} color="var(--parlarr-accent)" />
      </Progress.Root>
      <Text size="xs" c="var(--parlarr-text-secondary)">
        {factor.explanation}
      </Text>
    </Box>
  );
}

const format = (n: number) => new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 }).format(n);

/** Score as a 0–100 bar; the button opens the per-factor explanation (spec §7 "explain each score"). */
export function ScoreCell({ score, factors }: { score: number; factors: ScoreFactor[] }) {
  const { t } = useTranslation();
  const shown = Math.round(score);
  return (
    <Popover width={320} position="bottom-start" shadow="md" withArrow trapFocus returnFocus>
      <Popover.Target>
        <UnstyledButton className={classes.score} aria-label={t('recommendations:score.open', { score: shown })}>
          <Progress.Root size={6} w={72} style={{ background: 'var(--parlarr-border)' }} aria-hidden>
            <Progress.Section value={score} color={`var(--parlarr-${scoreTone(score)})`} />
          </Progress.Root>
          <Text span size="sm" fw={600} ff="monospace" className={classes.scoreNumber}>
            {shown}
          </Text>
        </UnstyledButton>
      </Popover.Target>
      <Popover.Dropdown>
        <Text size="sm" fw={700} mb="xs">
          {t('recommendations:score.heading', { score: shown })}
        </Text>
        <Stack component="ul" gap="sm" className={classes.factors}>
          {factors.map((factor) => (
            <FactorRow key={factor.name} factor={factor} />
          ))}
        </Stack>
      </Popover.Dropdown>
    </Popover>
  );
}

/** Cost range, time and planned source (spec lesson 10: show estimates before running). */
export function EstimateCell({ estimate }: { estimate: ItemEstimate }) {
  const { t } = useTranslation();
  const cost =
    estimate.lowUsd != null && estimate.highUsd != null
      ? t('recommendations:estimate.range', { low: formatUsd(estimate.lowUsd), high: formatUsd(estimate.highUsd) })
      : null;
  const details = [
    t('recommendations:estimate.time', { duration: formatDuration(estimate.durationSeconds * 1000) }),
    estimate.sourceKind ? t(`enums:sourceKind.${estimate.sourceKind}`, { defaultValue: estimate.sourceKind }) : null,
  ].filter(Boolean);
  return (
    <Stack gap={0}>
      <Text size="sm" fw={500} c={cost ? undefined : 'var(--parlarr-warning)'} className={classes.nowrap}>
        {cost ?? t('recommendations:estimate.unknownPrice')}
      </Text>
      <Text size="xs" c="var(--parlarr-text-secondary)">
        {details.join(' · ')}
      </Text>
    </Stack>
  );
}

/** Badges from `TitleFlags` (03-ui.md §4.3): never colour alone. */
export function FlagBadges({ flags }: { flags: TitleFlags }) {
  const badges: ReactNode[] = [<StatusBadge key="text" domain="textTrack" value={flags.textTrack} />];
  if (flags.needsWhisper) badges.push(<StatusBadge key="whisper" domain="titleFlag" value="needsWhisper" />);
  // Queued and running show in the Generate column instead.
  if (!['none', ...ACTIVE].includes(flags.generation)) badges.push(<StatusBadge key="generation" domain="generationStatus" value={flags.generation} />);
  if (flags.blocklisted) badges.push(<StatusBadge key="blocklisted" domain="titleFlag" value="blocklisted" />);
  return (
    <Group gap={4} wrap="wrap">
      {badges}
    </Group>
  );
}

/** One-click Generate, or the job state once the title is queued. */
export function GenerateCell({ r, queued, busy, onGenerate }: { r: Recommendation; queued: boolean; busy: boolean; onGenerate: () => void }) {
  const { t } = useTranslation();
  if (ACTIVE.includes(r.flags.generation)) return <StatusBadge domain="generationStatus" value={r.flags.generation} />;
  if (queued) return <StatusBadge domain="generationStatus" value="queued" />;
  return (
    <Button size="compact-sm" variant="light" loading={busy} onClick={onGenerate} aria-label={t('recommendations:generate.label', { title: r.title })}>
      {t('recommendations:generate.button')}
    </Button>
  );
}

interface SelectionBarProps {
  count: number;
  busy?: boolean;
  onGenerate: () => void;
  onExit: () => void;
}

/** Bulk bar above the list while selecting (03-ui.md §6.5); wraps below `sm`. */
export function SelectionBar({ count, busy, onGenerate, onExit }: SelectionBarProps) {
  const { t } = useTranslation();
  return (
    <Paper withBorder p="xs" className={classes.bulkBar} role="region" aria-label={t('recommendations:bulk.label')}>
      <Group justify="space-between" gap="xs" wrap="wrap">
        <Text size="sm" fw={600} aria-live="polite">
          {t('recommendations:bulk.selected', { count })}
        </Text>
        <Group gap="xs" wrap="wrap">
          <Button size="xs" disabled={count === 0} loading={busy} onClick={onGenerate}>
            {t('recommendations:bulk.generate')}
          </Button>
          <Button size="xs" variant="subtle" color="gray" onClick={onExit}>
            {t('recommendations:bulk.exit')}
          </Button>
        </Group>
      </Group>
    </Paper>
  );
}
