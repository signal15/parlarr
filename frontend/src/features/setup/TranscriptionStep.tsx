import { Button, Group } from '@mantine/core';
import { IconPlugConnected } from '@tabler/icons-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useSystemStatus } from '../settings/queries';
import type { JsonSchema } from '../settings/schema';
import { Before as PrivacyNotice } from '../settings/tabs/transcription';
import { TestResult } from '../settings/TestResult';
import type { CheckResult } from '../settings/types';
import type { StepProps } from './frame';
import { SectionForm, SectionStep, useSections } from './sections';

const FIELDS = ['backend', 'remote.baseUrl', 'remote.apiKey', 'remote.model', 'local.model', 'local.device'];

/** The backend choice without `local` when this install has no faster-whisper (03-ui.md §5.2). */
export function withoutLocal(schema: JsonSchema): JsonSchema {
  const backend = schema.properties?.backend;
  if (!backend?.enum) return schema;
  return { ...schema, properties: { ...schema.properties, backend: { ...backend, enum: backend.enum.filter((value) => value !== 'local') } } };
}

/**
 * Step `transcription`: remote server (URL, model, key), local faster-whisper (only when the image
 * has it) or none; Test with the unsaved values; the privacy notice while audio would leave the
 * local network (D14).
 */
export function TranscriptionStep(props: StepProps) {
  const { t } = useTranslation();
  const status = useSystemStatus();
  const local = status.data?.localWhisperAvailable === true;
  const sections = useSections([{ name: 'transcription', fields: FIELDS, adjust: local ? undefined : withoutLocal }]);
  const [tested, setTested] = useState<{ backend: unknown; result: CheckResult }>();
  const [testing, setTesting] = useState(false);
  const values = sections.values.transcription;
  // A result belongs to the backend it tested: after a switch the step neither shows it nor asks.
  const result = tested?.backend === values?.backend ? tested?.result : undefined;

  const test = async () => {
    setTesting(true);
    const backend = values?.backend;
    setTested({ backend, result: await sections.test('transcription') });
    setTesting(false);
  };

  return (
    <SectionStep {...props} sections={sections} skippable testFailed={result?.ok === false}>
      <PrivacyNotice
        values={{ transcription: values }}
        saved={{ transcription: sections.saved.transcription }}
        tests={{ transcription: result }}
        showAdvanced={false}
      />
      <SectionForm sections={sections} name="transcription" disabled={testing} />
      {values?.backend !== 'none' && (
        <Group mt="md" gap="sm">
          <Button variant="default" leftSection={<IconPlugConnected size={16} />} loading={testing} onClick={() => void test()}>
            {t('settings:toolbar.test')}
          </Button>
        </Group>
      )}
      {result && (
        <div style={{ marginTop: 'var(--mantine-spacing-md)' }}>
          <TestResult result={result} />
        </div>
      )}
    </SectionStep>
  );
}
