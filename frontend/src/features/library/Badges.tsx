import { Badge, Group, Popover, UnstyledButton } from '@mantine/core';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { StatusBadge } from '../../components/StatusBadge';
import { statusStyle } from '../../theme/status';
import { toneStyle } from '../../theme/tone';
import type { TitleFlags } from './data';

/** A title flag (`needsWhisper`, `foreign`, `blocklisted`) as an icon + text badge. */
function FlagBadge({ flag }: { flag: 'needsWhisper' | 'foreign' | 'blocklisted' }) {
  const { t } = useTranslation();
  const { tone, icon: Icon } = statusStyle('titleFlag', flag);
  return (
    <Badge size="sm" radius="sm" variant="light" tt="none" fw={500} h={18} px={6} style={toneStyle(tone)} leftSection={<Icon size={12} stroke={2} aria-hidden />}>
      {t(`enums:titleFlag.${flag}`)}
    </Badge>
  );
}

/** "Learning · fr": the title is in a learning language, an accent badge at flag height. */
function LearningBadge({ code }: { code: string }) {
  const { t } = useTranslation();
  return (
    <Badge size="sm" radius="sm" variant="light" tt="none" fw={500} h={18} px={6} style={toneStyle('accent')}>
      {t('library:badges.learning', { code })}
    </Badge>
  );
}

/** The badges of `TitleFlags` in display order (03-ui.md §4.3, spec §7). */
export function flagBadges(flags: TitleFlags | null, { generation = true } = {}): { key: string; node: ReactNode }[] {
  if (!flags) return [];
  const out: { key: string; node: ReactNode }[] = [];
  if (generation) out.push({ key: 'generation', node: <StatusBadge domain="generationStatus" value={flags.generation} /> });
  out.push({ key: 'textTrack', node: <StatusBadge domain="textTrack" value={flags.textTrack} /> });
  if (flags.needsWhisper) out.push({ key: 'needsWhisper', node: <FlagBadge flag="needsWhisper" /> });
  if (flags.foreign) out.push({ key: 'foreign', node: <FlagBadge flag="foreign" /> });
  if (flags.learningLanguage) out.push({ key: 'learning', node: <LearningBadge code={flags.learningLanguage} /> });
  if (flags.blocklisted) out.push({ key: 'blocklisted', node: <FlagBadge flag="blocklisted" /> });
  return out;
}

interface TitleBadgesProps {
  flags: TitleFlags | null;
  /** Poster cards show at most 4 and put the rest behind "+N" (03-ui.md §6.4). */
  max?: number;
  generation?: boolean;
}

/** Compact wrapping badge row; nothing before PR-17 fills `flags`. */
export function TitleBadges({ flags, max, generation }: TitleBadgesProps) {
  const { t } = useTranslation();
  const badges = flagBadges(flags, { generation });
  if (badges.length === 0) return null;
  const shown = max && badges.length > max ? badges.slice(0, max - 1) : badges;
  const rest = badges.slice(shown.length);
  return (
    <Group gap={4} wrap="wrap" align="center" data-testid="title-badges">
      {shown.map((b) => (
        <span key={b.key} style={{ display: 'inline-flex' }}>
          {b.node}
        </span>
      ))}
      {rest.length > 0 && (
        <Popover position="bottom" withArrow shadow="md">
          <Popover.Target>
            <UnstyledButton aria-label={t('library:badges.more', { count: rest.length })}>
              <Badge size="sm" radius="sm" variant="outline" h={18} px={6} tt="none" style={{ color: 'var(--parlarr-text-secondary)', borderColor: 'var(--parlarr-border-input)' }}>
                {t('library:badges.plus', { count: rest.length })}
              </Badge>
            </UnstyledButton>
          </Popover.Target>
          <Popover.Dropdown>
            <Group gap={4} maw={240}>
              {rest.map((b) => (
                <span key={b.key}>{b.node}</span>
              ))}
            </Group>
          </Popover.Dropdown>
        </Popover>
      )}
    </Group>
  );
}
