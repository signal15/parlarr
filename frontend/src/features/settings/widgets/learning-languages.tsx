import { ActionIcon, Badge, Box, Group, Input, Select, Switch, Text } from '@mantine/core';
import { IconArrowDown, IconArrowUp, IconGripVertical, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { languageLabel, useLanguages, useTransliterationSchemes } from '../queries';
import classes from '../settings.module.css';
import type { WidgetProps } from '../extension';

interface LearningLanguage {
  code: string;
  transliteration: boolean;
  scheme: string | null;
}

const asRows = (value: unknown): LearningLanguage[] =>
  Array.isArray(value)
    ? value.map((row: Partial<LearningLanguage>) => ({ code: String(row?.code ?? ''), transliteration: row?.transliteration ?? true, scheme: row?.scheme ?? null }))
    : [];

/**
 * `x-widget: learning-languages` (03-ui.md §7.3): ordered rows (order = priority) with drag handle
 * and up/down buttons, a transliteration switch for scripts that need it, and the scheme picker
 * from `GET /transliteration/schemes` (hidden while that route answers 404). The native language
 * and languages already listed are not offered.
 */
export default function LearningLanguagesWidget({ id, labelId, value, onChange, error, disabled, root }: WidgetProps) {
  const { t } = useTranslation();
  const languages = useLanguages();
  const schemes = useTransliterationSchemes();
  const [dragging, setDragging] = useState<number | null>(null);
  const rows = asRows(value);
  const byCode = new Map((languages.data ?? []).map((language) => [language.code, language]));
  const native = typeof root.nativeLanguage === 'string' ? root.nativeLanguage : null;
  const taken = new Set(rows.map((row) => row.code));
  const addable = (languages.data ?? []).filter((language) => language.code !== native && !taken.has(language.code));

  const update = (next: LearningLanguage[]) => onChange(next);
  const move = (from: number, to: number) => {
    if (to < 0 || to >= rows.length || from === to) return;
    const next = [...rows];
    next.splice(to, 0, ...next.splice(from, 1));
    update(next);
  };
  const patch = (i: number, change: Partial<LearningLanguage>) => update(rows.map((row, j) => (j === i ? { ...row, ...change } : row)));

  return (
    <div role="group" aria-labelledby={labelId}>
      {rows.map((row, i) => {
        const language = byCode.get(row.code);
        const options = schemes.data?.find((entry) => entry.language === row.code);
        const schemeData = (options?.schemes ?? []).map((scheme) => ({ value: String(scheme.id), label: String(scheme.name ?? scheme.id) }));
        return (
          <div
            key={row.code || i}
            className={classes.listRow}
            data-dragging={dragging === i || undefined}
            data-testid="learning-language-row"
            onDragOver={(event) => dragging !== null && event.preventDefault()}
            onDrop={(event) => {
              event.preventDefault();
              if (dragging !== null) move(dragging, i);
              setDragging(null);
            }}
          >
            <span
              className={classes.dragHandle}
              draggable={!disabled}
              onDragStart={(event) => {
                event.dataTransfer.effectAllowed = 'move';
                event.dataTransfer.setData('text/plain', String(i));
                setDragging(i);
              }}
              onDragEnd={() => setDragging(null)}
              title={t('settings:widgets.learningLanguages.drag')}
              aria-hidden
            >
              <IconGripVertical size={16} />
            </span>
            <Badge variant="default" radius="sm" w={28} px={0}>
              {i + 1}
            </Badge>
            <Box flex="1 1 200px" miw={0}>
              <Text size="sm" fw={500} truncate>
                {language ? languageLabel(language) : row.code}
              </Text>
            </Box>
            {language?.needsTransliteration && (
              <Switch
                size="sm"
                label={t('settings:widgets.learningLanguages.transliteration')}
                checked={row.transliteration}
                onChange={(event) => patch(i, { transliteration: event.currentTarget.checked })}
                disabled={disabled}
              />
            )}
            {language?.needsTransliteration && row.transliteration && options && schemeData.length > 0 && (
              <Select
                size="xs"
                w={180}
                data={schemeData}
                value={row.scheme}
                onChange={(next) => patch(i, { scheme: next })}
                clearable
                placeholder={t('settings:widgets.learningLanguages.defaultScheme', { name: schemeData.find((scheme) => scheme.value === options.defaultScheme)?.label ?? options.defaultScheme ?? '' })}
                aria-label={t('settings:widgets.learningLanguages.scheme', { language: language.name })}
                disabled={disabled}
              />
            )}
            <Group gap={2} wrap="nowrap" ml="auto">
              <ActionIcon variant="subtle" color="gray" size={32} aria-label={t('settings:form.moveUp', { number: i + 1 })} disabled={disabled || i === 0} onClick={() => move(i, i - 1)}>
                <IconArrowUp size={16} />
              </ActionIcon>
              <ActionIcon
                variant="subtle"
                color="gray"
                size={32}
                aria-label={t('settings:form.moveDown', { number: i + 1 })}
                disabled={disabled || i === rows.length - 1}
                onClick={() => move(i, i + 1)}
              >
                <IconArrowDown size={16} />
              </ActionIcon>
              <ActionIcon
                variant="subtle"
                color="gray"
                size={32}
                aria-label={t('settings:widgets.learningLanguages.remove', { language: language?.name ?? row.code })}
                disabled={disabled}
                onClick={() => update(rows.filter((_, j) => j !== i))}
              >
                <IconTrash size={16} />
              </ActionIcon>
            </Group>
          </div>
        );
      })}
      {rows.length === 0 && (
        <Text size="sm" c="var(--parlarr-text-secondary)" mb={6}>
          {t('settings:widgets.learningLanguages.empty')}
        </Text>
      )}
      {error && <Input.Error mt={6}>{error}</Input.Error>}
      <Select
        id={id}
        mt="xs"
        maw={380}
        data={addable.map((language) => ({ value: language.code, label: languageLabel(language) }))}
        value={null}
        onChange={(code) => code && update([...rows, { code, transliteration: true, scheme: null }])}
        searchable
        placeholder={t('settings:widgets.learningLanguages.add')}
        nothingFoundMessage={t('settings:widgets.language.nothingFound')}
        disabled={disabled || languages.isPending}
      />
    </div>
  );
}
