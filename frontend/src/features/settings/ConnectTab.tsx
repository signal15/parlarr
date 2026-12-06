import { ActionIcon, Alert, Badge, Box, Button, Code, Group, Modal, Skeleton, Stack, Switch, Text, TextInput, ThemeIcon, UnstyledButton } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import {
  IconAlertTriangle,
  IconBell,
  IconBellRinging,
  IconDeviceTv,
  IconEye,
  IconEyeOff,
  IconFolders,
  IconMail,
  IconMessageCircle,
  IconMessages,
  IconMovie,
  IconPlug,
  IconPlugConnected,
  IconPlus,
  IconSend,
  IconServer2,
  IconBadgeCc,
  IconWebhook,
  type Icon,
} from '@tabler/icons-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import { ConfirmModal } from '../../components/ConfirmModal';
import { CopyButtonIcon, CopyField } from '../../components/CopyField';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { errorMessage, fieldErrors } from '../../lib/errors';
import { alertStyles, toneStyle } from '../../theme/tone';
import { hostOf } from './privacy';
import { orNull } from './queries';
import { FieldRow, SchemaForm } from './SchemaForm';
import { initialValue, placeErrors, toPayload, validate, visiblePaths, type JsonSchema, type Values } from './schema';
import classes from './settings.module.css';
import type { TabExtensionProps } from './extension';
import { TestResult } from './TestResult';
import type {
  BazarrCommandInfo,
  CheckResult,
  ConnectionCategory,
  ConnectionCreate,
  ConnectionKindSchema,
  ConnectionResource,
  ConnectionTestRequest,
  ConnectionUpdate,
  RootFolderResource,
  WebhookInfo,
} from './types';

/** Categories in page order (03-ui.md §7.7); one without registered kinds is hidden. */
const CATEGORIES: ConnectionCategory[] = ['library', 'subtitles', 'media_server', 'notification'];

const KIND_ICONS: Record<string, Icon> = {
  sonarr: IconDeviceTv,
  radarr: IconMovie,
  bazarr: IconBadgeCc,
  jellyfin: IconServer2,
  emby: IconServer2,
  plex: IconServer2,
  webhook: IconWebhook,
  discord: IconMessages,
  telegram: IconMessageCircle,
  ntfy: IconBell,
  gotify: IconBellRinging,
  email: IconMail,
  apprise: IconSend,
};

/** Config fields that name the server, for the card's host line. */
const URL_FIELDS = ['baseUrl', 'serverUrl', 'apiBaseUrl', 'smtpHost'];

const kindTitle = (t: TFunction, kind: ConnectionKindSchema) => t(`connections:kinds.${kind.kind}.title`, { defaultValue: kind.title });

interface Editing {
  kind: ConnectionKindSchema;
  connection?: ConnectionResource;
}

/**
 * Connect tab (03-ui.md §7.7): connections from `/connections` grouped by category as cards, with
 * add (kind picker), edit, enable, Test, delete, the *arr webhook and root folders, and the Bazarr
 * post-processing command. Replaces the generic form of the tab.
 */
