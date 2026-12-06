import { Button, Stack, Text, ThemeIcon, Title } from '@mantine/core';
import type { Icon } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router';
import { toneStyle } from '../theme/tone';

interface EmptyStateProps {
  icon: Icon;
  title: string;
  description: string;
  /** Primary action: where the missing thing gets created, or "Clear filters". */
  action?: { label: string; onClick?: () => void; to?: string };
  children?: ReactNode;
}

/** Icon, one-line title, one sentence and the next step (03-ui.md §4.1). */
export function EmptyState({ icon: Icon, title, description, action, children }: EmptyStateProps) {
  return (
    <Stack align="center" gap="sm" py={48} px="md" ta="center" data-testid="empty-state">
      <ThemeIcon size={56} radius="xl" style={toneStyle('accent')} aria-hidden>
        <Icon size={28} stroke={1.5} />
      </ThemeIcon>
      <Title order={2} size="h3">
        {title}
      </Title>
      <Text size="sm" c="var(--parlarr-text-secondary)" maw={420}>
        {description}
      </Text>
      {action &&
        (action.to ? (
          <Button component={Link} to={action.to} size="sm" mt="xs">
            {action.label}
          </Button>
        ) : (
          <Button onClick={action.onClick} size="sm" mt="xs">
            {action.label}
          </Button>
        ))}
      {children}
    </Stack>
  );
}
