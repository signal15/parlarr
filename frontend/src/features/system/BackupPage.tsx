import { ActionIcon, Alert, Anchor, Button, Group, Stack, Text, Tooltip } from '@mantine/core';
import { IconArchive, IconDatabaseExport, IconDownload, IconLock, IconPower, IconRestore, IconTrash, IconUpload } from '@tabler/icons-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { Trans, useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { api, mediaUrl } from '../../api/client';
import { keys } from '../../api/keys';
import { ConfirmModal } from '../../components/ConfirmModal';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { Page } from '../../components/Page';
import { PageToolbar } from '../../components/PageToolbar';
import { RelativeTime } from '../../components/RelativeTime';
import { formatBytes } from '../../lib/format';
import { alertStyles } from '../../theme/tone';
import { notify, notifyError, type BackupResource, type RestoreResponse } from './api';
import { ToneBadge, useRowActionSize } from './parts';
import classes from './system.module.css';
import { useRestart } from './useRestart';

type Pending = { action: 'restore' | 'delete'; backup: BackupResource } | null;

/** System → Backup (03-ui.md §5.12, SEC-61): backups of /config, which contain secrets. */
export function BackupPage() {
  const { t } = useTranslation();
  const actionSize = useRowActionSize();
  const queryClient = useQueryClient();
  const restart = useRestart();
  const fileInput = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState<Pending>(null);
  const [restored, setRestored] = useState<RestoreResponse | null>(null);
  const backups = useQuery({
    queryKey: keys.systemBackups(),
    queryFn: ({ signal }) => api.get<BackupResource[]>('/system/backups', undefined, signal),
  });
  const fail = (error: unknown) => notifyError(t, error);
  const onRestored = (response: RestoreResponse) => {
    setPending(null);
    setRestored(response);
  };

  const create = useMutation({
    mutationFn: () => api.post<BackupResource>('/system/backups'),
    onSuccess: (backup) => {
      void queryClient.invalidateQueries({ queryKey: keys.systemBackups() });
      notify(t, 'green', t('system:backup.created', { name: backup.name }));
    },
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: (name: string) => api.delete<undefined>(`/system/backups/${encodeURIComponent(name)}`),
    onSuccess: (_, name) => {
      setPending(null);
      void queryClient.invalidateQueries({ queryKey: keys.systemBackups() });
      notify(t, 'green', t('system:backup.deleted', { name }));
    },
    onError: fail,
  });
  const restore = useMutation({
    mutationFn: (name: string) => api.post<RestoreResponse>(`/system/backups/${encodeURIComponent(name)}/restore`),
    onSuccess: onRestored,
    onError: fail,
  });
  const upload = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append('file', file);
      return api.post<RestoreResponse>('/system/backups/upload', form);
    },
    onSuccess: onRestored,
    onError: fail,
  });

  const columns: Column<BackupResource>[] = [
    { key: 'name', header: t('system:backup.columns.name'), primary: true, render: (b) => <span className={classes.mono}>{b.name}</span> },
    {
      key: 'kind',
      header: t('system:backup.columns.kind'),
      render: (b) => (
        <ToneBadge tone={b.kind === 'manual' ? 'accent' : 'neutral'} icon={b.kind === 'manual' ? IconArchive : IconDatabaseExport}>
          {t(`system:backup.kinds.${b.kind}`)}
        </ToneBadge>
      ),
    },
    { key: 'size', header: t('system:backup.columns.size'), render: (b) => formatBytes(b.size) },
    { key: 'created', header: t('system:backup.columns.created'), render: (b) => <RelativeTime value={b.createdAt} /> },
    {
      key: 'actions',
      header: t('common:table.rowActions'),
      width: 116,
      render: (b) => (
        <Group gap={2} wrap="nowrap" justify="flex-end">
          <Tooltip label={t('system:download')}>
            <ActionIcon
              component="a"
              href={mediaUrl(`/system/backups/${encodeURIComponent(b.name)}`)}
              download={b.name}
              variant="subtle"
              color="gray"
              size={actionSize}
              aria-label={t('system:downloadOf', { name: b.name })}
            >
              <IconDownload size={18} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label={t('system:backup.restore')}>
            <ActionIcon variant="subtle" color="gray" size={actionSize} aria-label={t('system:backup.restoreOf', { name: b.name })} onClick={() => setPending({ action: 'restore', backup: b })}>
              <IconRestore size={18} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label={t('common:actions.delete')}>
            <ActionIcon variant="subtle" color="gray" c="var(--parlarr-danger)" size={actionSize} aria-label={t('system:backup.deleteOf', { name: b.name })} onClick={() => setPending({ action: 'delete', backup: b })}>
              <IconTrash size={18} />
            </ActionIcon>
          </Tooltip>
        </Group>
      ),
    },
  ];

  const toolbar = (
    <PageToolbar
      actions={[
        { key: 'backup', label: t('system:backup.backupNow'), icon: IconArchive, onClick: () => create.mutate(), loading: create.isPending },
        {
          key: 'restoreFile',
          label: t('system:backup.restoreFromFile'),
          icon: IconUpload,
          onClick: () => fileInput.current?.click(),
          loading: upload.isPending,
        },
      ]}
      refreshing={backups.isFetching && !backups.isPending}
    />
  );

  return (
    <Page pageId="system-backup" title={t('nav:items.backup')} toolbar={toolbar}>
      {restart.modal}
      <input
        ref={fileInput}
        type="file"
        accept=".zip,application/zip"
        hidden
        data-testid="restore-file"
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = '';
          if (file) upload.mutate(file);
        }}
      />
      <Stack gap="md">
        <Alert variant="light" icon={<IconLock size={18} />} title={t('system:backup.secretsTitle')} styles={alertStyles('warning')}>
          <Text size="sm">
            <Trans
              i18nKey="system:backup.secretsBody"
              components={{ schedule: <Anchor component={Link} to="/settings/general" size="sm" c="inherit" underline="always" fw={600} /> }}
            />
          </Text>
        </Alert>
        {restored && (
          <Alert variant="light" icon={<IconRestore size={18} />} title={t('system:backup.stagedTitle')} styles={alertStyles('success')} role="status">
            <Group justify="space-between" gap="sm" wrap="wrap">
              <Text size="sm">{restored.message}</Text>
              {restored.restartRequired && (
                <Button size="xs" leftSection={<IconPower size={14} />} onClick={restart.open} loading={restart.pending}>
                  {t('system:restart.action')}
                </Button>
              )}
            </Group>
          </Alert>
        )}
        <DataTable
          caption={t('system:backup.caption')}
          columns={columns}
          rows={backups.data}
          rowKey={(b) => b.name}
          loading={backups.isPending}
          error={backups.error}
          onRetry={() => void backups.refetch()}
          empty={
            <EmptyState
              icon={IconArchive}
              title={t('system:backup.emptyTitle')}
              description={t('system:backup.emptyBody')}
              action={{ label: t('system:backup.backupNow'), onClick: () => create.mutate() }}
            />
          }
        />
      </Stack>
      <ConfirmModal
        opened={pending?.action === 'restore'}
        title={t('system:backup.restoreTitle')}
        message={t('system:backup.restoreMessage', { name: pending?.backup.name })}
        confirmLabel={t('system:backup.restore')}
        danger
        loading={restore.isPending}
        onConfirm={() => pending && restore.mutate(pending.backup.name)}
        onClose={() => setPending(null)}
      />
      <ConfirmModal
        opened={pending?.action === 'delete'}
        title={t('system:backup.deleteTitle')}
        message={t('system:backup.deleteMessage', { name: pending?.backup.name })}
        confirmLabel={t('common:actions.delete')}
        danger
        loading={remove.isPending}
        onConfirm={() => pending && remove.mutate(pending.backup.name)}
        onClose={() => setPending(null)}
      />
    </Page>
  );
}
