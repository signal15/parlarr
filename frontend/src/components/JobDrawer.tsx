import { Alert, Anchor, Badge, Button, Code, Drawer, Group, SegmentedControl, Stack, Text, Title } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconAlertTriangle, IconFileText, IconPlayerPause } from '@tabler/icons-react';
import { Fragment, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { ACTION_ICONS, useJobActions } from '../features/activity/actions';
import { PRICE_TABLE } from '../features/activity/budgetBanner';
import { Cost } from '../features/activity/CostsPage';
import { availableActions, durationMs, isActive, PRIORITY_LEVELS, useJob, useLedger, type JobDetail, type LedgerEntry, type StageResource } from '../features/activity/data';
import { errorLabel, formatCount, priorityLabel, stageLabel } from '../features/activity/ui';
import classes from '../features/activity/activity.module.css';
import { formatDuration, formatUsd } from '../lib/format';
import { useJobParam } from '../lib/jobParam';
import { alertStyles } from '../theme/tone';
import { DataTable, type Column } from './DataTable';
import { ErrorState } from './ErrorState';
import { LanguageBadge } from './LanguageBadge';
import { LoadingState } from './LoadingState';
import { ProgressCell } from './ProgressCell';
import { RelativeTime } from './RelativeTime';
import { StatusBadge } from './StatusBadge';

function Facts({ items }: { items: [label: string, value: ReactNode][] }) {
  return (
    <dl className={classes.facts}>
      {items.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value ?? '—'}</dd>
        </div>
      ))}
    </dl>
  );
}

/** One stage: status, own progress bar, message, batch counter, duration, attempt, error (03-ui.md §4.4). */
function StageRow({ stage, batches }: { stage: StageResource; batches?: { total: number; completed: number; failed: number } }) {
  const { t } = useTranslation();
  const label = stageLabel(t, stage.stage);
  const ms = durationMs(stage);
  const meta = [
    batches ? t(batches.failed ? 'activity:drawer.batchFailed' : 'activity:drawer.batch', { done: batches.completed, total: batches.total, failed: batches.failed }) : null,
    ms === null ? null : formatDuration(ms),
    stage.attempt > 1 ? t('activity:drawer.stageAttempt', { attempt: stage.attempt }) : null,
  ].filter(Boolean);
  return (
    <Stack gap={4} className={classes.stage} data-testid={`stage-${stage.stage}`}>
      <Group justify="space-between" gap="xs" wrap="nowrap">
        <Text size="sm" fw={600}>
          {label}
        </Text>
        <Group gap="xs" wrap="nowrap">
          {meta.length > 0 && (
            <Text size="xs" c="var(--parlarr-text-dimmed)" ta="right">
              {meta.join(' · ')}
            </Text>
          )}
          <StatusBadge domain="stageStatus" value={stage.status} />
        </Group>
      </Group>
      {(stage.status === 'running' || (stage.progress > 0 && stage.progress < 1)) && (
        <ProgressCell
          value={stage.progress}
          label={label}
          running={stage.status === 'running'}
          tone={stage.status === 'failed' ? 'danger' : 'accent'}
        />
      )}
      {stage.message && (
        <Text size="xs" c="var(--parlarr-text-secondary)">
          {stage.message}
        </Text>
      )}
      {stage.status === 'failed' && stage.error && (
        <Code block style={{ color: 'var(--parlarr-danger)', whiteSpace: 'pre-wrap' }}>
          {stage.error}
        </Code>
      )}
    </Stack>
  );
}

interface GenerateResult {
  sourceKind?: string;
  cueSetId?: number;
  cueCount?: number;
  flaggedCount?: number;
  outputs?: string[];
}

function ResultSection({ job }: { job: JobDetail }) {
  const { t } = useTranslation();
  if (!job.result) return null;
  if (job.type !== 'generate')
    return (
      <details className={classes.payload}>
        <summary>{t('activity:drawer.result')}</summary>
        <Code block mt="xs">
          {JSON.stringify(job.result, null, 2)}
        </Code>
      </details>
    );
  const result = job.result as GenerateResult;
  const titleLink = job.payload.titleKind === 'movie' && typeof job.payload.titleId === 'number' ? `/movies/${job.payload.titleId}` : null;
  return (
    <Stack gap="xs">
      <Title order={3}>{t('activity:drawer.result')}</Title>
      <Facts
        items={[
          [t('activity:drawer.sourceKind'), result.sourceKind ? t(`enums:sourceKind.${result.sourceKind}`, { defaultValue: result.sourceKind }) : null],
          [t('activity:drawer.cues'), result.cueCount === undefined ? null : formatCount(result.cueCount)],
          [t('activity:drawer.flagged'), result.flaggedCount === undefined ? null : formatCount(result.flaggedCount)],
        ]}
      />
      {result.outputs?.map((path) => (
        <Text key={path} className={classes.mono}>
          {path}
        </Text>
      ))}
      <Group gap="md">
        {titleLink && (
          <Anchor component={Link} to={titleLink} size="sm">
            {t('activity:drawer.openTitle')}
          </Anchor>
        )}
        {result.cueSetId !== undefined && (
          <Anchor component={Link} to={`/cuesets/${result.cueSetId}/review`} size="sm">
            {t('activity:drawer.reviewCues')}
          </Anchor>
        )}
      </Group>
    </Stack>
  );
}

