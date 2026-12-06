import { ActionIcon, Button, Group, Input, TextInput } from '@mantine/core';
import { IconPlus, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { sameValue } from '../schema';
import type { WidgetProps } from '../extension';

type Row = [key: string, value: string];

const toRows = (value: unknown): Row[] =>
  value && typeof value === 'object' && !Array.isArray(value) ? Object.entries(value).map(([k, v]) => [k, String(v ?? '')]) : [];
const toObject = (rows: Row[]) => Object.fromEntries(rows.filter(([key]) => key.trim() !== ''));

/**
 * `x-widget: key-value` (also implied for `additionalProperties` objects): rows of key + value.
 * Rows live in local state so a half-typed or empty key does not lose its row.
 */
export default function KeyValueWidget({ id, labelId, value, onChange, error, disabled }: WidgetProps) {
  const { t } = useTranslation();
  const [rows, setRows] = useState<Row[]>(() => toRows(value));
  const [seen, setSeen] = useState(value);
  if (seen !== value) {
    // Reset, discard or a reload from the server replaces the rows (state adjusted while rendering).
    setSeen(value);
    if (!sameValue(toObject(rows), toObject(toRows(value)))) setRows(toRows(value));
  }
  const update = (next: Row[]) => {
    setRows(next);
    onChange(toObject(next));
  };
  return (
    <div role="group" aria-labelledby={labelId}>
      {rows.map(([key, val], i) => (
        <Group key={i} gap={6} wrap="nowrap" mb={6} maw={720}>
          <TextInput
            id={i === 0 ? id : undefined}
            flex={1}
            miw={0}
            value={key}
            placeholder={t('settings:widgets.keyValue.key')}
            aria-label={t('settings:widgets.keyValue.keyRow', { number: i + 1 })}
            onChange={(event) => update(rows.map((row, j) => (j === i ? [event.currentTarget.value, row[1]] : row)))}
            disabled={disabled}
          />
          <TextInput
            flex={1}
            miw={0}
            value={val}
            placeholder={t('settings:widgets.keyValue.value')}
            aria-label={t('settings:widgets.keyValue.valueRow', { number: i + 1 })}
            onChange={(event) => update(rows.map((row, j) => (j === i ? [row[0], event.currentTarget.value] : row)))}
            disabled={disabled}
          />
          <ActionIcon
            variant="subtle"
            color="gray"
            size={36}
            aria-label={t('settings:form.remove', { number: i + 1 })}
            onClick={() => update(rows.filter((_, j) => j !== i))}
            disabled={disabled}
          >
            <IconTrash size={16} />
          </ActionIcon>
        </Group>
      ))}
      {error && <Input.Error mb={6}>{error}</Input.Error>}
      <Button
        variant="default"
        size="xs"
        leftSection={<IconPlus size={14} />}
        onClick={() => setRows([...rows, ['', '']])}
        disabled={disabled}
      >
        {t('settings:form.add')}
      </Button>
    </div>
  );
}