export function ConnectTab({ showAdvanced }: TabExtensionProps) {
  const { t } = useTranslation();
  const kinds = useQuery({
    queryKey: keys.connectionsSchema(),
    queryFn: ({ signal }) => orNull(api.get<ConnectionKindSchema[]>('/connections/schema', undefined, signal)),
  });
  const available = kinds.data ?? [];
  const list = useQuery({
    queryKey: keys.connections({}),
    queryFn: ({ signal }) => api.get<ConnectionResource[]>('/connections', undefined, signal),
    enabled: available.length > 0,
  });
  const [editing, setEditing] = useState<Editing | null>(null);
  const [picking, setPicking] = useState<ConnectionCategory | null>(null);
  const [webhookFor, setWebhookFor] = useState<ConnectionResource | null>(null);
  const [foldersFor, setFoldersFor] = useState<ConnectionResource | null>(null);

  if (kinds.isPending || (available.length > 0 && list.isPending)) return <CardsSkeleton />;
  if (kinds.isError) return <ErrorState error={kinds.error} onRetry={() => void kinds.refetch()} />;
  if (list.isError) return <ErrorState error={list.error} onRetry={() => void list.refetch()} />;
  if (available.length === 0) {
    return <EmptyState icon={IconPlug} title={t('connections:empty.title')} description={t('connections:empty.description')} />;
  }

  const connections = list.data ?? [];
  const add = (category: ConnectionCategory) => {
    const inCategory = available.filter((kind) => kind.category === category);
    if (inCategory.length === 1) setEditing({ kind: inCategory[0] });
    else setPicking(category);
  };

  return (
    <>
      {CATEGORIES.filter((category) => available.some((kind) => kind.category === category)).map((category) => {
        const items = connections.filter((connection) => connection.category === category);
        return (
          <section key={category} className={classes.section} aria-labelledby={`connect-${category}`} data-category={category}>
            <h2 id={`connect-${category}`} className={classes.sectionTitle}>
              {t(`connections:categories.${category}`)}
            </h2>
            <div className={classes.cards}>
              {items.map((connection) => {
                const kind = available.find((k) => k.kind === connection.kind);
                return (
                  <ConnectionCard
                    key={connection.id}
                    connection={connection}
                    kindLabel={kind ? kindTitle(t, kind) : connection.kind}
                    onEdit={() => kind && setEditing({ kind, connection })}
                    onWebhook={category === 'library' ? () => setWebhookFor(connection) : undefined}
                    onFolders={category === 'library' ? () => setFoldersFor(connection) : undefined}
                  />
                );
              })}
              <UnstyledButton className={`${classes.card} ${classes.cardButton} ${classes.addCard}`} onClick={() => add(category)}>
                <IconPlus size={22} aria-hidden />
                <span>{t('connections:add', { category: t(`connections:categories.${category}`) })}</span>
              </UnstyledButton>
            </div>
            {items.length === 0 && (
              <Text size="xs" c="var(--parlarr-text-secondary)" mt="xs">
                {t('connections:noneInCategory')}
              </Text>
            )}
            {category === 'subtitles' && <BazarrCommand />}
          </section>
        );
      })}
      <KindPicker
        category={picking}
        kinds={available.filter((kind) => kind.category === picking)}
        onClose={() => setPicking(null)}
        onPick={(kind) => {
          setPicking(null);
          setEditing({ kind });
        }}
      />
      {editing && <ConnectionModal {...editing} showAdvanced={showAdvanced} onClose={() => setEditing(null)} />}
      {webhookFor && <WebhookModal connection={webhookFor} onClose={() => setWebhookFor(null)} />}
      {foldersFor && <RootFoldersModal connection={foldersFor} onClose={() => setFoldersFor(null)} />}
    </>
  );
}

function CardsSkeleton() {
  const { t } = useTranslation();
  return (
    <Stack gap="lg" data-loading role="status" aria-label={t('common:states.loading')}>
      {Array.from({ length: 2 }, (_, i) => (
        <Box key={i}>
          <Skeleton h={22} w={180} mb="sm" />
          <div className={classes.cards}>
            {Array.from({ length: 3 }, (__, j) => (
              <Skeleton key={j} h={104} radius="md" />
            ))}
          </div>
        </Box>
      ))}
    </Stack>
  );
}

interface ConnectionCardProps {
  connection: ConnectionResource;
  kindLabel: string;
  onEdit: () => void;
  onWebhook?: () => void;
  onFolders?: () => void;
}

