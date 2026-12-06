import { Alert, Button, Group, Skeleton, Stack, Text, Title } from '@mantine/core';
import { IconAlertTriangle, IconArrowLeft, IconArrowRight } from '@tabler/icons-react';
import { useEffect, useRef, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { alertStyles } from '../../theme/tone';
import classes from './setup.module.css';
import { SKIPPABLE, STEPS, type Outcome, type StepId } from './steps';

/** Building blocks every wizard step uses (03-ui.md §5.2). */

export interface StepProps {
  step: StepId;
  /** Records the step as saved or skipped and opens the next one. */
  onNext: (outcome?: Outcome) => void;
  /** Opens the previous step; undefined where there is none to go back to. */
  onBack?: () => void;
}

/** Heading of a step: "Step 2 of 6", title and one sentence; takes focus when the step opens. */
export function StepHeader({ step, children }: { step: StepId; children?: ReactNode }) {
  const { t } = useTranslation();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    // The account step focuses its first field instead.
    if (step !== 'account') heading.current?.focus();
  }, [step]);
  return (
    <div className={classes.header}>
      <Text size="xs" tt="uppercase" fw={600} c="var(--parlarr-text-secondary)" lts={0.5}>
        {t('setup:progress', { current: STEPS.indexOf(step) + 1, total: STEPS.length })}
      </Text>
      <Title order={2} size="h3" ref={heading} tabIndex={-1} className={classes.heading}>
        {t(`setup:steps.${step}.title`)}
      </Title>
      <Text size="sm" c="var(--parlarr-text-secondary)">
        {t(`setup:steps.${step}.description`)}
      </Text>
      {children}
    </div>
  );
}

interface WizardFooterProps extends Omit<StepProps, 'onNext'> {
  busy?: boolean;
  /** Skip without saving (steps 3–5). */
  onSkip?: () => void;
  nextLabel?: string;
  /** Disables only Next (e.g. while the step's settings load or failed to load); Back and Skip stay usable. */
  nextDisabled?: boolean;
}

/** Back, Skip and Next (a submit button: Enter in a field also saves and continues). */
export function WizardFooter({ step, onBack, onSkip, busy, nextLabel, nextDisabled }: WizardFooterProps) {
  const { t } = useTranslation();
  return (
    <Group justify="space-between" mt="xl" gap="sm" className={classes.footer}>
      <div>
        {onBack && (
          <Button variant="default" leftSection={<IconArrowLeft size={16} />} onClick={onBack} disabled={busy}>
            {t('common:actions.back')}
          </Button>
        )}
      </div>
      <Group gap="sm" justify="flex-end" className={classes.actions}>
        {onSkip && SKIPPABLE.has(step) && (
          <Button variant="subtle" onClick={onSkip} disabled={busy}>
            {t('setup:actions.skip')}
          </Button>
        )}
        <Button type="submit" loading={busy} disabled={nextDisabled} rightSection={step === 'finish' ? undefined : <IconArrowRight size={16} />}>
          {nextLabel ?? t('setup:actions.next')}
        </Button>
      </Group>
    </Group>
  );
}

/** Danger alert for a step whose save failed with something no field shows. */
export function StepError({ message }: { message: string | null | undefined }) {
  if (!message) return null;
  return (
    <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('danger')} role="alert" mb="md" tabIndex={-1} data-step-error>
      {message}
    </Alert>
  );
}

/** Form-shaped placeholder while a step's settings load (03-ui.md §4.1). */
export function StepSkeleton({ rows = 3 }: { rows?: number }) {
  const { t } = useTranslation();
  return (
    <Stack gap="md" data-loading aria-busy="true" role="status" aria-label={t('common:states.loading')}>
      {Array.from({ length: rows }, (_, i) => (
        <Group key={i} gap="lg" wrap="nowrap">
          <Skeleton h={14} w={160} visibleFrom="sm" />
          <Skeleton h={34} maw={i % 2 ? 260 : 420} style={{ flex: 1 }} />
        </Group>
      ))}
    </Stack>
  );
}

