import { Badge } from '@mantine/core';
import { useTranslation } from 'react-i18next';
import { statusStyle, type StatusDomain } from '../theme/status';
import { toneStyle } from '../theme/tone';

interface StatusBadgeProps {
  domain: StatusDomain;
  value: string;
}

/** Status with icon and text, never colour alone (03-ui.md §4.3, WCAG 1.4.1). */
export function StatusBadge({ domain, value }: StatusBadgeProps) {
  const { t } = useTranslation();
  const { tone, icon: Icon } = statusStyle(domain, value);
  // Why a status applies (out of date: which changes cause it), where the catalogue explains it.
  const hint = t(`enums:hints.${domain}.${value}`, { defaultValue: '' }) || undefined;
  return (
    <Badge
      title={hint}
      size="sm"
      radius="sm"
      variant="light"
      tt="none"
      fw={500}
      h={18}
      px={6}
      style={toneStyle(tone)}
      leftSection={<Icon size={12} stroke={2} aria-hidden />}
    >
      {t(`enums:${domain}.${value}`, { defaultValue: value })}
    </Badge>
  );
}
