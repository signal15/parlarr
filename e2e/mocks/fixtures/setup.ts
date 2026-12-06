import type { CheckResult } from '../../../frontend/src/features/settings/types';
import type { MockContext, MockHandle } from '../api';
import { shellState } from '../base';
import { connectionsState } from './connections';
import { mockSectionValues, settingsState } from './settings';

type Values = Record<string, unknown>;

/**
 * Settings of a fresh instance (the backend defaults of 01-architecture.md §6.2): no learning
 * languages, no library roots, no transcription server, no provider keys. Invented values only.
 */
export function freshSectionValues(): Record<string, Values> {
  const values = mockSectionValues();
  values.languages = { nativeLanguage: 'en', learningLanguages: [], flagAudioLanguages: true };
  values.media_management = { ...values.media_management, libraryRoots: [], pathMappings: [], overwrite: 'never' };
  const transcription = values.transcription as { remote: Values };
  values.transcription = { ...transcription, remote: { ...transcription.remote, baseUrl: '', apiKey: null, apiKeySet: false, model: 'whisper-1' } };
  const translation = values.translation as { anthropic: Values; openaiCompatible: Values };
  values.translation = {
    ...translation,
    anthropic: { ...translation.anthropic, apiKey: null, apiKeySet: false },
    openaiCompatible: { ...translation.openaiCompatible, baseUrl: '', apiKey: null, apiKeySet: false },
    models: { translation: { provider: 'anthropic', model: 'claude-sonnet-example' }, fusion: null, review: null },
  };
  values.budgets = { jobLimitUsd: 10, dailyLimitUsd: 25, monthlyLimitUsd: 200, pauseOnUnknownPrice: true, autoResume: true };
  return values;
}

/** Failed Test answers for the error screenshots (invented hosts). */
export const FAILED_TESTS: Record<'connection' | 'transcription' | 'translation', CheckResult> = {
  connection: { ok: false, message: 'Sonarr answered 401 Unauthorized: check the API key.', details: {} },
  transcription: { ok: false, message: 'Could not connect to whisper.lan:8080: connection refused.', details: { audioLeavesLocalNetwork: false } },
  translation: { ok: false, message: 'Anthropic rejected the key (401 authentication_error).', details: {} },
};

/** What the setup mocks record. */
export interface SetupState {
  /** Bodies of `POST /library/sync`, in order. */
  syncs: Values[];
}

export function setupState(target: Pick<MockContext, 'store'> | Pick<MockHandle, 'store'>): SetupState {
  target.store.setup ??= { syncs: [] } satisfies SetupState;
  return target.store.setup as SetupState;
}

/**
 * Seeds the shared stores as a fresh install: no account, no session, wizard not completed,
 * default settings and no connections. `account: true` starts after the account step.
 */
export function freshInstance(context: Pick<MockContext, 'store' | 'theme'>, { account = false } = {}): void {
  Object.assign(shellState(context, context.theme), { setupRequired: !account, wizardCompleted: false, authenticated: account });
  const settings = settingsState(context);
  settings.values = freshSectionValues();
  settings.testResult.transcription = {
    ok: true,
    message: 'Connected to api.example-whisper.com (model whisper-1).',
    details: { audioLeavesLocalNetwork: true, latencyMs: 182 },
  };
  connectionsState(context, true).testResult = { ok: true, message: 'Sonarr 4.0.15 answered; 3 root folders.', details: { version: '4.0.15' } };
}
