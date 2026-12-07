import { Alert, Badge, Button, Group, Skeleton, Stack, Switch, Text } from '@mantine/core';
import { useHotkeys, useMediaQuery } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconAlertTriangle, IconArrowBackUp, IconDeviceFloppy, IconPlugConnected, IconSettingsOff } from '@tabler/icons-react';
import { useMutation, useQueries, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useBlocker, useLocation } from 'react-router';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import { bannerStore } from '../../app/banners';
import { ConfirmModal } from '../../components/ConfirmModal';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { Page } from '../../components/Page';
import { PageToolbar, type ToolbarAction } from '../../components/PageToolbar';
import { errorMessage, fieldErrors } from '../../lib/errors';
import { readStored, writeStored } from '../../lib/storage';
import { alertStyles, toneStyle } from '../../theme/tone';
import { useSettingsSchema } from './queries';
import { warnAboutRoots } from './rootFolders';
import { SchemaForm } from './SchemaForm';
import { getAt, placeErrors, restartPaths, sameValue, toPayload, validate, visiblePaths, type JsonSchema, type Values } from './schema';
import classes from './settings.module.css';
import { TestResult } from './TestResult';
import type { TabExtension, TabExtensionProps } from './extension';
import type { CheckResult, SectionSchema } from './types';

/** Tab extensions: `tabs/<tab>.tsx` exporting `Before`, `After` or `Replace` (03-ui.md §7.6). */
export const tabExtensions: Record<string, TabExtension> = Object.fromEntries(
  Object.entries(import.meta.glob<TabExtension>('./tabs/*.tsx', { eager: true })).map(([file, mod]) => [
    file.slice(file.lastIndexOf('/') + 1, -'.tsx'.length),
    mod,
  ]),
);

/** Sections with a tester behind `POST /settings/{section}/test` (03-ui.md §7.5). */
export const TESTABLE = new Set(['transcription', 'translation']);
export const SHOW_ADVANCED_KEY = 'parlarr.settings.showAdvanced';
export const RESTART_BANNER = 'restart-required';

interface Draft {
  /** Server copy the edits started from; differs from the cache when another session saved. */
  base: Values;
  values: Values;
}

const omit = <T,>(record: Record<string, T>, key: string): Record<string, T> =>
  Object.fromEntries(Object.entries(record).filter(([name]) => name !== key));

const rootOf = (section: SectionSchema) => section.schema as JsonSchema;

/**
 * One Settings tab (03-ui.md §5.11, §7): every section whose `x-tab` is the tab, rendered from the
 * schema, with Save (also Ctrl/Cmd+S), Discard, Test, "Show advanced", the unsaved-change guard
 * and the tab's extensions.
 */
