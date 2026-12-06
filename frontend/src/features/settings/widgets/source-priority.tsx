import { ActionIcon, Badge, Box, Button, Group, Input, Modal, Stack, Switch, Text, ThemeIcon, VisuallyHidden } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import {
  IconAlertTriangle,
  IconArrowDown,
  IconArrowUp,
  IconArrowsJoin,
  IconCloudDownload,
  IconFileText,
  IconGripVertical,
  IconMicrophone,
  IconMovie,
  IconTextScan2,
  type Icon,
} from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../../../api/client';
import { keys } from '../../../api/keys';
import type { components } from '../../../api/schema';
import type { WidgetProps } from '../extension';
import classes from '../settings.module.css';

export type SourceKind = components['schemas']['SourceKind'];
export type SourcePriorityItem = components['schemas']['SourcePriorityItem'];

/** The default order of spec §4 (OCR off by default). */
export const SOURCE_KINDS: SourceKind[] = ['hybrid', 'embedded', 'sidecar', 'bazarr', 'whisper', 'ocr'];
export const DEFAULT_PRIORITY: SourcePriorityItem[] = SOURCE_KINDS.map((kind) => ({ kind, enabled: kind !== 'ocr' }));
const TEXT_KINDS = new Set<SourceKind>(['embedded', 'sidecar', 'bazarr']);
type Control = 'handle' | 'up' | 'down';
const ICONS: Record<SourceKind, Icon> = {
  hybrid: IconArrowsJoin,
  embedded: IconMovie,
  sidecar: IconFileText,
  bazarr: IconCloudDownload,
  whisper: IconMicrophone,
  ocr: IconTextScan2,
};

/**
 * Every kind exactly once: the listed kinds in their order, then the missing ones switched off
 * (a title override may list a subset; an unlisted kind is never used, which "off" keeps).
 */
export function normalise(value: unknown): SourcePriorityItem[] {
  const rows: SourcePriorityItem[] = [];
  for (const item of Array.isArray(value) ? (value as Partial<SourcePriorityItem>[]) : []) {
    const kind = item?.kind;
    if (kind && SOURCE_KINDS.includes(kind) && !rows.some((row) => row.kind === kind)) rows.push({ kind, enabled: item.enabled !== false });
  }
  return [...rows, ...SOURCE_KINDS.filter((kind) => !rows.some((row) => row.kind === kind)).map((kind) => ({ kind, enabled: false }))];
}

/** `GET /settings/sources`: the global order an override replaces. */
export function useGlobalPriority(enabled = true) {
  return useQuery({
    queryKey: keys.settings('sources'),
    queryFn: ({ signal }) => api.get<{ priority?: SourcePriorityItem[] }>('/settings/sources', undefined, signal),
    enabled,
    select: (data) => normalise(data.priority ?? DEFAULT_PRIORITY),
  });
}

interface ListProps {
  value: unknown;
  onChange: (value: SourcePriorityItem[]) => void;
  disabled?: boolean;
  /** id of the element that labels the list. */
  labelId?: string;
  /** id for the first focusable control (the field label points at it). */
  id?: string;
}

/**
 * The ordered list of the six source kinds (03-ui.md §7.3): drag handle, up/down buttons and an
 * enable switch per kind, with a one-line description. The handle also reorders from the keyboard
 * (arrow up/down while it has focus); every move is announced to screen readers.
 */