function ConnectionCard({ connection, kindLabel, onEdit, onWebhook, onFolders }: ConnectionCardProps) {
  const { t } = useTranslation();
  const KindIcon = KIND_ICONS[connection.kind] ?? IconPlug;
  const urlField = URL_FIELDS.find((field) => typeof connection.config[field] === 'string' && connection.config[field]);
  return (
    <div className={classes.card} data-testid="connection-card">
      <Group gap="sm" wrap="nowrap" align="flex-start">
        <ThemeIcon size={36} radius="md" style={toneStyle('accent')} aria-hidden>
          <KindIcon size={20} stroke={1.6} />
        </ThemeIcon>
        <Box miw={0} flex={1}>
          <UnstyledButton className={classes.cardTitle} onClick={onEdit} aria-label={t('connections:edit', { name: connection.name })}>
            {connection.name}
          </UnstyledButton>
          <Text size="xs" c="var(--parlarr-text-secondary)">
            {kindLabel}
          </Text>
          {urlField && (
            <Text size="xs" ff="monospace" c="var(--parlarr-text-secondary)" truncate>
              {hostOf(String(connection.config[urlField]))}
            </Text>
          )}
        </Box>
      </Group>
      <Group gap={6} className={classes.cardActions} justify="space-between" wrap="nowrap">
        <Group gap={6}>
          {onWebhook && (
            <Button size="compact-xs" variant="default" leftSection={<IconWebhook size={14} />} onClick={onWebhook}>
              {t('connections:webhookInfo.button')}
            </Button>
          )}
          {onFolders && (
            <Button size="compact-xs" variant="default" leftSection={<IconFolders size={14} />} onClick={onFolders}>
              {t('connections:rootFolders.button')}
            </Button>
          )}
        </Group>
        <Badge variant="light" radius="sm" style={{ ...toneStyle(connection.enabled ? 'success' : 'neutral'), flexShrink: 0 }}>
          {t(connection.enabled ? 'connections:enabled' : 'connections:disabled')}
        </Badge>
      </Group>
    </div>
  );
}

function KindPicker({ category, kinds, onClose, onPick }: { category: ConnectionCategory | null; kinds: ConnectionKindSchema[]; onClose: () => void; onPick: (kind: ConnectionKindSchema) => void }) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  return (
    <Modal
      opened={category !== null}
      onClose={onClose}
      title={category ? t('connections:pickKind', { category: t(`connections:categories.${category}`) }) : ''}
      size="lg"
      fullScreen={mobile}
      radius="lg"
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
    >
      <div className={classes.cards}>
        {kinds.map((kind) => {
          const KindIcon = KIND_ICONS[kind.kind] ?? IconPlug;
          return (
            <UnstyledButton key={kind.kind} className={`${classes.card} ${classes.cardButton}`} onClick={() => onPick(kind)} style={{ minHeight: 72 }}>
              <Group gap="sm" wrap="nowrap">
                <ThemeIcon size={36} radius="md" style={toneStyle('accent')} aria-hidden>
                  <KindIcon size={20} stroke={1.6} />
                </ThemeIcon>
                <Text fw={600}>{kindTitle(t, kind)}</Text>
              </Group>
            </UnstyledButton>
          );
        })}
      </div>
    </Modal>
  );
}

interface ConnectionModalProps extends Editing {
  showAdvanced: boolean;
  onClose: () => void;
}

