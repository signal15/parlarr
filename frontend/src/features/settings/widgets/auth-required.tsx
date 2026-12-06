import { Alert, List, Select, Stack, Text } from '@mantine/core';
import { IconShieldLock } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../../../api/client';
import { keys } from '../../../api/keys';
import { alertStyles } from '../../../theme/tone';
import type { HealthCheck } from '../../system/api';
import type { WidgetProps } from '../extension';
import { optionLabel } from '../schema';

/**
 * `x-widget: auth-required` (`general.authenticationRequired`): the standard select with, while
 * the unsaved value is "Disabled for local addresses", the port-forwarder note right below it
 * (03-ui.md §5.11, issue #122).
 */
export default function AuthRequiredWidget({ id, value, onChange, error, disabled, path, schema }: WidgetProps) {
  const { t } = useTranslation();
  return (
    <Stack gap="sm">
      <Select
        id={id}
        maw={380}
        data={(schema.enum ?? []).map((option) => ({ value: String(option), label: optionLabel(t, 'settings:general', path, option) }))}
        value={typeof value === 'string' ? value : null}
        onChange={(next) => next && onChange(next)}
        allowDeselect={false}
        error={error}
        disabled={disabled}
        comboboxProps={{ withinPortal: true }}
      />
      <LocalBypassNote bypass={value === 'disabledForLocalAddresses'} />
    </Stack>
  );
}

/**
 * Why clients behind Docker Desktop or the container's gateway still log in with "Disabled for
 * local addresses" (issue #122), with the current `auth` health warnings (refused forwarders,
 * untrusted proxies).
 */
function LocalBypassNote({ bypass }: { bypass: boolean }) {
  const { t } = useTranslation();
  const health = useQuery({
    queryKey: keys.systemHealth(),
    queryFn: ({ signal }) => api.get<HealthCheck[]>('/system/health', undefined, signal),
    enabled: bypass,
  });
  if (!bypass) return null;
  const warnings = (health.data ?? []).filter((check) => check.source === 'auth' && check.type !== 'ok');
  return (
    <Alert
      variant="light"
      icon={<IconShieldLock size={18} />}
      title={t('settings:security.forwarders.title')}
      styles={alertStyles(warnings.length > 0 ? 'warning' : 'info')}
      maw={720}
      data-testid="local-bypass-note"
    >
      <Text size="sm">{t('settings:security.forwarders.body')}</Text>
      {warnings.length > 0 && (
        <>
          <Text size="sm" fw={600} mt="xs">
            {t('settings:security.forwarders.warnings')}
          </Text>
          <List size="sm" spacing={2}>
            {warnings.map((check) => (
              <List.Item key={check.message}>{check.message}</List.Item>
            ))}
          </List>
        </>
      )}
    </Alert>
  );
}
