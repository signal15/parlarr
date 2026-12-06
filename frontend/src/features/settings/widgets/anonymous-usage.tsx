import { Anchor, Collapse, List, Switch, Text } from '@mantine/core';
import { IconChevronDown, IconChevronRight } from '@tabler/icons-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { WidgetProps } from '../extension';
import classes from '../settings.module.css';

/** Every field of the ping body besides `schema` (brief D22), in the order the contract lists them. */
const FIELDS = ['installId', 'version', 'os', 'arch', 'docker'] as const;

/**
 * `x-widget: anonymous-usage` (`general.anonymousUsage`, brief D22), in Settings → General and the
 * setup wizard's finish step: the switch and a "What is sent" disclosure listing every field of the
 * daily ping. The help is the switch's description. When PARLARR_ANONYMOUS_USAGE=false turns the ping off, the schema is `readOnly`: the
 * switch shows off, cannot be changed, and a note names the variable.
 */
export default function AnonymousUsageWidget({ id, value, onChange, disabled, schema, help }: WidgetProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const locked = schema.readOnly === true;
  const listId = `${id}-sent`;
  return (
    <>
      {/* The reason sits beside the switch, as on every other switch row; the details follow. */}
      <Switch
        id={id}
        checked={!locked && value === true}
        onChange={(event) => onChange(event.currentTarget.checked)}
        disabled={disabled || locked}
        description={help}
        mt={6}
      />
      {locked && (
        <Text size="sm" mt={6} c="var(--parlarr-warning)" data-testid="usage-locked">
          {t('settings:general.anonymousUsage.locked')}
        </Text>
      )}
      <Anchor
        component="button"
        type="button"
        size="sm"
        mt="xs"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={listId}
        className={classes.disclosure}
      >
        {open ? <IconChevronDown size={14} aria-hidden /> : <IconChevronRight size={14} aria-hidden />}
        {t('settings:general.anonymousUsage.whatIsSent')}
      </Anchor>
      <Collapse expanded={open} id={listId}>
        <List size="xs" spacing={2} mt="xs" maw={640} c="var(--parlarr-text-secondary)">
          {FIELDS.map((field) => (
            <List.Item key={field}>{t(`settings:general.anonymousUsage.fields.${field}`)}</List.Item>
          ))}
        </List>
        <Text size="xs" mt="xs" maw={640} c="var(--parlarr-text-secondary)">
          {t('settings:general.anonymousUsage.where')}
        </Text>
      </Collapse>
    </>
  );
}

/** The help is the switch's description, next to it, rather than a line under the whole row. */
AnonymousUsageWidget.ownsHelp = true;
