import {
  Alert,
  Button,
  Checkbox,
  Divider,
  Group,
  Modal,
  MultiSelect,
  NumberInput,
  Radio,
  Select,
  SimpleGrid,
  Stack,
  Switch,
  TagsInput,
  Text,
  TextInput,
} from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconAlertTriangle } from '@tabler/icons-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import { keys } from '../../api/keys';
import { errorMessage, fieldErrors } from '../../lib/errors';
import { formatUsd } from '../../lib/format';
import { alertStyles } from '../../theme/tone';
import { useLanguages } from '../settings/queries';
import { LAYOUTS, useLanguageSettings, useLibraryConnections, type RuleCreate, type RulePreview, type RuleResource } from './data';
import classes from './recommendations.module.css';

const SCOPES = ['all', 'latest_season', 'new_only'] as const;
const PREVIEW_SHOWN = 20;

export const NEW_RULE: RuleCreate = {
  name: '',
  enabled: true,
  onImport: true,
  scheduled: false,
  kinds: ['movie', 'series'],
  connectionIds: [],
  languages: [],
  tags: [],
  qualityProfiles: [],
  episodeScope: 'new_only',
  layout: null,
  maxCostUsdPerItem: null,
  maxItemsPerRun: 20,
};

/** The editable fields of a stored rule. */
export function ruleBody(rule: RuleResource): RuleCreate {
  return Object.fromEntries(Object.keys(NEW_RULE).map((key) => [key, rule[key as keyof RuleCreate]])) as RuleCreate;
}

interface RuleEditorProps {
  rule: RuleResource | null;
  onClose: () => void;
}

