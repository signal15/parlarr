import { Checkbox, Skeleton, Stack, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useBlocker } from 'react-router';
import { api, loadSession } from '../../api/client';
import { keys } from '../../api/keys';
import type { SetupStatus } from '../../api/shell-types';
import { ConfirmModal } from '../../components/ConfirmModal';
import { CopyField } from '../../components/CopyField';
import { ErrorState } from '../../components/ErrorState';
import { errorMessage } from '../../lib/errors';
import { formatUsd } from '../../lib/format';
import { hostOf } from '../settings/privacy';
import { useLanguages } from '../settings/queries';
import { getAt, type Values } from '../settings/schema';
import type { ConnectionResource, LanguageResource, WebhookInfo } from '../settings/types';
import { StepError, StepHeader, WizardFooter, type StepProps } from './frame';
import { useLibraryConnections } from './LibraryStep';
import { SectionForm, useSections } from './sections';
import classes from './setup.module.css';
import { clearProgress, readProgress, type StepId } from './steps';

const SECTIONS = ['languages', 'media_management', 'transcription', 'translation', 'budgets'] as const;
/** The anonymous usage switch and its "What is sent" list, as in Settings → General (brief D22). */
const USAGE = [{ name: 'general', fields: ['anonymousUsage'] }];

/** The `apikey=` value of a webhook URL masked until revealed, as Settings → Connect shows it. */
export const maskApiKey = (url: string): string => url.replace(/(apikey=)[^&\s'"]+/gi, (_, name: string) => `${name}${'•'.repeat(12)}`);

/**
 * Step `finish`: what is configured (skipped steps say where to finish them), the API key and the
 * webhook URLs to paste into Sonarr/Radarr, "Start a library sync now", "Send anonymous usage
 * data" (saved with `PUT /settings/general` only when changed), then `POST /setup/complete` (and
 * `POST /library/sync`) and the library.
 */
export function FinishStep({ step, onBack }: StepProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const session = useQuery({ queryKey: keys.initialize(), queryFn: loadSession, staleTime: Infinity, retry: false });
  const connections = useLibraryConnections();
  const languages = useLanguages();
  const usage = useSections(USAGE);
  // Back and the stepper ask before dropping a changed usage switch, so "off" is never lost silently.
  const blocker = useBlocker(({ currentLocation, nextLocation }) => usage.dirty && currentLocation.pathname !== nextLocation.pathname);
  const sections = useQueries({
    queries: SECTIONS.map((name) => ({
      queryKey: keys.settings(name),
      queryFn: ({ signal }: { signal: AbortSignal }) => api.get<Values>(`/settings/${name}`, undefined, signal),
    })),
  });
  const values = Object.fromEntries(SECTIONS.map((name, i) => [name, sections[i].data])) as Record<(typeof SECTIONS)[number], Values | undefined>;
  const [sync, setSync] = useState<boolean | null>(null);
  const [finishing, setFinishing] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const hasConnections = (connections.data?.length ?? 0) > 0;
  const startSync = hasConnections && (sync ?? true);

  const finish = async (event: FormEvent) => {
    event.preventDefault();
    if (finishing) return;
    setFinishing(true);
    setFailure(null);
    if (usage.dirty) {
      const saved = await usage.save();
      if (!saved.ok) {
        setFinishing(false);
        setFailure(saved.message ?? null);
        return;
      }
    }
    let status: SetupStatus;
    try {
      status = await api.post<SetupStatus>('/setup/complete');
    } catch (error) {
      setFinishing(false);
      setFailure(errorMessage(error, t));
      return;
    }
    if (startSync) {
      try {
        await api.post<unknown>('/library/sync', {});
      } catch (error) {
        // Setup is complete either way; the sync can be started from the library.
        notifications.show({ color: 'red', title: t('setup:finish.syncFailed'), message: errorMessage(error, t), closeButtonProps: { 'aria-label': t('common:actions.close') } });
      }
    }
    clearProgress();
    // The wizard sees the completed status and opens the library.
    queryClient.setQueryData(keys.setupStatus(), status);
  };

  const loading = session.isPending || connections.isPending || languages.isPending || sections.some((q) => q.isPending) || (!usage.ready && !usage.error);
  // A summary with missing data would mislead (empty languages, no webhook URLs), so any failure shows the error.
  const failed = [session, connections, languages, ...sections].filter((q) => q.isError);
  const error = failed[0]?.error ?? usage.error;
  const retry = () => {
    failed.forEach((q) => void q.refetch());
    if (usage.error) usage.retry();
  };

  return (
    <form onSubmit={(event) => void finish(event)} noValidate>
      <StepHeader step={step} />
      <StepError message={failure} />
      {error ? (
        <ErrorState error={error} onRetry={retry} section />
      ) : loading ? (
        <Stack gap="sm" data-loading aria-busy="true" role="status" aria-label={t('common:states.loading')}>
          <Skeleton h={120} radius="md" />
          <Skeleton h={36} />
        </Stack>
      ) : (
        <Stack gap="lg">
          <Summary values={values} connections={connections.data ?? []} languages={languages.data ?? []} />
          {session.data && (
            <CopyField label={t('setup:finish.apiKey')} description={t('setup:finish.apiKeyHelp')} value={session.data.apiKey} secret />
          )}
          {connections.data?.map((connection) => <WebhookField key={connection.id} connection={connection} />)}
          <Checkbox
            label={t('setup:finish.sync')}
            description={hasConnections ? t('setup:finish.syncHelp') : t('setup:finish.syncNoConnection')}
            checked={startSync}
            disabled={!hasConnections}
            onChange={(event) => setSync(event.currentTarget.checked)}
          />
          <SectionForm sections={usage} name="general" disabled={finishing} />
        </Stack>
      )}
      {/* Finishing without the summary would skip the default-on library sync, so wait for the data. */}
      <WizardFooter step={step} onBack={onBack} busy={finishing} nextLabel={t('setup:actions.finish')} nextDisabled={loading || !!error} />
      <ConfirmModal
        opened={blocker.state === 'blocked'}
        title={t('settings:guard.title')}
        message={t('setup:guard.message')}
        confirmLabel={t('settings:guard.discard')}
        danger
        onConfirm={() => blocker.proceed?.()}
        onClose={() => blocker.reset?.()}
      />
    </form>
  );
}

interface SummaryProps {
  values: Record<string, Values | undefined>;
  connections: ConnectionResource[];
  languages: LanguageResource[];
}

function Summary({ values, connections, languages }: SummaryProps) {
  const { t } = useTranslation();
  const progress = readProgress();
  const name = (code: unknown) => languages.find((l) => l.code === code)?.name ?? String(code);
  const skipped = (step: StepId) => (progress[step] === 'skipped' ? t('setup:finish.skipped', { tab: t(`setup:steps.${step}.settingsTab`) }) : null);

  const learning = Array.isArray(values.languages?.learningLanguages) ? (values.languages.learningLanguages as { code: string }[]) : [];
  const roots = getAt(values.media_management, 'libraryRoots');
  const rootCount = Array.isArray(roots) ? roots.length : 0;
  const transcription = values.transcription;
  const backend = String(transcription?.backend ?? 'none');
  const remoteUrl = String(getAt(transcription, 'remote.baseUrl') ?? '');
  const translation = values.translation;
  const provider = String(getAt(translation, 'models.translation.provider') ?? 'anthropic');
  const budgets = values.budgets ?? {};
  const limit = (key: string) => (typeof budgets[key] === 'number' ? formatUsd(budgets[key]) : t('setup:finish.noLimit'));

  const rows: [string, string][] = [
    [t('setup:steps.languages.label'), t('setup:finish.languages', { native: name(values.languages?.nativeLanguage), learning: learning.map((l) => name(l.code)).join(', ') || '–' })],
    [
      t('setup:steps.library.label'),
      skipped('library') ??
        t('setup:finish.library', { servers: connections.map((c) => c.name).join(', ') || t('setup:finish.noServers'), count: rootCount }),
    ],
    [
      t('setup:steps.transcription.label'),
      skipped('transcription') ??
        [t(`setup:finish.backends.${backend}`), backend === 'remote' && remoteUrl ? hostOf(remoteUrl) : null, backend !== 'none' ? String(getAt(transcription, `${backend}.model`) ?? '') : null]
          .filter(Boolean)
          .join(' · '),
    ],
    [
      t('setup:steps.translation.label'),
      skipped('translation') ?? `${t(`setup:translation.providers.${provider === 'openai_compatible' ? 'openai_compatible' : 'anthropic'}`)} · ${String(getAt(translation, 'models.translation.model') ?? '')}`,
    ],
    [t('setup:translation.budgets'), t('setup:finish.budgets', { job: limit('jobLimitUsd'), day: limit('dailyLimitUsd'), month: limit('monthlyLimitUsd') })],
  ];

  return (
    <dl className={classes.summary} data-testid="setup-summary">
      {rows.map(([label, value]) => (
        <div key={label} style={{ display: 'contents' }}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Webhook URL of one connection, to paste into Sonarr/Radarr → Settings → Connect. */
function WebhookField({ connection }: { connection: ConnectionResource }) {
  const { t } = useTranslation();
  const info = useQuery({
    queryKey: keys.connectionWebhook(connection.id),
    queryFn: ({ signal }) => api.get<WebhookInfo>(`/connections/${connection.id}/webhook`, undefined, signal),
  });
  if (info.isPending) return <Skeleton h={56} data-loading />;
  if (info.isError) {
    return (
      <Text size="sm" c="var(--parlarr-danger)">
        {errorMessage(info.error, t)}
      </Text>
    );
  }
  return (
    <CopyField
      label={t('setup:finish.webhook', { name: connection.name })}
      description={t('setup:finish.webhookHelp', { kind: t(`connections:kinds.${connection.kind}.title`, { defaultValue: connection.kind }) })}
      value={info.data.url}
      mask={maskApiKey}
    />
  );
}
