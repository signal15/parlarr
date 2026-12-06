import { Badge, Group, Text } from '@mantine/core';

interface LanguageBadgeProps {
  /** ISO 639-1 (or 639-3) code. */
  code: string;
  /** English name; omitted shows the code only (compact cells). */
  name?: string;
  /** Native name, shown as tooltip. */
  nativeName?: string;
}

/** ISO code in a small mono badge plus the English name (03-ui.md §4.2). */
export function LanguageBadge({ code, name, nativeName }: LanguageBadgeProps) {
  return (
    <Group gap={6} wrap="nowrap" title={nativeName} component="span" display="inline-flex">
      <Badge
        size="xs"
        radius="xs"
        variant="outline"
        ff="monospace"
        tt="lowercase"
        style={{ color: 'var(--parlarr-text-secondary)', borderColor: 'var(--parlarr-border-input)' }}
      >
        {code}
      </Badge>
      {name && (
        <Text span size="sm">
          {name}
        </Text>
      )}
    </Group>
  );
}
