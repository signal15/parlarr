import { Button } from '@mantine/core';
import { Link } from 'react-router';
import { bannerStore } from '../../app/banners';
import i18n from '../../i18n';
import { formatUsd } from '../../lib/format';

export interface BudgetCapReached {
  scope: 'job' | 'daily' | 'monthly' | 'price_unknown';
  limitUsd: number | null;
  spentUsd: number;
  estimateUsd: number | null;
  jobId: number | null;
  jobTitle: string | null;
}

export const BUDGET_BANNER_ID = 'budget-cap';

/**
 * Budget cap banner (03-ui.md §3.6): scope, spent of limit, the paused job; "Open queue" and
 * "Budget settings". Dismissible; the next `budget.cap_reached` shows it again.
 */
export function showBudgetBanner(event: BudgetCapReached): void {
  const t = i18n.t.bind(i18n);
  const values = {
    spent: formatUsd(event.spentUsd),
    limit: event.limitUsd === null ? '' : formatUsd(event.limitUsd),
    title: event.jobTitle ?? '',
  };
  const message = [
    t(`activity:budgetBanner.${event.scope}`, { ...values, defaultValue: t('activity:budgetBanner.daily', values) }),
    event.jobTitle ? t('activity:budgetBanner.jobPaused', values) : '',
  ]
    .filter(Boolean)
    .join(' ');
  bannerStore.show({
    id: BUDGET_BANNER_ID,
    tone: 'warning',
    dismissible: true,
    message,
    actions: (
      <>
        <Button component={Link} to="/activity/queue" size="compact-xs" variant="default">
          {t('activity:budgetBanner.openQueue')}
        </Button>
        <Button component={Link} to="/settings/translation#budgets" size="compact-xs" variant="subtle">
          {t('activity:budgetBanner.settings')}
        </Button>
      </>
    ),
  });
}