export function SettingsTab({ tab }: { tab: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const mobile = useMediaQuery('(max-width: 48em)');
  const { hash } = useLocation();
  const schema = useSettingsSchema();
  const sections = (schema.data?.sections ?? [])
    .filter((section) => section.tab === tab)
    .sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
  const queries = useQueries({
    queries: sections.map((section) => ({
      queryKey: keys.settings(section.name),
      queryFn: ({ signal }: { signal: AbortSignal }) => api.get<Values>(`/settings/${section.name}`, undefined, signal),
    })),
  });
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [errors, setErrors] = useState<Record<string, Record<string, string>>>({});
  const [tests, setTests] = useState<Record<string, CheckResult | undefined>>({});
  const [showAdvanced, setShowAdvanced] = useState(() => readStored(SHOW_ADVANCED_KEY, false));
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [focusErrors, setFocusErrors] = useState(0);
  const container = useRef<HTMLDivElement>(null);
  const extension = tabExtensions[tab] ?? {};

  const saved: Record<string, Values> = {};
  const values: Record<string, Values> = {};
  sections.forEach((section, i) => {
    const data = queries[i]?.data;
    if (!data) return;
    saved[section.name] = data;
    values[section.name] = drafts[section.name]?.values ?? data;
  });
  const dirtySections = sections.map((s) => s.name).filter((name) => drafts[name]);
  const dirty = dirtySections.length > 0;
  const testable = sections.map((s) => s.name).filter((name) => TESTABLE.has(name) && values[name]);
  const loaded = sections.length > 0 && sections.every((s) => saved[s.name]);

  const setValue = (section: string, next: Values, path?: string) => {
    setDrafts((current) => {
      const base = current[section]?.base ?? saved[section];
      return sameValue(next, base) ? omit(current, section) : { ...current, [section]: { base, values: next } };
    });
    if (path !== undefined) {
      setErrors((current) => {
        const section_ = current[section];
        if (!section_) return current;
        const kept = Object.fromEntries(Object.entries(section_).filter(([key]) => key !== path && !key.startsWith(`${path}.`)));
        return { ...current, [section]: kept };
      });
    }
  };

  const discard = () => {
    setDrafts({});
    setErrors({});
  };

  const save = async () => {
    if (!dirty || saving) return;
    const invalid: Record<string, Record<string, string>> = {};
    for (const section of sections.filter((s) => drafts[s.name])) {
      const found = validate(rootOf(section), values[section.name], showAdvanced, t);
      if (Object.keys(found).length) invalid[section.name] = found;
    }
    setErrors(invalid);
    if (Object.keys(invalid).length) {
      setFocusErrors((n) => n + 1);
      return;
    }
    setSaving(true);
    const failed: Record<string, Record<string, string>> = {};
    let anyFailed = false;
    let restart = false;
    for (const section of sections.filter((s) => drafts[s.name])) {
      const root = rootOf(section);
      try {
        const result = await api.put<Values>(`/settings/${section.name}`, toPayload(root, root, values[section.name]));
        restart ||= restartPaths(root).some((path) => !sameValue(getAt(saved[section.name], path), getAt(result, path)));
        queryClient.setQueryData(keys.settings(section.name), result);
        setDrafts((current) => omit(current, section.name));
        // The instance name is shown in the page title (initialize.json).
        if (section.name === 'general') void queryClient.invalidateQueries({ queryKey: keys.initialize() });
        if (section.name === 'media_management') void warnAboutRoots(result, t);
      } catch (error) {
        anyFailed = true;
        const fields = fieldErrors(error);
        if (Object.keys(fields).length) failed[section.name] = fields;
        else {
          notifications.show({
            color: 'red',
            title: t('settings:save.failed', { section: t(`settings:${section.name}.title`, { defaultValue: section.title }) }),
            message: errorMessage(error, t),
            autoClose: error instanceof ApiError && error.status >= 500 ? false : 4000,
          });
        }
      }
    }
    setSaving(false);
    setErrors(failed);
    if (Object.keys(failed).length) setFocusErrors((n) => n + 1);
    // "Saved" only when every dirty section saved; a failed one keeps its draft and its own toast.
    if (!anyFailed) notifications.show({ color: 'teal', message: t('settings:save.saved') });
    if (restart) bannerStore.show({ id: RESTART_BANNER, tone: 'warning', message: t('settings:restart.message'), actions: <RestartAction /> });
  };

  const runTest = async () => {
    setTesting(true);
    for (const name of testable) {
      const root = rootOf(sections.find((s) => s.name === name) as SectionSchema);
      try {
        const result = await api.post<CheckResult>(`/settings/${name}/test`, toPayload(root, root, values[name]));
        setTests((current) => ({ ...current, [name]: result }));
      } catch (error) {
        const fields = fieldErrors(error);
        if (Object.keys(fields).length) {
          setErrors((current) => ({ ...current, [name]: fields }));
          setFocusErrors((n) => n + 1);
        }
        setTests((current) => ({ ...current, [name]: { ok: false, message: errorMessage(error, t), details: {} } }));
      }
    }
    setTesting(false);
  };

  useHotkeys([['mod+S', () => void save()]], []);

  const blocker = useBlocker(({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname);
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  useEffect(() => {
    if (!focusErrors) return;
    const target =
      container.current?.querySelector<HTMLElement>('[aria-invalid="true"]') ?? container.current?.querySelector<HTMLElement>('[data-section-alert]');
    target?.focus();
    target?.scrollIntoView?.({ block: 'center' });
  }, [focusErrors]);

  useEffect(() => {
    if (loaded && hash) document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView({ block: 'start' });
  }, [loaded, hash]);

  const extensionProps: TabExtensionProps = { values, saved, tests, showAdvanced };
  const actions: ToolbarAction[] = extension.Replace
    ? []
    : [
        { key: 'save', label: t('settings:toolbar.save'), icon: IconDeviceFloppy, onClick: () => void save(), loading: saving, disabled: !dirty, primary: dirty },
        { key: 'discard', label: t('settings:toolbar.discard'), icon: IconArrowBackUp, onClick: discard, disabled: !dirty || saving },
        ...(testable.length
          ? [{ key: 'test', label: t('settings:toolbar.test'), icon: IconPlugConnected, onClick: () => void runTest(), loading: testing, disabled: saving }]
          : []),
      ];

  const toolbar = (
    <PageToolbar actions={actions} refreshing={queries.some((q) => q.isFetching && !q.isPending)}>
      {dirty && (
        <Badge variant="light" radius="sm" size={mobile ? 'xs' : 'sm'} role="status" aria-label={t('settings:toolbar.unsaved')} style={toneStyle('warning')}>
          {t(mobile ? 'settings:toolbar.unsavedShort' : 'settings:toolbar.unsaved')}
        </Badge>
      )}
      <Switch
        size="sm"
        label={t(mobile ? 'settings:toolbar.advancedShort' : 'settings:toolbar.showAdvanced')}
        checked={showAdvanced}
        onChange={(event) => {
          const next = event.currentTarget.checked;
          setShowAdvanced(next);
          writeStored(SHOW_ADVANCED_KEY, next);
        }}
      />
    </PageToolbar>
  );

  let body: ReactNode;
  // A replacing extension (Connect) does not use the settings schema.
  if (extension.Replace) body = <extension.Replace {...extensionProps} />;
  else if (schema.isPending) body = <FormSkeleton />;
  else if (schema.isError) body = <ErrorState error={schema.error} onRetry={() => void schema.refetch()} />;
  else if (sections.length === 0) {
    // Extensions that need section values render nothing here; the empty state is always shown.
    body = (
      <>
        {extension.Before && <extension.Before {...extensionProps} />}
        <EmptyState icon={IconSettingsOff} title={t('settings:empty.title')} description={t('settings:empty.description')} />
        {extension.After && <extension.After {...extensionProps} />}
      </>
    );
  } else {
    body = (
      <>
        {extension.Before && <extension.Before {...extensionProps} />}
        {sections.map((section, i) => {
          const query = queries[i];
          const name = section.name;
          const draft = drafts[name];
          const conflict = !!draft && !!saved[name] && !sameValue(draft.base, saved[name]);
          const title = t(`settings:${name}.title`, { defaultValue: section.title });
          const placement = values[name]
            ? placeErrors(errors[name] ?? {}, visiblePaths(rootOf(section), values[name], showAdvanced))
            : { placed: {}, unplaced: [] };
          return (
            <section key={name} id={name} className={classes.section} aria-label={title} data-section={name}>
              {/* No second heading that repeats the page title (General on the General tab). */}
              {sections.length > 1 && title !== t(`settings:tabs.${tab}`) && (
                <h2 className={classes.sectionTitle}>{title}</h2>
              )}
              {query?.isPending && <FormSkeleton rows={4} />}
              {query?.isError && <ErrorState error={query.error} onRetry={() => void query.refetch()} section />}
              {conflict && (
                <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')} mb="md" title={t('settings:conflict.title')}>
                  <Text size="sm">{t('settings:conflict.message')}</Text>
                  <Group gap="xs" mt="xs">
                    <Button size="xs" variant="default" onClick={() => setDrafts((current) => omit(current, name))}>
                      {t('settings:conflict.reload')}
                    </Button>
                    <Button
                      size="xs"
                      variant="subtle"
                      onClick={() =>
                        setDrafts((current) =>
                          sameValue(draft.values, saved[name]) ? omit(current, name) : { ...current, [name]: { base: saved[name], values: draft.values } },
                        )
                      }
                    >
                      {t('settings:conflict.keep')}
                    </Button>
                  </Group>
                </Alert>
              )}
              {placement.unplaced.length > 0 && (
                <Alert
                  variant="light"
                  icon={<IconAlertTriangle size={18} />}
                  styles={alertStyles('danger')}
                  mb="md"
                  title={t('settings:errors.title')}
                  role="alert"
                  tabIndex={-1}
                  data-section-alert
                >
                  <Stack gap={2}>
                    {placement.unplaced.map((message) => (
                      <Text key={message} size="sm">
                        {message}
                      </Text>
                    ))}
                  </Stack>
                </Alert>
              )}
              {tests[name] && <TestResult result={tests[name]} />}
              {values[name] && (
                <SchemaForm
                  schema={rootOf(section)}
                  value={values[name]}
                  onChange={(next, path) => setValue(name, next, path)}
                  errors={placement.placed}
                  showAdvanced={showAdvanced}
                  prefix={`settings:${name}`}
                  idPrefix={`settings-${name}`}
                  title={title}
                  disabled={saving}
                />
              )}
            </section>
          );
        })}
        {extension.After && <extension.After {...extensionProps} />}
      </>
    );
  }

  return (
    <Page pageId={`settings-${tab.replace(/_/g, '-')}`} title={t(`settings:tabs.${tab}`)} toolbar={toolbar}>
      <div ref={container}>{body}</div>
      <ConfirmModal
        opened={blocker.state === 'blocked'}
        title={t('settings:guard.title')}
        message={t('settings:guard.message')}
        confirmLabel={t('settings:guard.discard')}
        danger
        onConfirm={() => blocker.proceed?.()}
        onClose={() => blocker.reset?.()}
      />
    </Page>
  );
}

/** Label + input shaped placeholders while a section loads (03-ui.md §4.1). */
function FormSkeleton({ rows = 6 }: { rows?: number }) {
  const { t } = useTranslation();
  return (
    <Stack gap="sm" maw={880} data-loading aria-busy="true" role="status" aria-label={t('common:states.loading')}>
      {Array.from({ length: rows }, (_, i) => (
        <Group key={i} gap="lg" wrap="nowrap">
          <Skeleton h={14} w={160} visibleFrom="sm" />
          <Skeleton h={34} maw={i % 3 === 0 ? 220 : 480} style={{ flex: 1 }} />
        </Group>
      ))}
    </Stack>
  );
}

/** Restart button of the "Restart required" banner (`POST /system/restart`, 03-ui.md §3.6). */
function RestartAction() {
  const { t } = useTranslation();
  const restart = useMutation({
    mutationFn: () => api.post<unknown>('/system/restart'),
    onSuccess: () => bannerStore.hide(RESTART_BANNER),
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error, t) }),
  });
  return (
    <Button size="compact-sm" variant="default" loading={restart.isPending} onClick={() => restart.mutate()}>
      {t('settings:restart.action')}
    </Button>
  );
}
