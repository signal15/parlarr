import { Button, Group, Modal, Radio, Select, Stack, Text } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconAdjustments, IconLayoutColumns, IconPlayerPlay, IconRefresh, IconRepeat, IconSwitchHorizontal } from '@tabler/icons-react';
import { useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { GenerateDialog, type GenerateMode, type GenerateTargets } from '../../components/GenerateDialog';
import type { ToolbarAction } from '../../components/PageToolbar';
import { LAYOUTS, type Kind, type LayoutMode, type TitleResource } from '../library/data';
import { useLanguages } from '../settings/queries';
import { SourcePriorityOverride, type SourcePriorityItem } from '../settings/widgets/source-priority';
import { useRerender, useReprobe, useUpdateOverrides, type MediaFileDetail } from './data';

const NONE = 'none';

interface ModalProps {
  opened: boolean;
  onClose: () => void;
  kind: Kind;
  title: TitleResource;
}

/** Language, layout and source priority overrides of a title. */
export function OverridesModal({ opened, onClose, kind, title }: ModalProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const languages = useLanguages();
  const update = useUpdateOverrides(kind, title.id);
  const [language, setLanguage] = useState<string | null>(title.languageOverride);
  const [layout, setLayout] = useState<string | null>(title.layoutOverride);
  const [priority, setPriority] = useState<SourcePriorityItem[] | null>(title.sourcePriorityOverride);
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={t('title:overrides.title', { title: title.title })}
      centered
      fullScreen={mobile}
      size="lg"
      radius="lg"
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
    >
      <Stack gap="md">
        <Select
          label={t('title:overrides.language')}
          description={t('title:overrides.languageHelp')}
          placeholder={t('title:overrides.languageNone')}
          data={(languages.data ?? []).map((l) => ({ value: l.code, label: `${l.name} (${l.code})` }))}
          value={language}
          onChange={setLanguage}
          searchable
          clearable
        />
        <Select
          label={t('title:overrides.layout')}
          description={t('title:overrides.layoutHelp')}
          placeholder={t('title:overrides.layoutNone')}
          data={LAYOUTS.map((v) => ({ value: v, label: t(`enums:layout.${v}`) }))}
          value={layout}
          onChange={setLayout}
          clearable
        />
        <div>
          <Text id="overrides-priority-label" size="sm" fw={500} mb={6}>
            {t('sources:override.label')}
          </Text>
          <SourcePriorityOverride value={priority} onChange={setPriority} scope="title" labelId="overrides-priority-label" />
        </div>
        <Group justify="flex-end" gap="sm">
          <Button variant="default" onClick={onClose} disabled={update.isPending}>
            {t('common:actions.cancel')}
          </Button>
          <Button
            loading={update.isPending}
            onClick={() =>
              update.mutate(
                { languageOverride: language, layoutOverride: layout as LayoutMode | null, sourcePriorityOverride: priority },
                { onSuccess: onClose },
              )
            }
          >
            {t('common:actions.save')}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/**
 * Change layout (D-U9): stores `layoutOverride` and, when current cue sets exist, re-renders them
 * with `POST /cuesets/{id}/render` (no new translation cost).
 */
export function ChangeLayoutModal({ opened, onClose, kind, title, cueSetIds }: ModalProps & { cueSetIds: number[] }) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const update = useUpdateOverrides(kind, title.id);
  const rerender = useRerender();
  const [layout, setLayout] = useState(title.layoutOverride ?? NONE);
  const value = layout === NONE ? null : (layout as LayoutMode);
  const save = (render: boolean) =>
    update.mutate(
      { layoutOverride: value },
      {
        onSuccess: () => {
          if (render) rerender.mutate({ cueSetIds, layout: value }, { onSuccess: onClose });
          else onClose();
        },
      },
    );
  const busy = update.isPending || rerender.isPending;
  return (
    <Modal opened={opened} onClose={onClose} title={t('title:layout.title')} centered fullScreen={mobile} radius="lg" closeButtonProps={{ 'aria-label': t('common:actions.close') }}>
      <Stack gap="md">
        <Radio.Group value={layout} onChange={setLayout} label={t('title:layout.label')}>
          <Stack gap="xs" mt="xs">
            {[...LAYOUTS, NONE].map((v) => (
              <Radio key={v} value={v} label={v === NONE ? t('title:layout.fromSettings') : t(`enums:layout.${v}`)} description={t(`title:layout.help.${v}`)} />
            ))}
          </Stack>
        </Radio.Group>
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {cueSetIds.length ? t('title:layout.rerenderHelp', { count: cueSetIds.length }) : t('title:layout.nextGeneration')}
        </Text>
        <Group justify="flex-end" gap="sm">
          <Button variant="default" onClick={onClose} disabled={busy}>
            {t('common:actions.cancel')}
          </Button>
          {cueSetIds.length > 0 && (
            <Button variant="default" onClick={() => save(false)} loading={update.isPending && !rerender.isPending}>
              {t('title:layout.saveOnly')}
            </Button>
          )}
          <Button onClick={() => save(cueSetIds.length > 0)} loading={busy}>
            {cueSetIds.length ? t('title:layout.saveAndRender') : t('common:actions.save')}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

interface FileActionsInput {
  /** Owner of the overrides: the movie, or the series of an episode file. */
  kind: Kind;
  title: TitleResource | undefined;
  detail: MediaFileDetail | undefined;
  /** Dialog title subject ("Invented Film (2021)"). */
  subject: string;
  targets: GenerateTargets;
}

type Dialog = GenerateMode | 'layout' | 'overrides';
const GENERATE_MODES: GenerateMode[] = ['generate', 'regenerate', 'source'];

/** Toolbar actions and dialogs shared by movie detail and the episode file page (03-ui.md §5.4). */
export function useFileActions({ kind, title, detail, subject, targets }: FileActionsInput): { actions: ToolbarAction[]; modals: ReactNode; editOverrides: () => void; reprobe: () => void; reprobing: boolean } {
  const { t } = useTranslation();
  // The dialogs stay mounted (closed), so Mantine returns focus to the opener when one closes.
  const [open, setOpen] = useState<Dialog | null>(null);
  const reprobe = useReprobe();
  const ready = !!title && !!detail;
  const currentSets = (detail?.cueSets ?? []).filter((c) => c.isCurrent).map((c) => c.id);
  const doReprobe = () => detail && reprobe.mutate(detail.file.path);
  const actions: ToolbarAction[] = [
    { key: 'generate', label: t('title:actions.generate'), icon: IconPlayerPlay, onClick: () => setOpen('generate'), disabled: !ready },
    { key: 'regenerate', label: t('title:actions.regenerate'), icon: IconRepeat, onClick: () => setOpen('regenerate'), disabled: !ready },
    { key: 'source', label: t('title:actions.changeSource'), icon: IconSwitchHorizontal, onClick: () => setOpen('source'), disabled: !ready },
    { key: 'layout', label: t('title:actions.changeLayout'), icon: IconLayoutColumns, onClick: () => setOpen('layout'), disabled: !ready },
    { key: 'reprobe', label: t('title:actions.reprobe'), icon: IconRefresh, onClick: doReprobe, loading: reprobe.isPending, disabled: !detail },
    { key: 'overrides', label: t('title:actions.editOverrides'), icon: IconAdjustments, onClick: () => setOpen('overrides'), disabled: !title },
  ];
  const close = () => setOpen(null);
  // Remounted when the stored overrides change, so a reopened form starts from the saved values.
  const overridesKey = `${title?.languageOverride}|${title?.layoutOverride}`;
  const modals = title && (
    <>
      {detail &&
        GENERATE_MODES.map((mode) => (
          <GenerateDialog
            key={mode}
            opened={open === mode}
            onClose={close}
            mode={mode}
            subject={subject}
            targets={targets}
            language={title.effectiveLanguage}
            hasOutputs={detail.outputs.length > 0}
            file={{ path: detail.file.path, verdicts: detail.plan?.verdicts ?? Object.values(detail.verdicts)[0] ?? [] }}
          />
        ))}
      {detail && <ChangeLayoutModal key={overridesKey} opened={open === 'layout'} onClose={close} kind={kind} title={title} cueSetIds={currentSets} />}
      <OverridesModal key={overridesKey} opened={open === 'overrides'} onClose={close} kind={kind} title={title} />
    </>
  );
  return { actions, modals, editOverrides: () => setOpen('overrides'), reprobe: doReprobe, reprobing: reprobe.isPending };
}
