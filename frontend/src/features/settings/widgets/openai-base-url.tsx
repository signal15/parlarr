import { Text, TextInput } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../../../api/client';
import { keys } from '../../../api/keys';
import type { WidgetProps } from '../extension';
import { useSystemStatus } from '../queries';
import { getAt, type Values } from '../schema';

/**
 * `x-widget: openai-base-url` (`translation.openaiCompatible.baseUrl`, issue #10): the API URL,
 * with one line under it while the saved URL is on the local network
 * (`system/status.translationServerLocal`): models on that server cost nothing without a row in
 * the price table. An edited, unsaved URL hides the line until it is saved.
 */
export default function OpenAiBaseUrlWidget({ id, value, onChange, error, disabled, schema, help }: WidgetProps) {
  const { t } = useTranslation();
  const status = useSystemStatus();
  const saved = useQuery({
    queryKey: keys.settings('translation'),
    queryFn: ({ signal }) => api.get<Values>('/settings/translation', undefined, signal),
  });
  const url = typeof value === 'string' ? value : '';
  const local = status.data?.translationServerLocal === true && url.trim() !== '' && url.trim() === getAt(saved.data, 'openaiCompatible.baseUrl');
  return (
    <>
      <TextInput
        id={id}
        value={url}
        onChange={(event) => onChange(event.currentTarget.value)}
        placeholder={t('settings:translation.openaiCompatible.baseUrl.placeholder')}
        maxLength={schema.maxLength}
        error={error}
        description={help}
        disabled={disabled}
        inputWrapperOrder={['input', 'error', 'description']}
        styles={{ wrapper: { maxWidth: 600 } }}
      />
      {local && (
        <Text size="sm" mt={6} c="var(--parlarr-text-secondary)" data-testid="local-server-note">
          {t('settings:widgets.openaiBaseUrl.localServer')}
        </Text>
      )}
    </>
  );
}
OpenAiBaseUrlWidget.ownsHelp = true;
