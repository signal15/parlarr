import { Alert, Button, Group, Loader, Modal, SegmentedControl, Stack, Text } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconAlertTriangle, IconInfoCircle } from '@tabler/icons-react';
import { useMutation } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../../api/client';
import { formatDuration, formatUsd } from '../../lib/format';
import { alertStyles } from '../../theme/tone';
import { useCostSummary } from '../activity/data';
import { PRIORITIES, type EstimateResponse, type GenerateResponse, type PriorityName, type Recommendation } from './data';
import classes from './recommendations.module.css';

interface GenerateConfirmProps {
  items: Recommendation[];
  onClose: () => void;
  onDone: (result: GenerateResponse) => void;
}

/** Ids per kind, as `POST /estimate` and `POST /library/generate` take them. */
function ids(items: Recommendation[]) {
  return {
    movieIds: items.filter((r) => r.titleKind === 'movie').map((r) => r.titleId),
    seriesIds: items.filter((r) => r.titleKind === 'series').map((r) => r.titleId),
  };
}

/**
 * Bulk Generate from Recommendations (03-ui.md §5.7): item count, the estimate total from
 * `POST /estimate`, priority; each title keeps the language it was recommended for, the layout
 * comes from Settings. One `POST /library/generate` per language.
 */
export function GenerateConfirm({ items, onClose, onDone }: GenerateConfirmProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const [priority, setPriority] = useState<PriorityName>('normal');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const body = { ...ids(items), onlyMissing: true };
  // A POST that changes nothing: run once when the dialog opens (not cached, the dialog is short-lived).
  const estimate = useMutation({ mutationFn: () => api.post<EstimateResponse>('/estimate', body) });
  const { mutate } = estimate;
  useEffect(() => mutate(), [mutate]);
  const costs = useCostSummary();
  const limit = costs.data?.jobLimitUsd ?? null;
  const unavailable = estimate.error instanceof ApiError && estimate.error.status === 404;
  const aboveLimit = limit !== null && (estimate.data?.items ?? []).some((i) => (i.estimate.costUsd ?? 0) > limit);

  const submit = async () => {
    setBusy(true);
    setError(null);
    const byLanguage = new Map<string, Recommendation[]>();
    for (const item of items) byLanguage.set(item.language, [...(byLanguage.get(item.language) ?? []), item]);
    const result: GenerateResponse = { jobs: [], skipped: [] };
    try {
      for (const [language, group] of byLanguage) {
        const part = await api.post<GenerateResponse>('/library/generate', { ...ids(group), language, priority: PRIORITIES[priority] });
        result.jobs.push(...part.jobs);
        result.skipped.push(...part.skipped);
      }
      onDone(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      opened
      onClose={onClose}
      title={t('recommendations:confirm.title', { count: items.length })}
      centered
      fullScreen={mobile}
      radius="lg"
      closeButtonProps={{ 'aria-label': t('common:actions.close') }}
    >
      <Stack gap="md">
        <dl className={classes.facts}>
          <div>
            <dt>{t('recommendations:confirm.cost')}</dt>
            <dd>
              {estimate.isPending || estimate.isIdle ? (
                <Group gap={6}>
                  <Loader size={14} />
                  <Text size="sm">{t('common:states.estimating')}</Text>
                </Group>
              ) : estimate.data ? (
                <Text className={classes.amount} c={estimate.data.totalCostUsd === null ? 'var(--parlarr-warning)' : undefined}>
                  {estimate.data.totalCostUsd === null ? t('recommendations:estimate.unknownPrice') : formatUsd(estimate.data.totalCostUsd)}
                </Text>
              ) : (
                <Text size="sm" c="var(--parlarr-text-secondary)">
                  {t('recommendations:confirm.estimateUnavailable')}
                </Text>
              )}
            </dd>
          </div>
          {costs.data && (costs.data.dailyLimitUsd !== null || costs.data.monthlyLimitUsd !== null) && (
            <div>
              <dt>{t('recommendations:confirm.budget')}</dt>
              <dd>
                {[
                  costs.data.dailyLimitUsd !== null
                    ? t('recommendations:confirm.budgetToday', { left: formatUsd(Math.max(0, costs.data.dailyLimitUsd - costs.data.todayUsd)) })
                    : null,
                  costs.data.monthlyLimitUsd !== null
                    ? t('recommendations:confirm.budgetMonth', { left: formatUsd(Math.max(0, costs.data.monthlyLimitUsd - costs.data.monthUsd)) })
                    : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </dd>
            </div>
          )}
          {estimate.data && (
            <div>
              <dt>{t('recommendations:confirm.time')}</dt>
              <dd>
                {t('recommendations:estimate.time', { duration: formatDuration(estimate.data.totalSeconds * 1000) })}
                {' · '}
                {t('recommendations:confirm.files', { count: estimate.data.items.length })}
              </dd>
            </div>
          )}
        </dl>
        {estimate.isError && !unavailable && (
          <Text size="sm" c="var(--parlarr-text-secondary)">
            {t('recommendations:confirm.estimateUnavailable')}
          </Text>
        )}
        {estimate.data?.totalCostUsd === null && (
          <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')}>
            {t('recommendations:confirm.unknownPrice')}
          </Alert>
        )}
        {aboveLimit && limit !== null && (
          <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')}>
            {t('recommendations:confirm.aboveLimit', { limit: formatUsd(limit) })}
          </Alert>
        )}
        <Stack gap={4}>
          <Text size="sm" fw={500} id="generate-priority">
            {t('recommendations:confirm.priority')}
          </Text>
          <SegmentedControl
            aria-labelledby="generate-priority"
            value={priority}
            onChange={(value) => setPriority(value as PriorityName)}
            data={(['high', 'normal', 'low'] as const).map((value) => ({ value, label: t(`recommendations:confirm.priorities.${value}`) }))}
          />
        </Stack>
        <Alert variant="light" icon={<IconInfoCircle size={18} />} styles={alertStyles('info')}>
          {t('recommendations:confirm.note')}
        </Alert>
        {error && (
          <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('danger')} role="alert">
            {error}
          </Alert>
        )}
        <Group justify="flex-end" gap="sm">
          <Button variant="default" onClick={onClose} disabled={busy}>
            {t('common:actions.cancel')}
          </Button>
          <Button onClick={() => void submit()} loading={busy} data-autofocus>
            {t('recommendations:confirm.submit')}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