export function SourcePriorityList({ value, onChange, disabled, labelId, id }: ListProps) {
  const { t } = useTranslation();
  const rows = normalise(value);
  // Touch targets of at least 40 px on phones (05-review-checklists UX-35).
  const target = useMediaQuery('(max-width: 48em)') ? 40 : 32;
  const [dragging, setDragging] = useState<number | null>(null);
  const [announcement, setAnnouncement] = useState('');
  // The control that moved a row keeps focus after the re-render (the handle when that control
  // is now disabled, e.g. "move up" on the first row).
  const controls = useRef(new Map<string, HTMLButtonElement>());
  const [focusTarget, setFocusTarget] = useState<{ kind: SourceKind; control: Control } | null>(null);
  const name = (kind: SourceKind) => t(`sources:kinds.${kind}.name`);
  const order = rows.map((row) => row.kind).join();

  useEffect(() => {
    if (!focusTarget) return;
    const control = controls.current.get(`${focusTarget.kind}:${focusTarget.control}`);
    (control && !control.disabled ? control : controls.current.get(`${focusTarget.kind}:handle`))?.focus();
  }, [focusTarget, order]);

  const ref = (kind: SourceKind, control: Control) => (node: HTMLButtonElement | null) => {
    if (node) controls.current.set(`${kind}:${control}`, node);
    else controls.current.delete(`${kind}:${control}`);
  };
  const move = (from: number, to: number, control?: Control) => {
    if (disabled || to < 0 || to >= rows.length || from === to) return;
    const next = [...rows];
    next.splice(to, 0, ...next.splice(from, 1));
    onChange(next);
    setAnnouncement(t('sources:priority.moved', { name: name(rows[from].kind), position: to + 1, count: rows.length }));
    setFocusTarget(control ? { kind: rows[from].kind, control } : null);
  };
  const toggle = (i: number, enabled: boolean) => onChange(rows.map((row, j) => (j === i ? { ...row, enabled } : row)));
  const onHandleKey = (i: number) => (event: KeyboardEvent<HTMLButtonElement>) => {
    const step = event.key === 'ArrowUp' ? -1 : event.key === 'ArrowDown' ? 1 : 0;
    if (!step) return;
    event.preventDefault();
    move(i, i + step, 'handle');
  };

  const enabled = rows.filter((row) => row.enabled);
  const hybridOrphan = rows.some((row) => row.kind === 'hybrid' && row.enabled) && !rows.some((row) => row.enabled && TEXT_KINDS.has(row.kind));

  return (
    <div>
      {/* Above the rows, so a phone user toggling the top rows sees it. */}
      {(enabled.length === 0 || hybridOrphan) && (
        <Group gap={6} mb={8} wrap="nowrap" align="flex-start" data-testid="source-priority-warning">
          <IconAlertTriangle size={16} color="var(--parlarr-warning)" aria-hidden style={{ flex: 'none', marginTop: 2 }} />
          <Text size="sm" c="var(--parlarr-warning)">
            {enabled.length === 0 ? t('sources:priority.noneEnabled') : t('sources:priority.hybridNeedsText')}
          </Text>
        </Group>
      )}
      <div role="list" aria-labelledby={labelId} data-testid="source-priority">
        {rows.map((row, i) => {
          const KindIcon = ICONS[row.kind];
          return (
            <div
              key={row.kind}
              role="listitem"
              className={classes.listRow}
              data-testid="source-priority-row"
              data-kind={row.kind}
              data-dragging={dragging === i || undefined}
              onDragOver={(event) => dragging !== null && event.preventDefault()}
              onDrop={(event) => {
                event.preventDefault();
                if (dragging !== null) move(dragging, i);
                setDragging(null);
              }}
            >
              <ActionIcon
                ref={ref(row.kind, 'handle')}
                id={i === 0 ? id : undefined}
                variant="subtle"
                color="gray"
                size={target}
                className={classes.dragHandle}
                draggable={!disabled}
                disabled={disabled}
                aria-label={t('sources:priority.handle', { name: name(row.kind), position: i + 1, count: rows.length })}
                onKeyDown={onHandleKey(i)}
                onDragStart={(event) => {
                  event.dataTransfer.effectAllowed = 'move';
                  event.dataTransfer.setData('text/plain', row.kind);
                  setDragging(i);
                }}
                onDragEnd={() => setDragging(null)}
              >
                <IconGripVertical size={16} aria-hidden />
              </ActionIcon>
              <Badge variant={row.enabled ? 'light' : 'default'} radius="sm" w={28} px={0} aria-hidden>
                {i + 1}
              </Badge>
              <ThemeIcon variant="light" color={row.enabled ? undefined : 'gray'} size={28} radius="sm" visibleFrom="xs" aria-hidden>
                <KindIcon size={16} />
              </ThemeIcon>
              <Box flex="1 1 180px" miw={0}>
                <Text size="sm" fw={600} lh={1.3} c={row.enabled ? undefined : 'var(--parlarr-text-secondary)'}>
                  {name(row.kind)}
                  {!row.enabled && (
                    <Text span size="xs" fw={500} ml={8} c="var(--parlarr-text-secondary)">
                      {t('sources:priority.off')}
                    </Text>
                  )}
                </Text>
                <Text size="xs" c="var(--parlarr-text-secondary)" lh={1.35}>
                  {t(`sources:kinds.${row.kind}.description`)}
                </Text>
              </Box>
              <Group gap={2} wrap="nowrap" ml="auto">
                <Switch
                  size="sm"
                  mr={6}
                  checked={row.enabled}
                  onChange={(event) => toggle(i, event.currentTarget.checked)}
                  disabled={disabled}
                  aria-label={t('sources:priority.enable', { name: name(row.kind) })}
                />
                <ActionIcon
                  ref={ref(row.kind, 'up')}
                  variant="subtle"
                  color="gray"
                  size={target}
                  aria-label={t('sources:priority.moveUp', { name: name(row.kind) })}
                  disabled={disabled || i === 0}
                  onClick={() => move(i, i - 1, 'up')}
                >
                  <IconArrowUp size={16} />
                </ActionIcon>
                <ActionIcon
                  ref={ref(row.kind, 'down')}
                  variant="subtle"
                  color="gray"
                  size={target}
                  aria-label={t('sources:priority.moveDown', { name: name(row.kind) })}
                  disabled={disabled || i === rows.length - 1}
                  onClick={() => move(i, i + 1, 'down')}
                >
                  <IconArrowDown size={16} />
                </ActionIcon>
              </Group>
            </div>
          );
        })}
      </div>
      <VisuallyHidden aria-live="polite" data-testid="source-priority-status">
        {announcement}
      </VisuallyHidden>
    </div>
  );
}