/** Add or edit one connection: name, enabled, the kind's config form, Test, Save, Delete. */
function ConnectionModal({ kind, connection, showAdvanced, onClose }: ConnectionModalProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const mobile = useMediaQuery('(max-width: 48em)');
  const root = kind.schema as JsonSchema;
  const title = kindTitle(t, kind);
  const [name, setName] = useState(connection?.name ?? title);
  const [enabled, setEnabled] = useState(connection?.enabled ?? true);
  const [config, setConfig] = useState<Values>(() => connection?.config ?? (initialValue(root, root) as Values));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [result, setResult] = useState<CheckResult | null>(null);
  const [deleting, setDeleting] = useState(false);
  const payload = () => toPayload(root, root, config) as Values;

  /** 422 `config.*` → config field, `name` → name; 409 → duplicate name. */
  const applyError = (error: unknown): boolean => {
    if (error instanceof ApiError && error.status === 409) {
      setErrors({ name: t('connections:errors.duplicateName') });
      return true;
    }
    const fields = fieldErrors(error);
    if (!Object.keys(fields).length) return false;
    setErrors(Object.fromEntries(Object.entries(fields).map(([path, message]) => [path.replace(/^config\.?/, ''), message])));
    return true;
  };
  const check = () => {
    const found = validate(root, config, showAdvanced, t);
    if (!name.trim()) found.name = t('settings:validation.required');
    setErrors(found);
    return Object.keys(found).length === 0;
  };

  const test = useMutation({
    mutationFn: () => api.post<CheckResult>('/connections/test', { id: connection?.id ?? null, kind: kind.kind, config: payload() } satisfies ConnectionTestRequest),
    onSuccess: setResult,
    onError: (error) => {
      applyError(error);
      setResult({ ok: false, message: errorMessage(error, t), details: {} });
    },
  });
  const save = useMutation({
    mutationFn: () =>
      connection
        ? api.put<ConnectionResource>(`/connections/${connection.id}`, { name: name.trim(), enabled, config: payload() } satisfies ConnectionUpdate)
        : api.post<ConnectionResource>('/connections', { kind: kind.kind, name: name.trim(), enabled, config: payload() } satisfies ConnectionCreate),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['connections'] });
      notifications.show({ color: 'teal', message: t('connections:saved', { name: name.trim() }) });
      onClose();
    },
    onError: (error) => {
      if (!applyError(error)) notifications.show({ color: 'red', message: errorMessage(error, t), autoClose: error instanceof ApiError && error.status >= 500 ? false : 4000 });
    },
  });
  const remove = useMutation({
    mutationFn: () => api.delete<unknown>(`/connections/${connection?.id}`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['connections'] });
      notifications.show({ color: 'teal', message: t('connections:deleted', { name: connection?.name }) });
      setDeleting(false);
      onClose();
    },
    onError: (error) => {
      setDeleting(false);
      notifications.show({ color: 'red', message: errorMessage(error, t) });
    },
  });

  const { placed, unplaced } = placeErrors(
    Object.fromEntries(Object.entries(errors).filter(([path, message]) => path !== 'name' && message)),
    visiblePaths(root, config, showAdvanced),
  );
  const order = { inputWrapperOrder: ['input', 'error', 'description'] as ('input' | 'error' | 'description')[] };

  return (
    <Modal
      opened
      onClose={onClose}
      title={connection ? t('connections:editTitle', { kind: title, name: connection.name }) : t('connections:addTitle', { kind: title })}
      size="xl"
      fullScreen={mobile}
      radius="lg"
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
    >
      <form
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (check()) save.mutate();
        }}
      >
        <FieldRow id="connection-name" label={t('connections:name')} required>
          <TextInput
            {...order}
            id="connection-name"
            className={classes.medium}
            value={name}
            maxLength={128}
            onChange={(event) => {
              setName(event.currentTarget.value);
              setErrors((current) => ({ ...current, name: '' }));
            }}
            error={errors.name || undefined}
            data-autofocus
          />
        </FieldRow>
        <FieldRow id="connection-enabled" label={t('connections:enable')}>
          <Switch id="connection-enabled" checked={enabled} onChange={(event) => setEnabled(event.currentTarget.checked)} mt={6} />
        </FieldRow>
        {unplaced.length > 0 && (
          <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('danger')} my="sm" role="alert">
            {unplaced.map((message) => (
              <Text key={message} size="sm">
                {message}
              </Text>
            ))}
          </Alert>
        )}
        <SchemaForm
          schema={root}
          value={config}
          onChange={(next, path) => {
            setConfig(next);
            setErrors((current) => ({ ...current, [path]: '' }));
          }}
          errors={placed}
          showAdvanced={showAdvanced}
          prefix={`connections:${kind.kind}`}
          idPrefix={`connection-${kind.kind}`}
          disabled={save.isPending}
        />
        {result && (
          <Box mt="md">
            <TestResult result={result} />
          </Box>
        )}
        <Group justify="space-between" mt="lg" gap="sm">
          <Box>
            {connection && (
              <Button variant="subtle" color="red" onClick={() => setDeleting(true)} c="var(--parlarr-danger)">
                {t('common:actions.delete')}
              </Button>
            )}
          </Box>
          <Group gap="sm">
            <Button variant="default" leftSection={<IconPlugConnected size={16} />} loading={test.isPending} onClick={() => check() && test.mutate()}>
              {t('settings:toolbar.test')}
            </Button>
            <Button variant="default" onClick={onClose}>
              {t('common:actions.cancel')}
            </Button>
            <Button type="submit" loading={save.isPending}>
              {t('common:actions.save')}
            </Button>
          </Group>
        </Group>
      </form>
      <ConfirmModal
        opened={deleting}
        title={t('connections:deleteTitle')}
        message={t('connections:deleteMessage', { name: connection?.name })}
        confirmLabel={t('common:actions.delete')}
        danger
        loading={remove.isPending}
        onConfirm={() => remove.mutate()}
        onClose={() => setDeleting(false)}
      />
    </Modal>
  );
}

