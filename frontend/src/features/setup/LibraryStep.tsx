import { Badge, Box, Button, Group, Skeleton, Text, TextInput, ThemeIcon } from '@mantine/core';
import { IconDeviceTv, IconFolderPlus, IconMovie, IconPlugConnected, IconPlus } from '@tabler/icons-react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import { ErrorState } from '../../components/ErrorState';
import { errorMessage, fieldErrors } from '../../lib/errors';
import { toneStyle } from '../../theme/tone';
import { hostOf } from '../settings/privacy';
import { FieldRow, SchemaForm } from '../settings/SchemaForm';
import { initialValue, toPayload, validate, type JsonSchema, type Values } from '../settings/schema';
import { RootFolderBadges, warnAboutRoots } from '../settings/rootFolders';
import settingsClasses from '../settings/settings.module.css';
import { TestResult } from '../settings/TestResult';
import type { CheckResult, ConnectionCreate, ConnectionKindSchema, ConnectionResource, ConnectionTestRequest, RootFolderResource } from '../settings/types';
import type { StepProps } from './frame';
import classes from './setup.module.css';
import { pickFields, SectionForm, SectionStep, useSections } from './sections';

/** The library servers this step adds (03-ui.md §5.2). */
export const LIBRARY_KINDS = ['sonarr', 'radarr'] as const;
const KIND_ICONS = { sonarr: IconDeviceTv, radarr: IconMovie } as const;
const SPECS = [{ name: 'media_management', fields: ['libraryRoots', 'pathMappings'] }];
const LIBRARY_FILTER = { category: 'library' };

/** Library connections (Sonarr, Radarr), shared by this step and the summary. */
export function useLibraryConnections() {
  return useQuery({
    queryKey: keys.connections(LIBRARY_FILTER),
    queryFn: ({ signal }) => api.get<ConnectionResource[]>('/connections', LIBRARY_FILTER, signal),
  });
}

/**
 * Step `library`: add Sonarr and/or Radarr (name, URL, API key, Test, Save), their root folders with
 * "Use as library root", then library roots and path mappings (`media_management`). Without a
 * library root every path is rejected (01-architecture.md §6.2), so Next asks for at least one.
 */
export function LibraryStep(props: StepProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const loaded = useSections(SPECS);
  // Saving still works when Parlarr cannot use a root; the warning stays on screen (issue #7).
  const sections = {
    ...loaded,
    save: async () => {
      const result = await loaded.save();
      const saved = queryClient.getQueryData<Values>(keys.settings('media_management'));
      if (result.ok && saved) void warnAboutRoots(saved, t);
      return result;
    },
  };
  const kinds = useQuery({
    queryKey: keys.connectionsSchema(),
    queryFn: ({ signal }) => api.get<ConnectionKindSchema[]>('/connections/schema', undefined, signal),
    staleTime: Infinity,
  });
  const connections = useLibraryConnections();
  const [adding, setAdding] = useState<ConnectionKindSchema | null>(null);
  const available = (kinds.data ?? []).filter((kind) => (LIBRARY_KINDS as readonly string[]).includes(kind.kind));
  const roots = sections.values.media_management?.libraryRoots;
  const rootList = Array.isArray(roots) ? (roots as string[]) : [];

  const useAsRoot = (path: string) => {
    const media = sections.values.media_management;
    if (media && !rootList.includes(path)) sections.setValue('media_management', { ...media, libraryRoots: [...rootList, path] }, 'libraryRoots');
  };

  return (
    <SectionStep
      {...props}
      sections={sections}
      skippable
      extra={() => (rootList.length ? {} : { media_management: { libraryRoots: t('setup:library.rootsRequired') } })}
    >
      <section className={classes.block} aria-labelledby="setup-servers">
        <h3 className={classes.blockTitle} id="setup-servers">
          {t('setup:library.servers')}
        </h3>
        <Text size="sm" c="var(--parlarr-text-secondary)" mb="sm">
          {t('setup:library.serversHelp')}
        </Text>
        {(kinds.isError || connections.isError) && (
          <ErrorState
            error={kinds.error ?? connections.error}
            onRetry={() => void (kinds.isError ? kinds.refetch() : connections.refetch())}
            section
          />
        )}
        {(kinds.isPending || connections.isPending) && !kinds.isError && !connections.isError && <Skeleton h={56} radius="md" data-loading />}
        {connections.data?.map((connection) => (
          <ConnectionCard key={connection.id} connection={connection} roots={rootList} onUseAsRoot={useAsRoot} />
        ))}
        {adding ? (
          <NewConnection key={adding.kind} kind={adding} taken={(connections.data ?? []).map((c) => c.name)} onClose={() => setAdding(null)} />
        ) : (
          <Group gap="sm" mt="sm">
            {available.map((kind) => (
              <Button key={kind.kind} variant="default" leftSection={<IconPlus size={16} />} onClick={() => setAdding(kind)}>
                {t('setup:library.add', { kind: kind.title })}
              </Button>
            ))}
          </Group>
        )}
      </section>
      <section className={classes.block} aria-labelledby="setup-roots">
        <h3 className={classes.blockTitle} id="setup-roots">
          {t('setup:library.roots')}
        </h3>
        <Text size="sm" c="var(--parlarr-text-secondary)" mb="xs">
          {t('setup:library.rootsHelp')}
        </Text>
        <SectionForm sections={sections} name="media_management" />
      </section>
    </SectionStep>
  );
}

