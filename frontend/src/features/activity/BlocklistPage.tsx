import { ActionIcon, Button, Group, Modal, Select, Stack, Text, TextInput, Tooltip } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconBan, IconPlus, IconTrash } from '@tabler/icons-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import type { components } from '../../api/schema';
import { ConfirmModal } from '../../components/ConfirmModal';
import { CopyButtonIcon } from '../../components/CopyField';
import { DataTable, type Column } from '../../components/DataTable';
import { EmptyState } from '../../components/EmptyState';
import { LanguageBadge } from '../../components/LanguageBadge';
import { RelativeTime } from '../../components/RelativeTime';
import { errorMessage } from '../../lib/errors';
import { showBulkResult, toastError } from './actions';
import { useBlocklist, type BlocklistResource } from './data';
import { ActivityPage, BulkBar, JobLink, middleTruncate, useListParams, useSelection } from './ui';
import classes from './activity.module.css';

type LanguageResource = components['schemas']['LanguageResource'];

function useLanguages() {
  return useQuery({
    queryKey: keys.languages(),
    queryFn: ({ signal }) => api.get<LanguageResource[]>('/languages', undefined, signal),
    staleTime: Infinity,
  });
}

/** "Add" modal: path (text; must resolve inside a library root), language or all, reason. */
function AddModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const mobile = useMediaQuery('(max-width: 48em)');
  const languages = useLanguages();
  const [videoPath, setVideoPath] = useState('');
  const [language, setLanguage] = useState('');
  const [reason, setReason] = useState('');
  const add = useMutation({
    mutationFn: () =>
      api.post<BlocklistResource>('/blocklist', {
        videoPath: videoPath.trim(),
        language: language || null,
        reason: reason.trim() || t('activity:blocklist.reasonDefault'),
      }),
    onSuccess: () => {
      notifications.show({ message: t('activity:blocklist.added') });
      void queryClient.invalidateQueries({ queryKey: keys.blocklist() });
      setVideoPath('');
      setLanguage('');
      setReason('');
      close();
    },
  });
  const pathError =
    add.error instanceof ApiError && add.error.code === 'conflict'
      ? t('activity:blocklist.add.duplicate')
      : add.error
        ? errorMessage(add.error, t)
        : null;
  const close = () => {
    add.reset();
    onClose();
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    add.mutate();
  };
  return (
    <Modal
      opened={opened}
      onClose={close}
      title={t('activity:blocklist.add.title')}
      centered
      fullScreen={mobile}
      radius="lg"
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
    >
      <form onSubmit={submit}>
        <Stack gap="md">
          <TextInput
            label={t('activity:blocklist.add.path')}
            description={t('activity:blocklist.add.pathHelp')}
            required
            data-autofocus
            value={videoPath}
            onChange={(e) => setVideoPath(e.currentTarget.value)}
            error={pathError}
            classNames={{ input: classes.mono }}
          />
          <Select
            label={t('activity:blocklist.add.language')}
            value={language}
            onChange={(value) => setLanguage(value ?? '')}
            allowDeselect={false}
            searchable
            data={[
              { value: '', label: t('activity:blocklist.allLanguages') },
              ...(languages.data ?? []).map((l) => ({ value: l.code, label: `${l.name} (${l.code})` })),
            ]}
          />
          <TextInput
            label={t('activity:blocklist.add.reason')}
            placeholder={t('activity:blocklist.reasonDefault')}
            value={reason}
            onChange={(e) => setReason(e.currentTarget.value)}
            maxLength={1000}
          />
          <Group justify="flex-end" gap="sm">
            <Button variant="default" onClick={close}>
              {t('common:actions.cancel')}
            </Button>
            <Button type="submit" loading={add.isPending} disabled={!videoPath.trim()}>
              {t('activity:blocklist.add.submit')}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

export function BlocklistPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const mobile = useMediaQuery('(max-width: 48em)');
  const list = useListParams();
  const query = useBlocklist(list.apiParams);
  const select = useSelection(query.data?.records);
  const [adding, setAdding] = useState(false);
  const [confirmBulk, setConfirmBulk] = useState(false);
  // One DELETE per entry; allSettled so a failure neither hides the removals that worked nor
  // leaves removed ids selected.
  const remove = useMutation({
    mutationFn: async ({ ids }: { ids: number[]; bulk: boolean }) => {
      const settled = await Promise.allSettled(ids.map((id) => api.delete(`/blocklist/${id}`)));
      return ids.map((id, i) => ({ id, result: settled[i] }));
    },
    onSuccess: (results, { bulk }) => {
      const failed = results.flatMap(({ id, result }) => (result.status === 'rejected' ? [{ id, error: result.reason as unknown }] : []));
      const removed = results.length - failed.length;
      if (!bulk) {
        if (failed.length) toastError(failed[0].error, t);
        else {
          notifications.show({ message: t('activity:blocklist.removed', { count: removed }) });
          // A removed row leaves the selection; select mode itself stays on.
          select.keep(select.ids.filter((id) => id !== results[0].id));
        }
        return;
      }
      showBulkResult(
        t('activity:blocklist.removed', { count: removed }),
        t('activity:blocklist.removeFailed', { count: failed.length }),
        failed.map(({ id, error }) => ({ id, message: errorMessage(error, t) })),
        t,
      );
      setConfirmBulk(false);
      if (failed.length) select.keep(failed.map((f) => f.id));
      else select.stop();
    },
    onError: (error) => toastError(error, t),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: keys.blocklist() }),
  });

  const columns: Column<BlocklistResource>[] = [
    {
      key: 'videoPath',
      header: t('activity:columns.videoPath'),
      primary: true,
      sortKey: 'videoPath',
      render: (b) => (
        <Group gap={4} wrap="nowrap">
          <Text span className={classes.mono} title={b.videoPath}>
            {middleTruncate(b.videoPath)}
          </Text>
          <CopyButtonIcon value={b.videoPath} />
        </Group>
      ),
    },
    {
      key: 'language',
      header: t('activity:columns.language'),
      sortKey: 'language',
      render: (b) => (b.language ? <LanguageBadge code={b.language} /> : t('activity:blocklist.allLanguages')),
    },
    { key: 'reason', header: t('activity:columns.reason'), render: (b) => b.reason },
    { key: 'job', header: t('activity:columns.job'), render: (b) => (b.jobId ? <JobLink id={b.jobId}>{t('activity:jobNumber', { id: b.jobId })}</JobLink> : '—') },
    { key: 'added', header: t('activity:columns.added'), sortKey: 'createdAt', render: (b) => <RelativeTime value={b.createdAt} /> },
    {
      key: 'actions',
      header: t('common:table.rowActions'),
      render: (b) => (
        <Group justify={mobile ? 'flex-start' : 'flex-end'}>
          <Tooltip label={t('activity:blocklist.remove')}>
            <ActionIcon
              variant="subtle"
              color="var(--parlarr-danger)"
              size={mobile ? 40 : 28}
              aria-label={t('activity:blocklist.removeItem', { path: b.videoPath })}
              onClick={() => remove.mutate({ ids: [b.id], bulk: false })}
            >
              <IconTrash size={16} />
            </ActionIcon>
          </Tooltip>
        </Group>
      ),
    },
  ];

  return (
    <ActivityPage
      pageId="activity-blocklist"
      title={t('activity:blocklist.title')}
      onRefresh={() => void query.refetch()}
      refreshing={query.isFetching && !query.isLoading}
      select={select}
      actions={[{ key: 'add', label: t('activity:blocklist.add.action'), icon: IconPlus, onClick: () => setAdding(true) }]}
    >
      {select.active && (
        <BulkBar
          count={select.ids.length}
          onClear={select.stop}
          busy={remove.isPending}
          actions={[{ key: 'remove', label: t('activity:blocklist.remove'), danger: true, onClick: () => setConfirmBulk(true) }]}
        />
      )}
      <DataTable
        caption={t('activity:blocklist.title')}
        columns={columns}
        rows={query.data?.records}
        rowKey={(b) => b.id}
        loading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        sort={list.sort}
        onSort={list.onSort}
        selection={select.selection}
        paging={list.paging(query.data?.totalRecords ?? 0)}
        empty={
          <EmptyState
            icon={IconBan}
            title={t('activity:blocklist.empty.title')}
            description={t('activity:blocklist.empty.body')}
            action={{ label: t('activity:blocklist.add.action'), onClick: () => setAdding(true) }}
          />
        }
      />
      <AddModal opened={adding} onClose={() => setAdding(false)} />
      <ConfirmModal
        opened={confirmBulk}
        title={t('activity:blocklist.confirmRemove.title')}
        message={t('activity:blocklist.confirmRemove.message', { count: select.ids.length })}
        confirmLabel={t('activity:blocklist.remove')}
        danger
        loading={remove.isPending}
        onConfirm={() => remove.mutate({ ids: select.ids, bulk: true })}
        onClose={() => setConfirmBulk(false)}
      />
    </ActivityPage>
  );
}
