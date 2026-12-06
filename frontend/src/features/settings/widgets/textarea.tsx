import { Textarea } from '@mantine/core';
import type { WidgetProps } from '../extension';

/** `x-widget: textarea`: autosizing, 3–12 rows. */
export default function TextareaWidget({ id, value, onChange, error, disabled, schema }: WidgetProps) {
  return (
    <Textarea
      id={id}
      autosize
      minRows={3}
      maxRows={12}
      maw={720}
      value={typeof value === 'string' ? value : ''}
      onChange={(event) => onChange(event.currentTarget.value)}
      maxLength={schema.maxLength}
      error={error}
      disabled={disabled}
    />
  );
}