/** A saved Sonarr/Radarr connection with the root folders it reports. */
function ConnectionCard({ connection, roots, onUseAsRoot }: { connection: ConnectionResource; roots: string[]; onUseAsRoot: (path: string) => void }) {
  const { t } = useTranslation();
  const folders = useQuery({
    queryKey: keys.rootFolders(connection.id),
    queryFn: ({ signal }) => api.get<RootFolderResource[]>(`/connections/${connection.id}/rootfolders`, undefined, signal),
  });
  const Icon = KIND_ICONS[connection.kind as keyof typeof KIND_ICONS] ?? IconPlugConnected;
  const url = typeof connection.config.baseUrl === 'string' ? connection.config.baseUrl : '';
  return (
    <div className={classes.card} data-testid="setup-connection">
      <Group gap="sm" wrap="nowrap" mb={4}>
        <ThemeIcon variant="light" radius="md" size="md" aria-hidden>
          <Icon size={18} />
        </ThemeIcon>
        <Box miw={0}>
          <Text fw={600} size="sm" truncate>
            {connection.name}
          </Text>
          <Text size="xs" c="var(--parlarr-text-secondary)" truncate>
            {url ? hostOf(url) : connection.kind}
          </Text>
        </Box>
      </Group>
      <Text size="xs" fw={600} c="var(--parlarr-text-secondary)" mt="xs">
        {t('setup:library.rootFolders')}
      </Text>
      {folders.isPending && <Skeleton h={28} mt={4} data-loading />}
      {folders.isError && <ErrorState error={folders.error} onRetry={() => void folders.refetch()} section />}
      {folders.data?.length === 0 && (
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {t('connections:rootFolders.empty')}
        </Text>
      )}
      {folders.data?.map((folder) => {
        const path = folder.localPath ?? folder.path;
        const inRoots = folder.inLibraryRoots || roots.includes(path);
        // The app reports folder.path; a path mapping may turn it into a different local path.
        const app = t(`connections:kinds.${connection.kind}.title`, { defaultValue: connection.kind });
        const hint = !folder.readable
          ? t(path === folder.path ? 'setup:library.notAccessibleHint' : 'setup:library.notAccessibleMappedHint', { path, remote: folder.path, app })
          : !folder.writable && t('setup:library.notWritableHint');
        return (
          <div key={folder.path} className={classes.folder} data-testid="setup-root-folder">
            <Box flex="1 1 200px" miw={0}>
              <Text size="sm" ff="monospace" style={{ overflowWrap: 'anywhere' }}>
                {folder.path}
              </Text>
              {folder.localPath && folder.localPath !== folder.path && (
                <Text size="xs" ff="monospace" c="var(--parlarr-text-secondary)" style={{ overflowWrap: 'anywhere' }}>
                  {t('connections:rootFolders.local', { path: folder.localPath })}
                </Text>
              )}
              {/* Parlarr's own check of the local path: say what to do when it cannot read or write it. */}
              {hint && (
                <Text size="xs" c="var(--parlarr-text-secondary)" mt={2}>
                  {hint}
                </Text>
              )}
            </Box>
            <Group gap={6}>
              <RootFolderBadges folder={folder} connection={connection} />
              {inRoots ? (
                <Badge variant="light" radius="sm" style={toneStyle('success')}>
                  {t('setup:library.inRoots')}
                </Badge>
              ) : folder.readable ? (
                <Button size="compact-xs" className={classes.rootButton} variant="default" leftSection={<IconFolderPlus size={14} />} onClick={() => onUseAsRoot(path)}>
                  {t('setup:library.useAsRoot')}
                </Button>
              ) : null}
            </Group>
          </div>
        );
      })}
    </div>
  );
}

