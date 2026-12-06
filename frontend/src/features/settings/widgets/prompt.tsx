import { Alert, Button, Group, Text, Textarea } from '@mantine/core';
import { IconAlertTriangle, IconRestore } from '@tabler/icons-react';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { alertStyles } from '../../../theme/tone';
import classes from '../settings.module.css';
import type { WidgetProps } from '../extension';

/** `$name` and `${name}` placeholders of a `string.Template` (`$$` is a literal dollar). */
export function templateVariables(text: string): string[] {
  const names = new Set<string>();
  for (const match of text.replace(/\$\$/g, '').matchAll(/\$(?:\{([_a-z][_a-z0-9]*)\}|([_a-z][_a-z0-9]*))/gi)) {
    names.add(match[1] ?? match[2]);
  }
  return [...names];
}

/**
 * `x-widget: prompt` (03-ui.md §7.3): monospace template editor, chips of the variables the default
 * template uses (click inserts at the cursor), a warning for unknown variables, reset to default.
 */
export default function PromptWidget({ id, value, onChange, error, disabled, schema }: WidgetProps) {
  const { t } = useTranslation();
  const ref = useRef<HTMLTextAreaElement>(null);
  const text = typeof value === 'string' ? value : '';
  const fallback = typeof schema.default === 'string' ? schema.default : '';
  const known = templateVariables(fallback);
  const unknown = templateVariables(text).filter((name) => !known.includes(name));

  const insert = (name: string) => {
    const area = ref.current;
    const start = area?.selectionStart ?? text.length;
    const end = area?.selectionEnd ?? text.length;
    const token = `$${name}`;
    onChange(text.slice(0, start) + token + text.slice(end));
    requestAnimationFrame(() => {
      area?.focus();
      area?.setSelectionRange(start + token.length, start + token.length);
    });
  };

  return (
    <div>
      <Textarea
        ref={ref}
        id={id}
        className={classes.mono}
        autosize
        minRows={8}
        maxRows={24}
        value={text}
        onChange={(event) => onChange(event.currentTarget.value)}
        error={error}
        disabled={disabled}
        spellCheck={false}
      />
      {known.length > 0 && (
        <Group gap={6} mt={6} wrap="wrap" aria-label={t('settings:widgets.prompt.variables')} role="group">
          <Text size="xs" c="var(--parlarr-text-secondary)">
            {t('settings:widgets.prompt.variables')}
          </Text>
          {known.map((name) => (
            <Button
              key={name}
              size="compact-xs"
              variant="default"
              ff="monospace"
              disabled={disabled}
              onClick={() => insert(name)}
              aria-label={t('settings:widgets.prompt.insert', { name: `$${name}` })}
            >
              ${name}
            </Button>
          ))}
          <Button
            size="compact-xs"
            variant="subtle"
            leftSection={<IconRestore size={12} />}
            disabled={disabled || text === fallback}
            onClick={() => onChange(fallback)}
            ml="auto"
          >
            {t('settings:form.resetToDefault')}
          </Button>
        </Group>
      )}
      {unknown.length > 0 && (
        <Alert mt="xs" variant="light" icon={<IconAlertTriangle size={16} />} styles={alertStyles('warning')} p="xs">
          <Text size="xs">{t('settings:widgets.prompt.unknown', { names: unknown.map((name) => `$${name}`).join(', ') })}</Text>
        </Alert>
      )}
    </div>
  );
}
