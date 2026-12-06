import { ActionIcon, Box, Button, Group, Input, Stack, Text, TextInput } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconArrowRight, IconFolderOpen, IconPlus, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FileBrowser } from '../FileBrowser';
import classes from '../settings.module.css';
import type { WidgetProps } from '../extension';

/** Monospace input text; the label keeps the UI font. */
const MONO = { input: { fontFamily: 'var(--mantine-font-family-monospace)' } };

interface PathMapping {
  remote: string;
  local: string;
}

/**
 * `x-widget: path-mappings`: Remote path → Local path rows, Browse on the local side (the folder
 * picker sees Parlarr's own filesystem). Below `sm` each mapping is a card with labelled inputs.
 */
export default function PathMappingsWidget({ id, labelId, value, onChange, error, disabled }: WidgetProps) {
  const { t } = useTranslation();
  const [browsing, setBrowsing] = useState<number | null>(null);
  const rows: PathMapping[] = Array.isArray(value)
    ? value.map((row: Partial<PathMapping>) => ({ remote: String(row?.remote ?? ''), local: String(row?.local ?? '') }))
    : [];
  const patch = (i: number, change: Partial<PathMapping>) => onChange(rows.map((row, j) => (j === i ? { ...row, ...change } : row)));
  const mobile = useMediaQuery('(max-width: 48em)');
  const remoteInput = (row: PathMapping, i: number, label?: string) => (
    <TextInput
      id={i === 0 ? id : undefined}
      styles={MONO}
      label={label}
      value={row.remote}
      placeholder={t('settings:widgets.pathMappings.remotePlaceholder')}
      aria-label={t('settings:widgets.pathMappings.remoteRow', { number: i + 1 })}
      onChange={(event) => patch(i, { remote: event.currentTarget.value })}
      disabled={disabled}
    />
  );
  const localInput = (row: PathMapping, i: number, label?: string) => (
    <TextInput
      styles={MONO}
      label={label}
      value={row.local}
      placeholder={t('settings:widgets.pathMappings.localPlaceholder')}
      aria-label={t('settings:widgets.pathMappings.localRow', { number: i + 1 })}
      onChange={(event) => patch(i, { local: event.currentTarget.value })}
      disabled={disabled}
      rightSectionWidth={36}
      rightSection={
        <ActionIcon
          variant="subtle"
          color="gray"
          aria-label={t('settings:widgets.pathList.browseRow', { number: i + 1 })}
          onClick={() => setBrowsing(i)}
          disabled={disabled}
        >
          <IconFolderOpen size={16} />
        </ActionIcon>
      }
    />
  );
  const removeButton = (i: number) => (
    <ActionIcon
      variant="subtle"
      color="gray"
      size={36}
      aria-label={t('settings:form.remove', { number: i + 1 })}
      onClick={() => onChange(rows.filter((_, j) => j !== i))}
      disabled={disabled}
    >
      <IconTrash size={16} />
    </ActionIcon>
  );
  return (
    <div role="group" aria-labelledby={labelId}>
      {mobile
        ? rows.map((row, i) => (
            <div key={i} className={classes.itemCard} data-testid="mapping-card">
              <Group justify="space-between" wrap="nowrap" gap="xs">
                <Text size="sm" fw={600}>
                  {t('settings:widgets.pathMappings.card', { number: i + 1 })}
                </Text>
                {removeButton(i)}
              </Group>
              <Stack gap={6} pb={4}>
                {remoteInput(row, i, t('settings:widgets.pathMappings.remote'))}
                {localInput(row, i, t('settings:widgets.pathMappings.local'))}
              </Stack>
            </div>
          ))
        : rows.length > 0 && (
            <>
              <Box className={classes.mapping} mb={4} maw={820} aria-hidden>
                <Text size="xs" fw={600} c="var(--parlarr-text-secondary)">
                  {t('settings:widgets.pathMappings.remote')}
                </Text>
                <span />
                <Text size="xs" fw={600} c="var(--parlarr-text-secondary)">
                  {t('settings:widgets.pathMappings.local')}
                </Text>
                <span />
              </Box>
              {rows.map((row, i) => (
                <Box key={i} className={classes.mapping} mb={6} maw={820}>
                  {remoteInput(row, i)}
                  <IconArrowRight size={16} color="var(--parlarr-text-dimmed)" aria-hidden />
                  {localInput(row, i)}
                  {removeButton(i)}
                </Box>
              ))}
            </>
          )}
      {error && <Input.Error mb={6}>{error}</Input.Error>}
      <Button
        variant="default"
        size="xs"
        leftSection={<IconPlus size={14} />}
        onClick={() => onChange([...rows, { remote: '', local: '' }])}
        disabled={disabled}
      >
        {t('settings:widgets.pathMappings.add')}
      </Button>
      <FileBrowser
        opened={browsing !== null}
        onClose={() => setBrowsing(null)}
        initialPath={browsing !== null ? rows[browsing]?.local : undefined}
        onSelect={(local) => browsing !== null && patch(browsing, { local })}
      />
    </div>
  );
}
