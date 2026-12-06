import { Button, Group, Modal, Text } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

interface ConfirmModalProps {
  opened: boolean;
  title: string;
  /** What will happen, naming the object ("Delete the output Invented Film.fr.learn.ass?"). */
  message: ReactNode;
  confirmLabel: string;
  /** Destructive: the confirm button is red. */
  danger?: boolean;
  loading?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}

/** Confirmation for destructive or costly actions, danger button on the right (03-ui.md §4.1). */
export function ConfirmModal({ opened, title, message, confirmLabel, danger, loading, onConfirm, onClose }: ConfirmModalProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={title}
      centered
      fullScreen={mobile}
      radius="lg"
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
    >
      {typeof message === 'string' ? <Text size="sm">{message}</Text> : message}
      <Group justify="flex-end" mt="lg" gap="sm">
        <Button variant="default" onClick={onClose} disabled={loading} data-autofocus={danger || undefined}>
          {t('common:actions.cancel')}
        </Button>
        <Button
          onClick={onConfirm}
          loading={loading}
          style={danger ? { background: 'var(--parlarr-danger-filled)' } : undefined}
          data-autofocus={!danger || undefined}
        >
          {confirmLabel}
        </Button>
      </Group>
    </Modal>
  );
}
