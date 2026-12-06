import { readStored, writeStored } from '../../lib/storage';

/** Wizard steps in order (03-ui.md §5.2); the URL is `/setup/<step>`. */
export const STEPS = ['account', 'languages', 'library', 'transcription', 'translation', 'finish'] as const;
export type StepId = (typeof STEPS)[number];

/** Steps with a Skip button; whatever they configure can be finished later in Settings. */
export const SKIPPABLE: ReadonlySet<StepId> = new Set(['library', 'transcription', 'translation']);

export type Outcome = 'done' | 'skipped';
export type Progress = Partial<Record<StepId, Outcome>>;

/**
 * Which steps were saved or skipped. The server only knows whether the account exists and whether
 * the wizard is complete, so the steps in between are remembered in this browser (not a secret).
 * The values themselves live on the server; a reload shows them again.
 */
export const PROGRESS_KEY = 'parlarr.setup.progress';

export const isStep = (value: string | undefined): value is StepId => STEPS.includes(value as StepId);

export function readProgress(): Progress {
  const stored = readStored<unknown>(PROGRESS_KEY, {});
  if (!stored || typeof stored !== 'object' || Array.isArray(stored)) return {};
  return Object.fromEntries(
    Object.entries(stored).filter(([step, outcome]) => isStep(step) && (outcome === 'done' || outcome === 'skipped')),
  ) as Progress;
}

export function markStep(step: StepId, outcome: Outcome): void {
  writeStored(PROGRESS_KEY, { ...readProgress(), [step]: outcome });
}

export function clearProgress(): void {
  try {
    window.localStorage.removeItem(PROGRESS_KEY);
  } catch {
    // Storage unavailable: nothing was stored either.
  }
}

/** Where `/setup` resumes: the account while none exists, else the first step neither saved nor skipped. */
export function firstUnfinished(progress: Progress, accountExists: boolean): StepId {
  if (!accountExists) return 'account';
  return STEPS.find((step) => step !== 'account' && step !== 'finish' && !progress[step]) ?? 'finish';
}

export const nextStep = (step: StepId): StepId => STEPS[Math.min(STEPS.indexOf(step) + 1, STEPS.length - 1)];
export const previousStep = (step: StepId): StepId => STEPS[Math.max(STEPS.indexOf(step) - 1, 0)];
