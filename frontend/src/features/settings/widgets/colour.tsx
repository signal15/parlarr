import { ColorInput } from '@mantine/core';
import type { WidgetProps } from '../extension';
import { normalHex } from './palette';

/** `x-widget: colour`: one `#RRGGBB` colour with a swatch and picker, like a palette row. */
export default function ColourWidget({ id, value, onChange, error, disabled }: WidgetProps) {
  return (
    <ColorInput
      id={id}
      w={150}
      size="sm"
      ff="monospace"
      format="hex"
      value={typeof value === 'string' ? value : ''}
      onChange={(next) => onChange(normalHex(next))}
      error={error}
      disabled={disabled}
      withEyeDropper={false}
      popoverProps={{ withinPortal: true }}
    />
  );
}
