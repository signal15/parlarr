import { ActionIcon, Autocomplete, Button, Group, Input, Select, Stack, Text } from '@mantine/core';
import { IconAlertTriangle, IconPlus, IconTrash } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../../../api/client';
import type { components } from '../../../api/schema';
import { keys } from '../../../api/keys';
import type { WidgetProps } from '../extension';
import classes from '../settings.module.css';

type FontInfo = components['schemas']['FontInfo'];

/** Script values a font can be chosen for (`parlarr.core.scripts.Script`, without Other). */
const SCRIPTS = [
  'Latin', 'Cyrillic', 'Greek', 'Arabic', 'Hebrew', 'Han', 'Hiragana', 'Katakana', 'Hangul', 'Thai', 'Lao', 'Khmer',
  'Myanmar', 'Devanagari', 'Bengali', 'Gurmukhi', 'Gujarati', 'Oriya', 'Tamil', 'Telugu', 'Kannada', 'Malayalam',
  'Sinhala', 'Georgian', 'Armenian', 'Ethiopic',
];

/** `x-widget: font-map`: font family per language code or script, from `GET /style/fonts`. */
export default function FontMapWidget({ id, labelId, value, onChange, error, disabled }: WidgetProps) {
  const { t } = useTranslation();
  const entries = value && typeof value === 'object' && !Array.isArray(value) ? Object.entries(value as Record<string, unknown>).map(([k, v]) => [k, String(v ?? '')] as const) : [];
  const fonts = useQuery({
    queryKey: keys.fonts(),
    queryFn: ({ signal }) => api.get<FontInfo[]>('/style/fonts', undefined, signal),
    staleTime: 60_000,
  });
  const byFamily = new Map((fonts.data ?? []).map((font) => [font.family, font]));
  const setRows = (rows: (readonly [string, string])[]) => onChange(Object.fromEntries(rows));
  const setRow = (i: number, key: string, family: string) => setRows(entries.map((row, j) => (j === i ? [key, family] : row)));
  const options = (current: string) => {
    const known = (fonts.data ?? []).map((font) => ({
      value: font.family,
      label: font.available ? font.family : t('style:fonts.notInstalledOption', { family: font.family }),
      disabled: !font.available && font.family !== current,
    }));
    return current && !byFamily.has(current) ? [{ value: current, label: t('style:fonts.notInstalledOption', { family: current }), disabled: false }, ...known] : known;
  };
  const unused = SCRIPTS.find((script) => !entries.some(([key]) => key === script)) ?? '';

  return (
    <div role="group" aria-labelledby={labelId} className={classes.long}>
      <Stack gap={6}>
        {entries.map(([key, family], i) => {
          const missing = family !== '' && fonts.isSuccess && !byFamily.get(family)?.available;
          return (
            <div key={i} data-testid="font-row">
              <Group gap={6} wrap="nowrap">
                <Autocomplete
                  id={i === 0 ? id : undefined}
                  w={140}
                  miw={110}
                  data={SCRIPTS}
                  value={key}
                  placeholder={t('style:fonts.keyPlaceholder')}
                  aria-label={t('style:fonts.key', { number: i + 1 })}
                  onChange={(next) => setRow(i, next.trim(), family)}
                  disabled={disabled}
                  comboboxProps={{ withinPortal: true }}
                />
                <Select
                  flex={1}
                  miw={0}
                  searchable
                  data={options(family)}
                  value={family || null}
                  placeholder={fonts.isPending ? t('common:states.loading') : t('style:fonts.familyPlaceholder')}
                  nothingFoundMessage={t('style:fonts.nothingFound')}
                  aria-label={t('style:fonts.family', { number: i + 1 })}
                  onChange={(next) => setRow(i, key, next ?? '')}
                  disabled={disabled}
                  comboboxProps={{ withinPortal: true }}
                />
                <ActionIcon variant="subtle" color="gray" size={36} aria-label={t('settings:form.remove', { number: i + 1 })} onClick={() => setRows(entries.filter((_, j) => j !== i))} disabled={disabled}>
                  <IconTrash size={16} />
                </ActionIcon>
              </Group>
              {missing && (
                <Group gap={4} mt={2} wrap="nowrap">
                  <IconAlertTriangle size={14} color="var(--parlarr-warning)" aria-hidden />
                  <Text size="xs" c="var(--parlarr-text-secondary)">
                    {t('style:fonts.missing', { family })}
                  </Text>
                </Group>
              )}
            </div>
          );
        })}
      </Stack>
      {entries.length === 0 && (
        <Text size="sm" c="var(--parlarr-text-secondary)" mb={4}>
          {t('style:fonts.empty')}
        </Text>
      )}
      {fonts.isError && (
        <Text size="xs" c="var(--parlarr-text-secondary)" mt={4}>
          {t('style:fonts.loadFailed')}
        </Text>
      )}
      {error && <Input.Error mt={6}>{error}</Input.Error>}
      <Button mt="xs" variant="default" size="xs" leftSection={<IconPlus size={14} />} onClick={() => setRows([...entries, [unused, '']])} disabled={disabled}>
        {t('settings:form.add')}
      </Button>
    </div>
  );
}
