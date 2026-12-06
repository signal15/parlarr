import type { components } from './schema';

type Schemas = components['schemas'];

/**
 * API model `Name` from the generated OpenAPI types (`make types`). Until the backend route that
 * publishes the model exists (most arrive with PR-03), the shape written against 02-contracts.md
 * §13.2 stands in; once `schema.d.ts` contains `Name`, the generated type replaces it everywhere
 * without a code change.
 */
export type Api<Name extends string, Contract> = [Schemas] extends [never]
  ? Contract
  : Name extends keyof Schemas
    ? Schemas[Name]
    : Contract;

export type Theme = 'dark' | 'light' | 'auto';
export type AuthMethod = 'forms' | 'basic';

/** The API types these as plain strings (02-contracts.md §13.2); narrow them where they arrive. */
export const toAuthMethod = (value: string): AuthMethod => (value === 'basic' ? 'basic' : 'forms');
export const toTheme = (value: string | undefined): Theme | undefined =>
  value === 'dark' || value === 'light' || value === 'auto' ? value : undefined;

export type InitializeResponse = Api<
  'InitializeResponse',
  {
    apiKey: string;
    urlBase: string;
    version: string;
    instanceName: string;
    theme: Theme;
    authMethod: AuthMethod;
    setupWizardCompleted: boolean;
  }
>;

export type SetupStatus = Api<'SetupStatus', { setupRequired: boolean; wizardCompleted: boolean; authMethod: AuthMethod }>;

export type SetupCredentials = Api<'SetupCredentials', { username: string; password: string }>;

export interface ErrorDetail {
  loc: (string | number)[];
  msg: string;
  type: string;
}

export type ErrorResponse = Api<
  'ErrorResponse',
  { code: string; message: string; details: ErrorDetail[] | Record<string, unknown> | null; requestId: string | null }
>;

/** `Page[T]` (01-architecture.md §10). Generic, so it cannot come from one generated schema. */
export interface Page<T> {
  page: number;
  pageSize: number;
  totalRecords: number;
  records: T[];
}

export type JobSummary = Api<
  'JobSummary',
  {
    id: number;
    type: string;
    lane: string;
    status: string;
    priority: number;
    title: string;
    videoPath: string | null;
    language: string | null;
    requestedBy: string;
    attempt: number;
    maxAttempts: number;
    currentStage: string | null;
    progress: number;
    progressMessage: string | null;
    etaSeconds: number | null;
    pauseReason: string | null;
    errorCode: string | null;
    errorMessage: string | null;
    costUsd: number;
    inputTokens: number;
    outputTokens: number;
    cachedTokens: number;
    createdAt: string;
    startedAt: string | null;
    finishedAt: string | null;
    notBefore: string | null;
  }
>;

export interface StageResource {
  stage: string;
  position: number;
  status: string;
  progress: number;
  message: string | null;
  attempt: number;
  error: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  data: Record<string, unknown> | null;
}

export type JobDetail = Api<
  'JobDetail',
  JobSummary & {
    stages: StageResource[];
    batches: Record<string, { total: number; completed: number; failed: number }>;
  }
>;

export type HealthCheck = Api<'HealthCheck', { source: string; type: 'ok' | 'warning' | 'error'; message: string }>;

export type SearchResult = Api<
  'SearchResult',
  { kind: 'movie' | 'series'; id: number; title: string; year: number | null; posterUrl: string | null }
>;

/** The `ui` settings section (01-architecture.md §6.2), served by `GET /settings/ui`. */
export interface UiSettings {
  theme: Theme;
  uiLanguage: string;
  firstDayOfWeek: 'sunday' | 'monday';
  shortDateFormat: 'MMM D YYYY' | 'DD MMM YYYY' | 'MM/D/YYYY' | 'MM/DD/YYYY' | 'DD/MM/YYYY' | 'YYYY-MM-DD';
  longDateFormat: 'dddd, MMMM D YYYY' | 'dddd, D MMMM YYYY';
  timeFormat: '12h' | '24h';
  showRelativeDates: boolean;
  libraryView: 'poster' | 'table' | 'overview';
  colorImpairedMode: boolean;
}

export const DEFAULT_UI_SETTINGS: UiSettings = {
  theme: 'dark',
  uiLanguage: 'en',
  firstDayOfWeek: 'monday',
  shortDateFormat: 'MMM D YYYY',
  longDateFormat: 'dddd, MMMM D YYYY',
  timeFormat: '24h',
  showRelativeDates: true,
  libraryView: 'poster',
  colorImpairedMode: false,
};

/** WebSocket payloads (02-contracts.md §9, §14); events are not part of the OpenAPI document. */
export interface JobProgress {
  jobId: number;
  status: string;
  stage: string | null;
  stageIndex: number | null;
  stageCount: number | null;
  stageProgress: number;
  overall: number;
  message: string;
  done: number | null;
  total: number | null;
  etaSeconds: number | null;
  costUsd: number;
}

export interface WsMessage {
  type: string;
  data: Record<string, unknown>;
}
