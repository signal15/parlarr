import { Alert, Text } from '@mantine/core';
import { IconWorld } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { alertStyles } from '../../../theme/tone';
import { hostOf, isPublicHost } from '../privacy';
import { useSystemStatus } from '../queries';
import { getAt } from '../schema';
import type { TabExtensionProps } from '../extension';

/**
 * Privacy notice (D14, spec §5): shown while the remote backend's URL is outside the local
 * network, judged from the typed URL, the last Test (`details.audioLeavesLocalNetwork`) and, for
 * the saved URL, `system/status.transcriptionLeavesLocalNetwork`.
 */
export function Before({ values, saved, tests }: TabExtensionProps) {
  const { t } = useTranslation();
  const status = useSystemStatus();
  const current = values.transcription;
  if (!current || current.backend !== 'remote') return null;
  const baseUrl = String(getAt(current, 'remote.baseUrl') ?? '').trim();
  if (!baseUrl) return null;
  const unchanged = saved.transcription?.backend === 'remote' && getAt(saved.transcription, 'remote.baseUrl') === baseUrl;
  const leaves =
    tests.transcription?.details?.audioLeavesLocalNetwork === true ||
    isPublicHost(baseUrl) ||
    (unchanged && status.data?.transcriptionLeavesLocalNetwork === true);
  if (!leaves) return null;
  return (
    <Alert
      variant="light"
      icon={<IconWorld size={18} />}
      title={t('settings:privacy.title')}
      styles={alertStyles('info')}
      mb="lg"
      maw={1080}
      data-testid="privacy-notice"
    >
      <Text size="sm">{t('settings:privacy.message', { host: hostOf(baseUrl) })}</Text>
    </Alert>
  );
}
