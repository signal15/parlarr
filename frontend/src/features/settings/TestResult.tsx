import { Alert, Text } from '@mantine/core';
import { IconAlertTriangle, IconCircleCheck } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { alertStyles } from '../../theme/tone';
import { humanize } from './schema';
import type { CheckResult } from './types';

/** Inline outcome of a Test button: success or danger alert with `message` and `details`. */
export function TestResult({ result }: { result: CheckResult }) {
  const { t } = useTranslation();
  const details = Object.entries(result.details ?? {});
  const show = (value: unknown) => {
    if (typeof value === 'boolean') return t(value ? 'settings:test.yes' : 'settings:test.no');
    return value === null || value === undefined ? '–' : String(value);
  };
  return (
    <Alert
      variant="light"
      role={result.ok ? 'status' : 'alert'}
      icon={result.ok ? <IconCircleCheck size={18} /> : <IconAlertTriangle size={18} />}
      title={t(result.ok ? 'settings:test.ok' : 'settings:test.failed')}
      styles={alertStyles(result.ok ? 'success' : 'danger')}
      data-testid="test-result"
      mb="md"
    >
      <Text size="sm">{result.message}</Text>
      {details.length > 0 && (
        <Text component="dl" size="xs" mt={6} style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '2px 12px' }}>
          {details.map(([key, value]) => (
            <div key={key} style={{ display: 'contents' }}>
              <Text component="dt" size="xs" c="var(--parlarr-text-secondary)">
                {t(`settings:test.details.${key}`, { defaultValue: humanize(key) })}
              </Text>
              <Text component="dd" size="xs" m={0} ff="monospace" style={{ overflowWrap: 'anywhere' }}>
                {show(value)}
              </Text>
            </div>
          ))}
        </Text>
      )}
    </Alert>
  );
}