function WebhookModal({ connection, onClose }: { connection: ConnectionResource; onClose: () => void }) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const info = useQuery({
    queryKey: keys.connectionWebhook(connection.id),
    queryFn: ({ signal }) => api.get<WebhookInfo>(`/connections/${connection.id}/webhook`, undefined, signal),
  });
  return (
    <Modal opened onClose={onClose} title={t('connections:webhookInfo.title', { name: connection.name })} size="lg" fullScreen={mobile} radius="lg" closeButtonProps={{ 'aria-label': t('common:actions.close') }}>
      {info.isPending && <Skeleton h={80} data-loading />}
      {info.isError && <ErrorState error={info.error} onRetry={() => void info.refetch()} section />}
      {info.data && (
        <Stack gap="sm">
          <CopyField label={t('connections:webhookInfo.url')} value={info.data.url} mask={maskApiKey} />
          <div>
            <Text size="sm" fw={500} mb={4}>
              {t('connections:webhookInfo.events')}
            </Text>
            <Group gap={6}>
              {info.data.events.map((event) => (
                <Badge key={event} variant="default" radius="sm" tt="none">
                  {event}
                </Badge>
              ))}
            </Group>
          </div>
          <Text size="sm" c="var(--parlarr-text-secondary)" style={{ whiteSpace: 'pre-line' }}>
            {info.data.instructions}
          </Text>
        </Stack>
      )}
    </Modal>
  );
}

function RootFoldersModal({ connection, onClose }: { connection: ConnectionResource; onClose: () => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const mobile = useMediaQuery('(max-width: 48em)');
  const folders = useQuery({
    queryKey: keys.rootFolders(connection.id),
    queryFn: ({ signal }) => api.get<RootFolderResource[]>(`/connections/${connection.id}/rootfolders`, undefined, signal),
  });
  // `media_management` arrives with PR-10; without it "Add to library roots" is hidden.
  const media = useQuery({
    queryKey: keys.settings('media_management'),
    queryFn: ({ signal }) => orNull(api.get<Values>('/settings/media_management', undefined, signal)),
  });
  const addRoot = useMutation({
    mutationFn: (path: string) => {
      const current = media.data as Values;
      const roots = Array.isArray(current.libraryRoots) ? current.libraryRoots : [];
      return api.put<Values>('/settings/media_management', { ...current, libraryRoots: [...roots, path] });
    },
    onSuccess: (saved, path) => {
      queryClient.setQueryData(keys.settings('media_management'), saved);
      void queryClient.invalidateQueries({ queryKey: keys.rootFolders(connection.id) });
      notifications.show({ color: 'teal', message: t('connections:rootFolders.added', { path }) });
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error, t) }),
  });
  return (
    <Modal opened onClose={onClose} title={t('connections:rootFolders.title', { name: connection.name })} size="lg" fullScreen={mobile} radius="lg" closeButtonProps={{ 'aria-label': t('common:actions.close') }}>
      {folders.isPending && <Skeleton h={80} data-loading />}
      {folders.isError && <ErrorState error={folders.error} onRetry={() => void folders.refetch()} section />}
      {folders.data?.length === 0 && (
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {t('connections:rootFolders.empty')}
        </Text>
      )}
      <Stack gap="xs">
        {folders.data?.map((folder) => (
          <div key={folder.path} className={classes.listRow} data-testid="root-folder">
            <Box flex="1 1 240px" miw={0}>
              <Text size="sm" ff="monospace" style={{ overflowWrap: 'anywhere' }}>
                {folder.path}
              </Text>
              {folder.localPath && folder.localPath !== folder.path && (
                <Text size="xs" ff="monospace" c="var(--parlarr-text-secondary)" style={{ overflowWrap: 'anywhere' }}>
                  {t('connections:rootFolders.local', { path: folder.localPath })}
                </Text>
              )}
            </Box>
            <Group gap={6}>
              {!folder.accessible && (
                <Badge variant="light" radius="sm" style={toneStyle('danger')}>
                  {t('connections:rootFolders.notAccessible')}
                </Badge>
              )}
              {!folder.inLibraryRoots && (
                <Badge variant="light" radius="sm" style={toneStyle('warning')}>
                  {t('connections:rootFolders.notInRoots')}
                </Badge>
              )}
              {!folder.inLibraryRoots && media.data && (
                <Button
                  size="compact-xs"
                  variant="default"
                  loading={addRoot.isPending && addRoot.variables === (folder.localPath ?? folder.path)}
                  onClick={() => addRoot.mutate(folder.localPath ?? folder.path)}
                >
                  {t('connections:rootFolders.add')}
                </Button>
              )}
            </Group>
          </div>
        ))}
      </Stack>
    </Modal>
  );
}

