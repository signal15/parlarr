import { ActionIcon, Button, Group, Input, TextInput } from '@mantine/core';
import { IconFolderOpen, IconPlus, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FileBrowser } from '../FileBrowser';
import type { WidgetProps } from '../extension';

/** `x-widget: path-list`: one path per row with Browse (folder picker) and remove. */
export default function PathListWidget({ id, labelId, value, onChange, error, disabled }: WidgetProps) {
  const { t } = useTranslation();
  const [browsing, setBrowsing] = useState<number | null>(null);
  const paths = Array.isArray(value) ? value.map(String) : [];
  const setRow = (i: number, path: string) => onChange(i === paths.length ? [...paths, path] : paths.map((p, j) => (j === i ? path : p)));
  return (
    <div role="group" aria-labelledby={labelId}>
      {paths.map((path, i) => (
        <Group key={i} gap={6} wrap="nowrap" mb={6} maw={720}>
          <TextInput
            id={i === 0 ? id : undefined}
            flex={1}
            miw={0}
            ff="monospace"
            value={path}
            aria-label={t('settings:widgets.pathList.row', { number: i + 1 })}
            onChange={(event) => setRow(i, event.currentTarget.value)}
            disabled={disabled}
          />
          <Button variant="default" leftSection={<IconFolderOpen size={16} />} onClick={() => setBrowsing(i)} disabled={disabled} visibleFrom="xs">
            {t('settings:widgets.pathList.browse')}
          </Button>
          <ActionIcon
            variant="default"
            size={36}
            aria-label={t('settings:widgets.pathList.browseRow', { number: i + 1 })}
            onClick={() => setBrowsing(i)}
            disabled={disabled}
            hiddenFrom="xs"
          >
            <IconFolderOpen size={16} />
          </ActionIcon>
          <ActionIcon
            variant="subtle"
            color="gray"
            size={36}
            aria-label={t('settings:form.remove', { number: i + 1 })}
            onClick={() => onChange(paths.filter((_, j) => j !== i))}
            disabled={disabled}
          >
            <IconTrash size={16} />
          </ActionIcon>
        </Group>
      ))}
      {error && <Input.Error mb={6}>{error}</Input.Error>}
      <Group gap="xs">
        <Button variant="default" size="xs" leftSection={<IconPlus size={14} />} onClick={() => onChange([...paths, ''])} disabled={disabled}>
          {t('settings:form.add')}
        </Button>
        <Button variant="subtle" size="xs" leftSection={<IconFolderOpen size={14} />} onClick={() => setBrowsing(paths.length)} disabled={disabled}>
          {t('settings:widgets.pathList.addBrowse')}
        </Button>
      </Group>
      <FileBrowser
        opened={browsing !== null}
        onClose={() => setBrowsing(null)}
        initialPath={browsing !== null ? paths[browsing] : undefined}
        onSelect={(path) => browsing !== null && setRow(browsing, path)}
      />
    </div>
  );
}