/** Rule editor (03-ui.md §5.9), built by hand from `RuleCreate`; "Preview" lists what a run would target. */
export function RuleEditor({ rule, onClose }: RuleEditorProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const queryClient = useQueryClient();
  const languages = useLanguages();
  const settings = useLanguageSettings();
  const connections = useLibraryConnections();
  const [form, setForm] = useState<RuleCreate>(rule ? ruleBody(rule) : NEW_RULE);
  const [touched, setTouched] = useState(false);
  // Number inputs hold text while typing ("2."); converted when the rule is sent.
  const [maxCost, setMaxCost] = useState<string | number>(form.maxCostUsdPerItem ?? '');
  const [maxItems, setMaxItems] = useState<string | number>(form.maxItemsPerRun ?? 20);
  const set = <K extends keyof RuleCreate>(key: K, value: RuleCreate[K]) => setForm((current) => ({ ...current, [key]: value }));

  const errors = {
    name: form.name.trim() ? null : t('recommendations:editor.nameRequired'),
    kinds: form.kinds.length ? null : t('recommendations:editor.kindRequired'),
    triggers: form.onImport || form.scheduled ? null : t('recommendations:editor.triggerRequired'),
  };
  const invalid = Object.values(errors).some(Boolean);

  const save = useMutation({
    mutationFn: (body: RuleCreate) => (rule ? api.put<RuleResource>(`/rules/${rule.id}`, body) : api.post<RuleResource>('/rules', body)),
    onSuccess: () => {
      notifications.show({ title: t('recommendations:editor.saved'), message: form.name });
      void queryClient.invalidateQueries({ queryKey: keys.rules() });
      onClose();
    },
  });
  const preview = useMutation({ mutationFn: (body: RuleCreate) => api.post<RulePreview>('/rules/preview', body) });

  const body = (): RuleCreate => ({
    ...form,
    name: form.name.trim(),
    maxCostUsdPerItem: maxCost === '' ? null : Number(maxCost),
    maxItemsPerRun: maxItems === '' ? 20 : Number(maxItems),
  });
  const submit = () => {
    setTouched(true);
    if (!invalid) save.mutate(body());
  };
  const show = (error: string | null) => (touched ? error : null);
  // 422 details from the server, next to their field (03-ui.md §7.5); list items map to their list.
  const server = fieldErrors(save.error ?? preview.error);
  const fromServer = (name: string) => Object.entries(server).find(([path]) => path === name || path.startsWith(`${name}.`))?.[1] ?? null;
  const languageOptions = [
    ...(settings.data?.learningLanguages ?? []).map((l) => l.code),
    ...(languages.data ?? []).map((l) => l.code),
  ].filter((code, i, all) => all.indexOf(code) === i);
  const nameOf = (code: string) => languages.data?.find((l) => l.code === code)?.name ?? code;

  return (
    <Modal
      opened
      onClose={onClose}
      title={t(rule ? 'recommendations:editor.titleEdit' : 'recommendations:editor.titleNew')}
      size="lg"
      fullScreen={mobile}
      radius="lg"
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
    >
      <form
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        <Stack gap="md">
          <Group align="flex-end" gap="md" wrap="wrap">
            <TextInput
              flex={1}
              miw={200}
              label={t('recommendations:editor.name')}
              required
              maxLength={128}
              value={form.name}
              error={show(errors.name) ?? fromServer('name')}
              onChange={(event) => set('name', event.currentTarget.value)}
              data-autofocus
            />
            <Switch label={t('recommendations:editor.enabled')} checked={form.enabled} onChange={(event) => set('enabled', event.currentTarget.checked)} mb={8} />
          </Group>
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
          <Checkbox.Group
            label={t('recommendations:editor.triggers')}
            error={show(errors.triggers)}
            value={[...(form.onImport ? ['onImport'] : []), ...(form.scheduled ? ['scheduled'] : [])]}
            onChange={(value) => setForm((current) => ({ ...current, onImport: value.includes('onImport'), scheduled: value.includes('scheduled') }))}
          >
            <Stack gap="xs" mt={6}>
              <Checkbox value="onImport" label={t('recommendations:editor.onImport')} description={t('recommendations:editor.onImportHelp')} />
              <Checkbox value="scheduled" label={t('recommendations:editor.scheduled')} description={t('recommendations:editor.scheduledHelp')} />
            </Stack>
          </Checkbox.Group>
          <Checkbox.Group
            label={t('recommendations:editor.kinds')}
            error={show(errors.kinds) ?? fromServer('kinds')}
            value={form.kinds}
            onChange={(value) => set('kinds', value as RuleCreate['kinds'])}
          >
            <Stack gap="xs" mt={6}>
              <Checkbox value="movie" label={t('recommendations:filters.kinds.movie')} />
              <Checkbox value="series" label={t('recommendations:filters.kinds.series')} />
            </Stack>
          </Checkbox.Group>
          </SimpleGrid>
          <Divider />
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
          <MultiSelect
            label={t('recommendations:editor.connections')}
            error={fromServer('connectionIds')}
            description={t('recommendations:editor.anyHelp')}
            placeholder={form.connectionIds?.length ? undefined : t('recommendations:rules.any')}
            data={(connections.data ?? []).map((c) => ({ value: String(c.id), label: c.name }))}
            value={(form.connectionIds ?? []).map(String)}
            onChange={(value) => set('connectionIds', value.map(Number))}
            clearable
          />
          <MultiSelect
            label={t('recommendations:editor.languages')}
            error={fromServer('languages')}
            description={t('recommendations:editor.anyHelp')}
            placeholder={form.languages?.length ? undefined : t('recommendations:rules.any')}
            data={languageOptions.map((code) => ({ value: code, label: `${nameOf(code)} (${code})` }))}
            value={form.languages ?? []}
            onChange={(value) => set('languages', value)}
            searchable
            clearable
          />
          </SimpleGrid>
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md">
          <TagsInput
            label={t('recommendations:editor.tags')}
            error={fromServer('tags')}
            description={t('recommendations:editor.tagsHelp')}
            value={form.tags ?? []}
            onChange={(value) => set('tags', value)}
            clearable
          />
          <TagsInput
            label={t('recommendations:editor.qualityProfiles')}
            error={fromServer('qualityProfiles')}
            description={t('recommendations:editor.qualityHelp')}
            value={form.qualityProfiles ?? []}
            onChange={(value) => set('qualityProfiles', value)}
            clearable
          />
          </SimpleGrid>
          <Radio.Group label={t('recommendations:editor.episodeScope')} value={form.episodeScope} onChange={(value) => set('episodeScope', value as RuleCreate['episodeScope'])}>
            <Stack gap="xs" mt={6}>
              {SCOPES.map((scope) => (
                <Radio key={scope} value={scope} label={t(`recommendations:rules.scope.${scope}`)} description={t(`recommendations:rules.scopeHelp.${scope}`)} />
              ))}
            </Stack>
          </Radio.Group>
          <Group gap="md" grow wrap={mobile ? 'wrap' : 'nowrap'} align="flex-start">
            <Select
              label={t('recommendations:editor.layout')}
              value={form.layout ?? 'default'}
              onChange={(value) => set('layout', !value || value === 'default' ? null : (value as RuleCreate['layout']))}
              allowDeselect={false}
              data={['default', ...LAYOUTS].map((value) => ({ value, label: t(`recommendations:rules.layout.${value}`) }))}
            />
            <NumberInput
              label={t('recommendations:editor.maxItems')}
              error={fromServer('maxItemsPerRun')}
              min={1}
              max={1000}
              allowDecimal={false}
              value={maxItems}
              onChange={setMaxItems}
            />
          </Group>
          <NumberInput
            label={t('recommendations:editor.maxCost')}
            error={fromServer('maxCostUsdPerItem')}
            description={t('recommendations:editor.maxCostHelp')}
            min={0}
            decimalScale={2}
            prefix="$"
            placeholder={t('recommendations:editor.noLimit')}
            value={maxCost}
            onChange={setMaxCost}
          />
          {preview.data && <PreviewResult preview={preview.data} />}
          {(save.error ?? preview.error) && (
            <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('danger')} role="alert">
              {errorMessage(save.error ?? preview.error, t)}
            </Alert>
          )}
          <Group className={classes.editorFooter} justify="space-between" gap="sm" wrap="wrap">
            <Button
              variant="default"
              loading={preview.isPending}
              onClick={() => {
                setTouched(true);
                if (!invalid) preview.mutate(body());
              }}
            >
              {t('recommendations:editor.preview')}
            </Button>
            <Group gap="sm">
              <Button variant="default" onClick={onClose} disabled={save.isPending}>
                {t('common:actions.cancel')}
              </Button>
              <Button type="submit" loading={save.isPending}>
                {t('recommendations:editor.save')}
              </Button>
            </Group>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

function PreviewResult({ preview }: { preview: RulePreview }) {
  const { t } = useTranslation();
  const shown = preview.matches.slice(0, PREVIEW_SHOWN);
  const more = preview.totalMatches - shown.length;
  return (
    <Stack gap={6} role="status" aria-label={t('recommendations:editor.previewHeading')}>
      <Text size="sm" fw={600}>
        {t('recommendations:editor.previewMatches', { count: preview.totalMatches })}
        {' · '}
        {preview.estimatedCostUsd === null
          ? t('recommendations:editor.previewUnknown')
          : t('recommendations:editor.previewCost', { cost: formatUsd(preview.estimatedCostUsd) })}
      </Text>
      {shown.length === 0 ? (
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {t('recommendations:editor.previewNone')}
        </Text>
      ) : (
        <ul className={classes.previewList}>
          {shown.map((target) => (
            <li key={target.mediaFileId}>{target.title}</li>
          ))}
          {more > 0 && <li>{t('recommendations:editor.previewMore', { count: more })}</li>}
        </ul>
      )}
    </Stack>
  );
}