function JobBody({ job, onRemoved }: { job: JobDetail; onRemoved: () => void }) {
  const { t } = useTranslation();
  const actions = useJobActions(onRemoved);
  const ledger = useLedger({ jobId: job.id, pageSize: 100 });
  const tokens = t('activity:drawer.tokensValue', {
    input: formatCount(job.inputTokens),
    output: formatCount(job.outputTokens),
    cached: formatCount(job.cachedTokens),
  });
  const ms = durationMs(job);
  const totalTokens = job.inputTokens + job.outputTokens;
  // Compact header line (03-ui.md §4.4); the full list stays further down.
  const headerFacts: ReactNode[] = [
    t('activity:drawer.factsAttempt', { attempt: job.attempt, max: job.maxAttempts }),
    job.startedAt && (
      <>
        {t('activity:drawer.started')} <RelativeTime value={job.startedAt} />
      </>
    ),
    formatUsd(job.costUsd),
    t('activity:drawer.factsTokens', { count: totalTokens, tokens: formatCount(totalTokens) }),
  ].filter(Boolean);
  const pauseReason = job.pauseReason ?? 'user';
  const priceUnknown = pauseReason === 'price_unknown';

  const ledgerColumns: Column<LedgerEntry>[] = [
    { key: 'task', header: t('activity:columns.task'), primary: true, render: (e) => t(`activity:ledger.task.${e.task}`, { defaultValue: e.task }) },
    { key: 'model', header: t('activity:columns.providerModel'), render: (e) => `${t(`enums:provider.${e.provider}`, { defaultValue: e.provider })} / ${e.model}` },
    { key: 'tokens', header: t('activity:columns.tokens'), render: (e) => `${formatCount(e.inputTokens)} / ${formatCount(e.outputTokens)}` },
    { key: 'audio', header: t('activity:columns.audio'), render: (e) => (e.audioMs ? formatDuration(e.audioMs) : '—') },
    { key: 'cost', header: t('activity:columns.cost'), render: (e) => <Cost value={e.costUsd} /> },
  ];

  return (
    <Stack gap="lg">
      <Group gap="xs" wrap="wrap">
        <StatusBadge domain="jobStatus" value={job.status} />
        <Badge size="sm" radius="sm" variant="default" tt="none" fw={500}>
          {t(`enums:jobType.${job.type}`, { defaultValue: job.type })}
        </Badge>
        {job.language && <LanguageBadge code={job.language} />}
      </Group>
      <Text size="sm" c="var(--parlarr-text-secondary)" mt={-8} data-testid="job-facts">
        {headerFacts.map((fact, i) => (
          <Fragment key={i}>
            {i > 0 && ' · '}
            {fact}
          </Fragment>
        ))}
      </Text>

      {job.status === 'paused' && (
        <Alert variant="light" icon={<IconPlayerPause size={18} />} styles={alertStyles('warning')} title={t('activity:drawer.pausedTitle')}>
          {priceUnknown && job.progressMessage ? (
            // The worker names the model: "No price for <model> in the price table".
            <Text size="sm">{t('activity:drawer.priceUnknown', { reason: job.progressMessage })}</Text>
          ) : (
            <>
              {pauseReason === 'model_unavailable' && job.errorMessage && (
                <Text size="sm" mb={4} style={{ overflowWrap: 'anywhere' }}>
                  {job.errorMessage}
                </Text>
              )}
              <Text size="sm">{t(`activity:drawer.pausedBecause.${pauseReason}`, { defaultValue: t(`enums:pauseReason.${pauseReason}`, { defaultValue: pauseReason }) })}</Text>
            </>
          )}
          {priceUnknown && (
            <Anchor component={Link} to={PRICE_TABLE} size="sm" fw={500} underline="always" c="var(--parlarr-text)">
              {t('activity:drawer.openPriceTable')}
            </Anchor>
          )}
          {pauseReason === 'model_unavailable' && (
            <Button component={Link} to="/settings/translation" size="xs" mt="sm">
              {t('activity:drawer.openTranslationSettings')}
            </Button>
          )}
        </Alert>
      )}

      {job.status === 'failed' && (job.errorCode || job.errorMessage) && (
        <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('danger')} title={job.errorCode ? errorLabel(t, job.errorCode) : t('activity:drawer.failedTitle')}>
          {job.errorCode && <Code>{job.errorCode}</Code>}
          {job.errorMessage && (
            <Text size="sm" mt={4} style={{ overflowWrap: 'anywhere' }}>
              {job.errorMessage}
            </Text>
          )}
        </Alert>
      )}

      <Group gap="xs" wrap="wrap">
        {availableActions(job).map((action) => {
          const Icon = ACTION_ICONS[action];
          return (
            <Button
              key={action}
              size="xs"
              variant={action === 'resumeOverride' ? 'filled' : 'default'}
              color={action === 'remove' || action === 'cancel' ? 'red' : undefined}
              leftSection={<Icon size={14} />}
              loading={actions.busy?.action === action}
              onClick={() => actions.run({ action, job })}
            >
              {t(`activity:actions.${action}`)}
            </Button>
          );
        })}
      </Group>

      {isActive(job.status) && (
        <Group gap="sm" wrap="wrap">
          <Text size="sm" fw={600} id="job-priority">
            {t('activity:columns.priority')}
          </Text>
          <SegmentedControl
            size="xs"
            aria-labelledby="job-priority"
            value={String(job.priority)}
            onChange={(value) => actions.run({ action: 'priority', job, priority: Number(value) })}
            data={[...PRIORITY_LEVELS].reverse().map((p) => ({ value: String(p), label: priorityLabel(t, p) }))}
          />
        </Group>
      )}

      {job.stages.length > 0 && (
        <Stack gap={0}>
          <Title order={3} mb="xs">
            {t('activity:drawer.stages')}
          </Title>
          {job.stages.map((stage) => (
            <StageRow key={stage.stage} stage={stage} batches={job.batches[stage.stage]} />
          ))}
        </Stack>
      )}

      {job.warnings.length > 0 && (
        <Stack gap="xs">
          <Title order={3}>{t('activity:drawer.warnings')}</Title>
          {job.warnings.map((w, i) => (
            <Alert key={i} variant="light" styles={alertStyles('warning')} px="sm" py={6}>
              <Text size="sm">
                {w.stage ? `${stageLabel(t, String(w.stage))}: ` : ''}
                {String(w.message ?? w.code ?? '')}
              </Text>
            </Alert>
          ))}
        </Stack>
      )}

      <ResultSection job={job} />

      <Facts
        items={[
          [t('activity:columns.requestedBy'), t(`enums:requestedBy.${job.requestedBy}`, { defaultValue: job.requestedBy })],
          [t('activity:columns.attempts'), t('activity:attemptOf', { attempt: job.attempt, max: job.maxAttempts })],
          [t('activity:columns.added'), <RelativeTime value={job.createdAt} />],
          [t('activity:drawer.started'), job.startedAt ? <RelativeTime value={job.startedAt} /> : null],
          [t('activity:columns.finished'), job.finishedAt ? <RelativeTime value={job.finishedAt} /> : null],
          [t('activity:columns.duration'), ms === null ? null : formatDuration(ms)],
          [t('activity:columns.cost'), formatUsd(job.costUsd)],
          [t('activity:columns.tokens'), tokens],
          [t('activity:drawer.file'), job.videoPath ? <span className={classes.mono}>{job.videoPath}</span> : null],
        ]}
      />

      {(ledger.data?.records.length ?? 0) > 0 && (
        <Stack gap="xs">
          <Title order={3}>{t('activity:drawer.ledger')}</Title>
          <DataTable caption={t('activity:drawer.ledger')} columns={ledgerColumns} rows={ledger.data?.records} rowKey={(e) => e.id} />
          {ledger.data && ledger.data.totalRecords > ledger.data.records.length && (
            <Text size="xs" c="var(--parlarr-text-secondary)">
              {t('activity:drawer.ledgerTruncated', { shown: ledger.data.records.length, total: ledger.data.totalRecords })}
            </Text>
          )}
        </Stack>
      )}

      <details className={classes.payload}>
        <summary>{t('activity:drawer.payload')}</summary>
        <Code block mt="xs">
          {JSON.stringify(job.payload, null, 2)}
        </Code>
      </details>

      <Anchor component={Link} to={`/system/logs?jobId=${job.id}`} size="sm">
        <Group gap={4} component="span" display="inline-flex">
          <IconFileText size={14} aria-hidden />
          {t('activity:drawer.viewLogs')}
        </Group>
      </Anchor>
      {actions.modal}
    </Stack>
  );
}

/**
 * Job details for `?job=<id>` on any page (03-ui.md §4.4, D-U4): right-side drawer, 560 px, full
 * screen below `sm`; live through the cache patches of `features/activity/events.ts`; closing
 * removes the parameter.
 */
export function JobDrawer() {
  const { t } = useTranslation();
  const [jobId, setJobId] = useJobParam();
  const mobile = useMediaQuery('(max-width: 48em)');
  const job = useJob(jobId);
  return (
    <Drawer
      opened={jobId !== null}
      onClose={() => setJobId(null)}
      position="right"
      size={mobile ? '100%' : 560}
      title={job.data?.title ?? (jobId === null ? null : t('shell:job.title', { id: jobId }))}
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
      styles={{ title: { fontSize: 'var(--mantine-font-size-lg)', fontWeight: 600, overflowWrap: 'anywhere' } }}
    >
      {job.error ? (
        <ErrorState error={job.error} onRetry={() => void job.refetch()} section />
      ) : job.data ? (
        <JobBody job={job.data} onRemoved={() => setJobId(null)} />
      ) : (
        jobId !== null && <LoadingState variant="detail" />
      )}
    </Drawer>
  );
}
