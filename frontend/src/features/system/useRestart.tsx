import { useMutation } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import { ConfirmModal } from '../../components/ConfirmModal';
import { notify, notifyError } from './api';

/**
 * Restart with confirmation (`POST /system/restart`). The server answers 202 and then sends
 * `system.shutdown` with `restart: true`, which shows the shell's "Restarting…" banner.
 */
export function useRestart() {
  const { t } = useTranslation();
  const [opened, setOpened] = useState(false);
  const restart = useMutation({
    mutationFn: () => api.post<undefined>('/system/restart'),
    onSuccess: () => {
      setOpened(false);
      notify(t, 'blue', t('system:restart.requested'));
    },
    onError: (error) => notifyError(t, error),
  });
  const modal = (
    <ConfirmModal
      opened={opened}
      title={t('system:restart.title')}
      message={t('system:restart.message')}
      confirmLabel={t('system:restart.confirm')}
      loading={restart.isPending}
      onConfirm={() => restart.mutate()}
      onClose={() => setOpened(false)}
    />
  );
  return { open: () => setOpened(true), modal, pending: restart.isPending };
}