interface OverrideProps {
  value: SourcePriorityItem[] | null | undefined;
  onChange: (value: SourcePriorityItem[] | null) => void;
  disabled?: boolean;
  /** "title"/"titles" (bulk): the connection's order applies before the global one; "connection": the global. */
  scope: 'title' | 'titles' | 'connection';
  id?: string;
  labelId?: string;
}

/**
 * A per-library or per-title override (01-architecture.md §4.4): off (`null`) inherits; on shows
 * the list, seeded from the global order the first time.
 */
export function SourcePriorityOverride({ value, onChange, disabled, scope, id, labelId }: OverrideProps) {
  const { t } = useTranslation();
  const global = useGlobalPriority();
  const custom = Array.isArray(value) && value.length > 0;
  const order = (global.data ?? DEFAULT_PRIORITY)
    .filter((item) => item.enabled)
    .map((item) => t(`sources:kinds.${item.kind}.name`))
    .join(t('sources:override.separator'));
  return (
    <div role="group" aria-labelledby={labelId}>
      <Switch
        id={id}
        label={t(`sources:override.custom.${scope}`)}
        checked={custom}
        disabled={disabled}
        onChange={(event) => onChange(event.currentTarget.checked ? normalise(global.data ?? DEFAULT_PRIORITY) : null)}
        mb={custom ? 'sm' : 4}
        data-testid="source-priority-custom"
      />
      {custom ? (
        <SourcePriorityList value={value} onChange={onChange} disabled={disabled} labelId={labelId} />
      ) : (
        <Text size="sm" c="var(--parlarr-text-secondary)" data-testid="source-priority-inherited">
          {t(`sources:override.inherits.${scope}`, { order })}
        </Text>
      )}
    </div>
  );
}

interface ModalProps {
  opened: boolean;
  onClose: () => void;
  /** Help line under the title, e.g. how many titles the change applies to. */
  help: string;
  saving: boolean;
  onSave: (value: SourcePriorityItem[] | null) => void;
}

/** Library bulk action "Set source priority" (03-ui.md §5.3): `null` removes the override. */
export function SourcePriorityModal({ opened, onClose, help, saving, onSave }: ModalProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  return (
    <Modal opened={opened} onClose={onClose} title={t('sources:bulk.setPriority')} centered fullScreen={mobile} size="lg" radius="lg" closeButtonProps={{ 'aria-label': t('common:actions.close') }}>
      {/* Mounted only while open, so every opening starts from "no override". */}
      <BulkPriorityForm help={help} saving={saving} onSave={onSave} onCancel={onClose} />
    </Modal>
  );
}

function BulkPriorityForm({ help, saving, onSave, onCancel }: Omit<ModalProps, 'opened' | 'onClose'> & { onCancel: () => void }) {
  const { t } = useTranslation();
  const [value, setValue] = useState<SourcePriorityItem[] | null>(null);
  return (
    <Stack gap="md">
      <Text id="bulk-priority-help" size="sm" c="var(--parlarr-text-secondary)">
        {help}
      </Text>
      <SourcePriorityOverride value={value} onChange={setValue} scope="titles" labelId="bulk-priority-help" />
      <Group justify="flex-end" gap="sm">
        <Button variant="default" onClick={onCancel} disabled={saving}>
          {t('common:actions.cancel')}
        </Button>
        <Button loading={saving} onClick={() => onSave(value)}>
          {t('common:actions.save')}
        </Button>
      </Group>
    </Stack>
  );
}

/**
 * `x-widget: source-priority` (03-ui.md §7.3, owner PR-18). `sources.priority` is always a full
 * list; a field whose default is `null` (a connection's `sourcePriorityOverride`) is an override
 * that inherits the global order while it is off.
 */
export default function SourcePriorityWidget({ schema, value, onChange, error, disabled, id, labelId }: WidgetProps) {
  return (
    <div>
      {schema.default === null ? (
        <SourcePriorityOverride value={value as SourcePriorityItem[] | null} onChange={onChange} disabled={disabled} scope="connection" id={id} labelId={labelId} />
      ) : (
        <SourcePriorityList value={value} onChange={onChange} disabled={disabled} labelId={labelId} id={id} />
      )}
      {error && <Input.Error mt={6}>{error}</Input.Error>}
    </div>
  );
}