/** Name for a new connection: the kind's title, numbered when taken ("Sonarr 2"). */
export function freeName(title: string, taken: string[]): string {
  if (!taken.includes(title)) return title;
  let n = 2;
  while (taken.includes(`${title} ${n}`)) n += 1;
  return `${title} ${n}`;
}

/**
 * Inline form for one new connection: name, URL and API key (the rest keeps its defaults and is
 * edited in Settings → Connect), Test and Save. It lives inside the step's form, so Enter here
 * saves the connection instead of submitting the step.
 */
function NewConnection({ kind, taken, onClose }: { kind: ConnectionKindSchema; taken: string[]; onClose: () => void }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const root = kind.schema as JsonSchema;
  const shown = pickFields(root, ['baseUrl', 'apiKey']);
  const [name, setName] = useState(() => freeName(kind.title, taken));
  const [config, setConfig] = useState<Values>(() => initialValue(root, root) as Values);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [result, setResult] = useState<CheckResult | null>(null);
  const payload = () => toPayload(root, root, config) as Values;

  const check = () => {
    const found = validate(shown, config, false, t);
    if (!found.baseUrl && !String(config.baseUrl ?? '').trim()) found.baseUrl = t('settings:validation.required');
    if (!name.trim()) found.name = t('settings:validation.required');
    setErrors(found);
    return Object.keys(found).length === 0;
  };
  /** 409 → duplicate name; 422 `config.*` → the field. */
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

  const test = useMutation({
    mutationFn: () => api.post<CheckResult>('/connections/test', { id: null, kind: kind.kind, config: payload() } satisfies ConnectionTestRequest),
    onSuccess: setResult,
    onError: (error) => {
      applyError(error);
      setResult({ ok: false, message: errorMessage(error, t), details: {} });
    },
  });
  const save = useMutation({
    mutationFn: () => api.post<ConnectionResource>('/connections', { kind: kind.kind, name: name.trim(), enabled: true, config: payload() } satisfies ConnectionCreate),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['connections'] });
      onClose();
    },
    onError: (error) => {
      if (!applyError(error)) setResult({ ok: false, message: errorMessage(error, t), details: {} });
    },
  });

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Enter' || !(event.target instanceof HTMLInputElement)) return;
    event.preventDefault();
    if (check()) save.mutate();
  };
  const busy = save.isPending || test.isPending;

  return (
    <div className={classes.card} role="group" aria-labelledby={`setup-new-${kind.kind}`} onKeyDown={onKeyDown} data-testid="setup-new-connection">
      <Text fw={600} size="sm" id={`setup-new-${kind.kind}`} mb="xs">
        {t('connections:addTitle', { kind: kind.title })}
      </Text>
      <FieldRow id={`setup-${kind.kind}-name`} label={t('connections:name')} required>
        <TextInput
          id={`setup-${kind.kind}-name`}
          className={settingsClasses.medium}
          value={name}
          maxLength={128}
          onChange={(event) => {
            setName(event.currentTarget.value);
            setErrors((current) => ({ ...current, name: '' }));
          }}
          error={errors.name || undefined}
          data-autofocus
          autoFocus
        />
      </FieldRow>
      <SchemaForm
        schema={shown}
        value={config}
        onChange={(next, path) => {
          setConfig(next);
          setErrors((current) => ({ ...current, [path]: '' }));
        }}
        errors={Object.fromEntries(Object.entries(errors).filter(([path, message]) => path !== 'name' && message))}
        showAdvanced={false}
        prefix={`connections:${kind.kind}`}
        idPrefix={`setup-${kind.kind}`}
        disabled={save.isPending}
      />
      {result && <TestResult result={result} />}
      <Group justify="flex-end" gap="sm" mt="sm">
        <Button variant="default" leftSection={<IconPlugConnected size={16} />} loading={test.isPending} disabled={save.isPending} onClick={() => check() && test.mutate()}>
          {t('settings:toolbar.test')}
        </Button>
        <Button variant="default" onClick={onClose} disabled={busy}>
          {t('common:actions.cancel')}
        </Button>
        <Button loading={save.isPending} disabled={test.isPending} onClick={() => check() && save.mutate()}>
          {t('common:actions.save')}
        </Button>
      </Group>
    </div>
  );
}
