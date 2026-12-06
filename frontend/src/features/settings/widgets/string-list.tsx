import { TagsInput } from '@mantine/core';
import { useTranslation } from 'react-i18next';
import { resolve } from '../schema';
import type { WidgetProps } from '../extension';

/**
 * `x-widget: string-list`, also implied for arrays of strings or numbers: `TagsInput`, Enter adds
 * an item (commas are allowed inside items, e.g. regular expressions); number items are parsed.
 */
export default function StringListWidget({ id, value, onChange, error, disabled, schema, rootSchema }: WidgetProps) {
  const { t } = useTranslation();
  const itemType = schema.items ? resolve(schema.items, rootSchema).schema.type : 'string';
  const numeric = itemType === 'integer' || itemType === 'number';
  const items = Array.isArray(value) ? value.map(String) : [];
  return (
    <TagsInput
      id={id}
      maw={720}
      value={items}
      onChange={(next) => {
        if (!numeric) return onChange(next);
        const parsed = next.map(Number).filter((n) => Number.isFinite(n) && (itemType === 'number' || Number.isInteger(n)));
        onChange(parsed);
      }}
      splitChars={['\n']}
      placeholder={t('settings:widgets.stringList.placeholder')}
      clearable
      error={error}
      disabled={disabled}
      maxTags={schema.maxItems}
    />
  );
}