/** The command or URL with the value of its `apikey=` parameter masked, as General masks the key. */
const maskApiKey = (command: string): string => command.replace(/(apikey=)[^&\s'"]+/gi, (_, name: string) => `${name}${'•'.repeat(12)}`);

/**
 * Bazarr post-processing command (C§15.2) from `GET /integrations/bazarr/command`; hidden while
 * that route answers 404 (before PR-13).
 */
function BazarrCommand() {
  const { t } = useTranslation();
  const info = useQuery({
    queryKey: keys.bazarrCommand(),
    queryFn: ({ signal }) => orNull(api.get<BazarrCommandInfo>('/integrations/bazarr/command', undefined, signal)),
  });
  const [revealed, setRevealed] = useState(false);
  if (info.isError) return <ErrorState error={info.error} onRetry={() => void info.refetch()} section />;
  if (!info.data) return null;
  return (
    <Box className={classes.card} mt="sm" data-testid="bazarr-command" style={{ minHeight: 0 }}>
      <Group justify="space-between" wrap="nowrap" align="flex-start">
        <Group gap="sm" wrap="nowrap">
          <ThemeIcon size={36} radius="md" style={toneStyle('accent')} aria-hidden>
            <IconBadgeCc size={20} stroke={1.6} />
          </ThemeIcon>
          <div>
            <Text fw={600}>{t('connections:bazarrCommand.title')}</Text>
            <Text size="xs" c="var(--parlarr-text-secondary)">
              {t('connections:bazarrCommand.subtitle')}
            </Text>
          </div>
        </Group>
        <Group gap={2} wrap="nowrap">
          <ActionIcon
            variant="subtle"
            color="gray"
            onClick={() => setRevealed((r) => !r)}
            aria-label={t(revealed ? 'connections:bazarrCommand.hideKey' : 'connections:bazarrCommand.showKey')}
            aria-pressed={revealed}
          >
            {revealed ? <IconEyeOff size={16} /> : <IconEye size={16} />}
          </ActionIcon>
          {/* Copy always copies the full command, key included. */}
          <CopyButtonIcon value={info.data.command} />
        </Group>
      </Group>
      <pre className={classes.command} tabIndex={0}>
        {revealed ? info.data.command : maskApiKey(info.data.command)}
      </pre>
      <Group gap={6} wrap="wrap">
        <Text size="xs" c="var(--parlarr-text-secondary)">
          {t('connections:bazarrCommand.variables')}
        </Text>
        {info.data.variables.map((variable) => (
          <Code key={variable}>{variable}</Code>
        ))}
      </Group>
      <Text size="sm" c="var(--parlarr-text-secondary)" style={{ whiteSpace: 'pre-line' }}>
        {info.data.instructions}
      </Text>
    </Box>
  );
}
