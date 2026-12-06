import { Group, Progress, Stack, Text } from '@mantine/core';
import { useReducedMotion } from '@mantine/hooks';
import { useTranslation } from 'react-i18next';
import { formatEta, formatPercent } from '../lib/format';
import type { ToneToken } from '../theme/tokens';

interface ProgressCellProps {
  /** 0..1 */
  value: number;
  /** What is progressing ("Translating"), read out with the percentage. */
  label: string;
  tone?: ToneToken;
  /** Running bars are striped and animated unless reduced motion is on. */
  running?: boolean;
  /** Seconds left; null shows "Estimating…"; undefined hides the ETA. */
  etaSeconds?: number | null;
  /** Extra line under the bar ("batch 3/8"). */
  detail?: string;
}

/** Progress bar with percentage and ETA (03-ui.md §4.3, §11). */
export function ProgressCell({ value, label, tone = 'accent', running, etaSeconds, detail }: ProgressCellProps) {
  const { t } = useTranslation();
  const reduced = useReducedMotion();
  const percent = formatPercent(Math.min(Math.max(value, 0), 1));
  const eta = etaSeconds === undefined ? null : (formatEta(etaSeconds) ?? t('common:states.estimating'));
  return (
    <Stack gap={2} miw={120}>
      <Progress.Root size="sm" style={{ background: 'var(--parlarr-border)' }}>
        <Progress.Section
          value={value * 100}
          color={`var(--parlarr-${tone})`}
          striped={running}
          animated={running && !reduced}
          aria-label={t('common:progress.label', { label, percent })}
        />
      </Progress.Root>
      <Group justify="space-between" gap="xs" wrap="nowrap">
        <Text size="xs" c="var(--parlarr-text-secondary)">
          {detail ? `${percent} · ${detail}` : percent}
        </Text>
        {eta && (
          <Text size="xs" c="var(--parlarr-text-dimmed)">
            {eta}
          </Text>
        )}
      </Group>
    </Stack>
  );
}
