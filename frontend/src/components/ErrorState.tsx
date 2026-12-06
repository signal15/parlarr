import { Alert, Button, Code, Group, Text } from '@mantine/core';
import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { ApiError } from '../api/client';
import { errorMessage } from '../lib/errors';
import { CopyButtonIcon } from './CopyField';
import { alertStyles } from '../theme/tone';

interface ErrorStateProps {
  error: unknown;
  /** Re-runs the failed query. */
  onRetry?: () => void;
  /** Section-level errors get a smaller title (the rest of the page stays usable). */
  section?: boolean;
}

/** Danger alert with the API message, the copyable request id and Retry (03-ui.md §4.1, UX-11). */
export function ErrorState({ error, onRetry, section }: ErrorStateProps) {
  const { t } = useTranslation();
  const requestId = error instanceof ApiError ? error.requestId : null;
  return (
    <Alert
      variant="light"
      icon={<IconAlertTriangle size={20} />}
      title={t(section ? 'common:states.sectionError' : 'common:states.pageError')}
      role="alert"
      data-testid="error-state"
      styles={alertStyles('danger')}
    >
      <Text size="sm">{errorMessage(error, t)}</Text>
      <Group gap="xs" mt="sm" wrap="wrap">
        {requestId && (
          <Group gap={4} wrap="nowrap">
            <Text size="xs" c="var(--parlarr-text-secondary)">
              {t('common:states.requestId')}
            </Text>
            <Code>{requestId}</Code>
            <CopyButtonIcon value={requestId} />
          </Group>
        )}
        {onRetry && (
          <Button size="xs" variant="default" leftSection={<IconRefresh size={14} />} onClick={onRetry} ml="auto">
            {t('common:actions.retry')}
          </Button>
        )}
      </Group>
    </Alert>
  );
}
