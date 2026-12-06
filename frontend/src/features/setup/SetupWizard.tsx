import { Stepper, VisuallyHidden } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { useQuery } from '@tanstack/react-query';
import type { ComponentType } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, useNavigate } from 'react-router';
import { ApiError, loadSession } from '../../api/client';
import { keys } from '../../api/keys';
import { Splash, useSetupStatus } from '../../app/guards';
import { CenteredCard } from '../../components/CenteredCard';
import { ErrorState } from '../../components/ErrorState';
import { AccountStep } from './AccountStep';
import { FinishStep } from './FinishStep';
import { LanguagesStep } from './LanguagesStep';
import { LibraryStep } from './LibraryStep';
import classes from './setup.module.css';
import type { StepProps } from './frame';
import { firstUnfinished, markStep, nextStep, previousStep, readProgress, STEPS, type Outcome, type StepId } from './steps';
import { TranscriptionStep } from './TranscriptionStep';
import { TranslationStep } from './TranslationStep';

/** Where a finished wizard (and any later visit to /setup) lands: the library (03-ui.md §5.2). */
const APP_HOME = '/movies';

const STEP_COMPONENTS: Record<StepId, ComponentType<StepProps>> = {
  account: AccountStep,
  languages: LanguagesStep,
  library: LibraryStep,
  transcription: TranscriptionStep,
  translation: TranslationStep,
  finish: FinishStep,
};

/** `/setup`: the first step that is not done yet (03-ui.md §2). */
export function SetupIndex() {
  const setup = useSetupStatus();
  if (setup.isPending) return <Splash />;
  if (setup.isError) return <SetupError error={setup.error} onRetry={() => void setup.refetch()} />;
  if (setup.data.wizardCompleted && !setup.data.setupRequired) return <Navigate to={APP_HOME} replace />;
  return <Navigate to={`/setup/${firstUnfinished(readProgress(), !setup.data.setupRequired)}`} replace />;
}

/**
 * First-run wizard `/setup/:step` (03-ui.md §5.2, D10): a centred card with the stepper (earlier
 * steps clickable), the step and its footer. Until an account exists only `account` opens; later
 * steps need the session (initialize.json gives the API key) and open in order, so a reload or a
 * typed URL lands on the same step or the first unfinished one.
 */
export function SetupWizard({ step }: { step: StepId }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const setup = useSetupStatus();
  const accountExists = setup.data !== undefined && !setup.data.setupRequired;
  const done = accountExists && setup.data?.wizardCompleted === true;
  const session = useQuery({ queryKey: keys.initialize(), queryFn: loadSession, enabled: accountExists && !done, staleTime: Infinity, retry: false });

  if (setup.isPending) return <Splash />;
  if (setup.isError) return <SetupError error={setup.error} onRetry={() => void setup.refetch()} />;
  if (done) return <Navigate to={APP_HOME} replace />;
  const resume = firstUnfinished(readProgress(), accountExists);
  // The account step cannot be reopened once the account exists; later steps open in order.
  if ((step === 'account' && accountExists) || STEPS.indexOf(step) > STEPS.indexOf(resume)) return <Navigate to={`/setup/${resume}`} replace />;
  if (accountExists && !session.data) {
    // 401: the client has already sent the browser to the login page (returnUrl = this step).
    if (session.isError && !(session.error instanceof ApiError && session.error.status === 401)) return <SetupError error={session.error} onRetry={() => void session.refetch()} />;
    return <Splash />;
  }

  const index = STEPS.indexOf(step);
  const Step = STEP_COMPONENTS[step];
  const go = (target: StepId) => navigate(`/setup/${target}`);
  const onNext = (outcome: Outcome = 'done') => {
    markStep(step, outcome);
    go(nextStep(step));
  };
  // Back never returns to the account step: credentials are changed in Settings → General.
  const onBack = index > 1 ? () => go(previousStep(step)) : undefined;

  return (
    <CenteredCard pageId={`setup-${step}`} title={t('auth:setup.title')} documentTitle={t('setup:documentTitle', { step: t(`setup:steps.${step}.label`) })} description={t('auth:setup.subtitle')} width={720}>
      <WizardStepper active={index} onPick={go} />
      <Step key={step} step={step} onNext={onNext} onBack={onBack} />
    </CenteredCard>
  );
}

function WizardStepper({ active, onPick }: { active: number; onPick: (step: StepId) => void }) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 36em)');
  return (
    <Stepper
      active={active}
      onStepClick={(i) => onPick(STEPS[i])}
      size="sm"
      iconSize={mobile ? 28 : 32}
      classNames={{ steps: classes.steps, step: classes.step, stepBody: classes.stepBody, separator: classes.separator }}
      mb="xl"
      aria-label={t('setup:progress', { current: active + 1, total: STEPS.length })}
    >
      {STEPS.map((step, i) => (
        <Stepper.Step
          key={step}
          // Only earlier steps after the account can be reopened (03-ui.md §5.2).
          allowStepSelect={i > 0 && i < active}
          label={mobile ? <VisuallyHidden>{t(`setup:steps.${step}.label`)}</VisuallyHidden> : t(`setup:steps.${step}.label`)}
          aria-current={i === active ? 'step' : undefined}
        />
      ))}
    </Stepper>
  );
}

function SetupError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const { t } = useTranslation();
  return (
    <CenteredCard pageId="setup-error" title={t('auth:setup.title')} documentTitle={t('auth:setup.documentTitle')} width={720}>
      <ErrorState error={error} onRetry={onRetry} />
    </CenteredCard>
  );
}
