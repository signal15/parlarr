import { Button, Group, SegmentedControl, Switch, Text, TextInput } from '@mantine/core';
import { IconPlugConnected } from '@tabler/icons-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FieldRow } from '../settings/SchemaForm';
import { getAt, setAt, type JsonSchema, type Values } from '../settings/schema';
import settingsClasses from '../settings/settings.module.css';
import { TestResult } from '../settings/TestResult';
import type { CheckResult } from '../settings/types';
import type { StepProps } from './frame';
import classes from './setup.module.css';
import { SectionForm, SectionStep, useSections } from './sections';

const PROVIDERS = ['anthropic', 'openai_compatible'] as const;
type Provider = (typeof PROVIDERS)[number];

const BASE_URL = 'anthropic.baseUrl';
/** Fields per provider (its connection); the model field is rendered flat below them. */
const FIELDS: Record<Provider, string[]> = {
  anthropic: ['anthropic.apiKey', BASE_URL],
  openai_compatible: ['openaiCompatible.baseUrl', 'openaiCompatible.apiKey'],
};
const BUDGETS = ['jobLimitUsd', 'dailyLimitUsd', 'monthlyLimitUsd'];
const MODEL = 'models.translation.model';

/** The Anthropic base URL is an optional advanced field in the wizard (issue #100); Settings shows it plainly. */
const advancedBaseUrl = (schema: JsonSchema): JsonSchema =>
  schema.properties?.anthropic ? setAt(schema, 'properties.anthropic.properties.baseUrl.x-advanced', true) : schema;

const providerOf = (values: Values | undefined): Provider =>
  getAt(values, 'models.translation.provider') === 'openai_compatible' ? 'openai_compatible' : 'anthropic';

/**
 * Step `translation`: Anthropic or an OpenAI-compatible server (key, URL), the translation model,
 * Test, and the budget caps (job, day, month). Saves `translation` and `budgets`.
 */
export function TranslationStep(props: StepProps) {
  const { t } = useTranslation();
  const [result, setResult] = useState<CheckResult>();
  const [testing, setTesting] = useState(false);
  const [advanced, setAdvanced] = useState<boolean>();
  const sections = useSections([
    { name: 'translation', fields: (values) => FIELDS[providerOf(values)], adjust: advancedBaseUrl },
    { name: 'budgets', fields: BUDGETS },
  ]);
  const values = sections.values.translation;
  const chosen = providerOf(values);
  const model = String(getAt(values, MODEL) ?? '');
  // Shown when switched on, when a non-default URL is saved, or when it has an error.
  const urlDefault = (getAt(sections.picked.translation, 'properties.anthropic.properties.baseUrl') as JsonSchema | undefined)?.default;
  const showAdvanced = Boolean(sections.errors.translation?.[BASE_URL]) || (advanced ?? getAt(sections.saved.translation, BASE_URL) !== urlDefault);

  const pick = (next: string) => {
    setResult(undefined);
    if (values) sections.setValue('translation', setAt(values, 'models.translation.provider', next), 'models.translation');
  };
  const test = async () => {
    setTesting(true);
    setResult(await sections.test('translation'));
    setTesting(false);
  };

  return (
    <SectionStep
      {...props}
      sections={sections}
      skippable
      testFailed={result?.ok === false}
      extra={() => (model.trim() ? {} : { translation: { [MODEL]: t('settings:validation.required') } })}
    >
      <Text size="sm" c="var(--parlarr-text-secondary)" mb="md">
        {t('setup:translation.privacy')}
      </Text>
      <div className={classes.field}>
        <Text component="div" size="sm" fw={500} id="setup-provider" mb={4}>
          {t('setup:translation.provider')}
        </Text>
        <SegmentedControl
          aria-labelledby="setup-provider"
          value={chosen}
          onChange={pick}
          data={PROVIDERS.map((value) => ({ value, label: t(`setup:translation.providers.${value}`) }))}
          disabled={testing}
          fullWidth
          maw={420}
        />
      </div>
      <SectionForm sections={sections} name="translation" disabled={testing} showAdvanced={chosen === 'anthropic' && showAdvanced} />
      {values && (
        <FieldRow id="setup-translation-model" label={t('setup:translation.model')} required help={t('setup:translation.modelHelp')}>
          <TextInput
            id="setup-translation-model"
            className={settingsClasses.long}
            value={model}
            onChange={(event) => sections.setValue('translation', setAt(values, MODEL, event.currentTarget.value), MODEL)}
            error={sections.errors.translation?.[MODEL]}
            disabled={testing}
          />
        </FieldRow>
      )}
      <Group mt="md" gap="sm" justify="space-between">
        <Button variant="default" leftSection={<IconPlugConnected size={16} />} loading={testing} onClick={() => void test()}>
          {t('settings:toolbar.test')}
        </Button>
        {chosen === 'anthropic' && values && (
          <Switch
            label={t('setup:translation.showAdvanced')}
            checked={showAdvanced}
            onChange={(event) => setAdvanced(event.currentTarget.checked)}
            disabled={testing}
          />
        )}
      </Group>
      {result && (
        <div style={{ marginTop: 'var(--mantine-spacing-md)' }}>
          <TestResult result={result} />
        </div>
      )}
      <section className={classes.block} aria-labelledby="setup-budgets">
        <h3 className={classes.blockTitle} id="setup-budgets">
          {t('setup:translation.budgets')}
        </h3>
        <Text size="sm" c="var(--parlarr-text-secondary)" mb="xs">
          {t('setup:translation.budgetsHelp')}
        </Text>
        <SectionForm sections={sections} name="budgets" />
      </section>
    </SectionStep>
  );
}
