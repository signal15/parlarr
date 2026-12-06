import { ActionIcon, Button, Group, Input, NumberInput, Select, SimpleGrid, Stack, Table, Text, TextInput, VisuallyHidden } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconPlus, IconTrash } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { resolve, type JsonSchema } from '../schema';
import classes from '../settings.module.css';
import type { WidgetProps } from '../extension';

interface ModelPrice {
  provider: string;
  model: string;
  inputPerMtokUsd: number | null;
  outputPerMtokUsd: number | null;
  cachedInputPerMtokUsd: number | null;
  cacheWritePerMtokUsd: number | null;
}

/** Monospace input text; the label keeps the UI font. */
const MONO = { input: { fontFamily: 'var(--mantine-font-family-monospace)' } };

const PRICES = ['inputPerMtokUsd', 'outputPerMtokUsd', 'cachedInputPerMtokUsd', 'cacheWritePerMtokUsd'] as const;
/** Input and output prices are required; the cache prices may stay empty (unknown). */
const OPTIONAL = new Set<string>(['cachedInputPerMtokUsd', 'cacheWritePerMtokUsd']);

/**
 * `x-widget: price-table` (03-ui.md §7.3): provider, model id or pattern, and USD per million
 * tokens for input, output, cached input and cache writes. Anchor `#price-table`. Below `sm` each
 * price is a card (03-ui.md §12).
 */
export default function PriceTableWidget({ id, labelId, value, onChange, error, disabled, schema, rootSchema }: WidgetProps) {
  const { t } = useTranslation();
  const rows: ModelPrice[] = Array.isArray(value) ? (value as ModelPrice[]) : [];
  const item = schema.items ? resolve(schema.items, rootSchema).schema : {};
  const providerSchema: JsonSchema = item.properties?.provider ? resolve(item.properties.provider, rootSchema).schema : {};
  const providers = (providerSchema.enum ?? ['anthropic', 'openai_compatible']).map(String);
  const patch = (i: number, change: Partial<ModelPrice>) => onChange(rows.map((row, j) => (j === i ? { ...row, ...change } : row)));
  const add = () =>
    onChange([
      ...rows,
      { provider: providers[0], model: '', inputPerMtokUsd: 0, outputPerMtokUsd: 0, cachedInputPerMtokUsd: null, cacheWritePerMtokUsd: null },
    ]);

  const mobile = useMediaQuery('(max-width: 48em)');
  const column = (key: string) => t(`settings:widgets.priceTable.${key}`);
  const cell = (key: string, i: number) => t('settings:widgets.priceTable.cell', { column: column(key), number: i + 1 });
  // `label` is set on the cards only; the table has column headers.
  const provider = (row: ModelPrice, i: number, label?: string) => (
    <Select
      id={i === 0 ? id : undefined}
      size="xs"
      label={label}
      data={providers.map((p) => ({ value: p, label: t(`settings:widgets.priceTable.providers.${p}`, { defaultValue: p }) }))}
      value={row.provider}
      onChange={(next) => next && patch(i, { provider: next })}
      allowDeselect={false}
      aria-label={cell('provider', i)}
      disabled={disabled}
    />
  );
  const model = (row: ModelPrice, i: number, label?: string) => (
    <TextInput
      size="xs"
      styles={MONO}
      label={label}
      value={row.model}
      onChange={(event) => patch(i, { model: event.currentTarget.value })}
      aria-label={cell('model', i)}
      disabled={disabled}
    />
  );
  const price = (row: ModelPrice, i: number, key: (typeof PRICES)[number], label?: string) => (
    <NumberInput
      size="xs"
      hideControls
      min={0}
      decimalScale={4}
      prefix="$"
      label={label}
      value={row[key] ?? ''}
      placeholder={OPTIONAL.has(key) ? t('settings:widgets.priceTable.unknown') : undefined}
      onChange={(next) => patch(i, { [key]: next === '' ? (OPTIONAL.has(key) ? null : 0) : Number(next) })}
      aria-label={cell(key, i)}
      disabled={disabled}
    />
  );
  const remove = (i: number) => (
    <ActionIcon
      variant="subtle"
      color="gray"
      size={30}
      aria-label={t('settings:form.remove', { number: i + 1 })}
      onClick={() => onChange(rows.filter((_, j) => j !== i))}
      disabled={disabled}
    >
      <IconTrash size={16} />
    </ActionIcon>
  );

  return (
    <div id="price-table" role="group" aria-labelledby={labelId}>
      {mobile
        ? rows.map((row, i) => (
            <div key={i} className={classes.itemCard} data-testid="price-row">
              <Group justify="space-between" wrap="nowrap" gap="xs">
                <Text size="sm" fw={600}>
                  {t('settings:widgets.priceTable.card', { number: i + 1 })}
                </Text>
                {remove(i)}
              </Group>
              <Stack gap={6} pb={4}>
                {provider(row, i, column('provider'))}
                {model(row, i, column('model'))}
                <SimpleGrid cols={2} spacing="xs" verticalSpacing={6}>
                  {PRICES.map((key) => (
                    <div key={key}>{price(row, i, key, column(key))}</div>
                  ))}
                </SimpleGrid>
              </Stack>
            </div>
          ))
        : rows.length > 0 && (
            <Table.ScrollContainer minWidth={820} type="native">
              <Table verticalSpacing={4} horizontalSpacing={6} withRowBorders={false}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th scope="col">{column('provider')}</Table.Th>
                    <Table.Th scope="col">{column('model')}</Table.Th>
                    {PRICES.map((key) => (
                      <Table.Th key={key} scope="col">
                        {column(key)}
                      </Table.Th>
                    ))}
                    {/* relative: the visually hidden label must stay inside the scroll container */}
                    <Table.Th scope="col" pos="relative">
                      <VisuallyHidden>{column('actions')}</VisuallyHidden>
                    </Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.map((row, i) => (
                    <Table.Tr key={i} data-testid="price-row">
                      <Table.Td w={170}>{provider(row, i)}</Table.Td>
                      <Table.Td miw={180}>{model(row, i)}</Table.Td>
                      {PRICES.map((key) => (
                        <Table.Td key={key} w={104}>
                          {price(row, i, key)}
                        </Table.Td>
                      ))}
                      <Table.Td w={40}>{remove(i)}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )}
      {error && <Input.Error my={6}>{error}</Input.Error>}
      <Button variant="default" size="xs" mt={6} leftSection={<IconPlus size={14} />} onClick={add} disabled={disabled}>
        {t('settings:widgets.priceTable.add')}
      </Button>
    </div>
  );
}
