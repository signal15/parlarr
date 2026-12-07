import type { components } from '../../../frontend/src/api/schema';

/** Typed factories for the System pages (03-ui.md §13.1). Invented data only (D18). */
type Schemas = components['schemas'];
export type SystemStatus = Schemas['SystemStatus'];
export type HealthCheck = Schemas['HealthCheck'];
export type TaskResource = Schemas['TaskResource'];
export type LogEntry = Schemas['LogEntry'];
export type LogFile = Schemas['LogFile'];
export type BackupResource = Schemas['BackupResource'];
export type UpdateInfo = Schemas['UpdateInfo'];

export function systemStatus(overrides: Partial<SystemStatus> = {}): SystemStatus {
  return {
    appName: 'Parlarr',
    version: '0.1.0',
    pythonVersion: '3.14.0',
    platform: 'Linux-6.8.12-x86_64-with-glibc2.41',
    isDocker: true,
    startTime: '2026-01-15T08:00:00Z',
    uptimeSeconds: 14_400,
    urlBase: '',
    port: 9797,
    configDir: '/config',
    databaseType: 'sqlite',
    databaseVersion: '3.46.1',
    migrationRevision: 'pr09_jobs',
    ffmpeg: {
      available: true,
      version: '7.1.1-1+b1',
      hasLibass: true,
      encoders: ['ass', 'dvbsub', 'dvdsub', 'mov_text', 'srt', 'ssa', 'subrip', 'text', 'ttml', 'webvtt'],
      decoders: ['ass', 'dvbsub', 'dvdsub', 'eia_608', 'hdmv_pgs_subtitle', 'mov_text', 'srt', 'ssa', 'subrip', 'webvtt'],
      filters: ['ass', 'drawtext', 'overlay', 'scale', 'subtitles'],
    },
    tesseract: { available: true, version: '5.5.0', languages: ['eng', 'fra', 'jpn', 'osd', 'spa'] },
    localWhisperAvailable: true,
    transcriptionLeavesLocalNetwork: false,
    translationServerLocal: false,
    setupWizardCompleted: true,
    ...overrides,
  };
}

export const healthChecks: HealthCheck[] = [
  { source: 'ffmpeg', type: 'ok', message: 'ffmpeg 7.1.1-1+b1 with libass' },
  { source: 'disk', type: 'ok', message: '182.4 GiB free on /config; job work folders use 312.0 MiB' },
  { source: 'transcription', type: 'ok', message: 'whisper-server answered in 84 ms' },
  { source: 'connection:Radarr', type: 'ok', message: 'Radarr 5.14.0' },
  { source: 'connection:Sonarr', type: 'error', message: 'no response within 8 s' },
  { source: 'auth', type: 'warning', message: 'proxy headers from untrusted peer 192.168.1.50; add it to trusted proxies' },
];

export function task(overrides: Partial<TaskResource> & Pick<TaskResource, 'name' | 'title'>): TaskResource {
  return {
    jobType: overrides.name,
    intervalMinutes: 360,
    enabled: true,
    lastStartedAt: '2026-01-15T09:00:00Z',
    lastFinishedAt: '2026-01-15T09:00:03Z',
    lastDurationMs: 3_150,
    lastStatus: 'completed',
    nextRunAt: '2026-01-15T15:00:00Z',
    running: false,
    ...overrides,
  };
}

export function tasks(): TaskResource[] {
  return [
    task({ name: 'auto_generate', title: 'Run auto-generate rules', intervalMinutes: 1440, nextRunAt: '2026-01-16T02:00:00Z' }),
    task({
      name: 'backup',
      title: 'Back up the database and settings',
      intervalMinutes: 10_080,
      lastStartedAt: '2026-01-12T03:00:00Z',
      lastFinishedAt: '2026-01-12T03:00:02Z',
      lastDurationMs: 2_480,
      nextRunAt: '2026-01-19T03:00:00Z',
    }),
    task({ name: 'cleanup', title: 'Clean up work folders and job history' }),
    task({
      name: 'library_sync',
      title: 'Sync libraries from Sonarr and Radarr',
      lastStatus: 'failed',
      lastDurationMs: 8_020,
    }),
    task({ name: 'model_check', title: 'Check the translation models', intervalMinutes: 1440, lastDurationMs: 1_240, nextRunAt: '2026-01-16T08:15:00Z' }),
    task({ name: 'recommendations_refresh', title: 'Refresh recommendations', intervalMinutes: 720, enabled: false }),
    task({ name: 'update_check', title: 'Check for updates', intervalMinutes: 1440, lastDurationMs: 640, nextRunAt: '2026-01-16T09:00:00Z' }),
  ];
}

const minute = (m: number) => `2026-01-15T11:${String(m).padStart(2, '0')}:${String((m * 7) % 60).padStart(2, '0')}Z`;

export function logEntries(): LogEntry[] {
  const entry = (m: number, level: string, logger: string, message: string, extra: Partial<LogEntry> = {}): LogEntry => ({
    ts: minute(m),
    level,
    logger,
    message,
    requestId: null,
    jobId: null,
    stage: null,
    exception: null,
    ...extra,
  });
  return [
    entry(58, 'info', 'parlarr.jobs.workers', 'Job 41 completed: Le Dernier Croissant (fr, inline)', { jobId: 41, stage: 'write' }),
    entry(57, 'info', 'parlarr.pipeline.write', 'Wrote Le Dernier Croissant (2021).fr.learn.ass (28 cues)', { jobId: 41, stage: 'write' }),
    entry(55, 'warning', 'parlarr.translate.batch', 'Batch 3 of 7 repaired: 2 cues had glosses that did not match their tokens', {
      jobId: 41,
      stage: 'translate',
    }),
    entry(52, 'error', 'parlarr.integrations.arr', 'Sonarr at http://sonarr:8989 did not answer within 8 s', {
      requestId: '3f9c2a1b7d4e',
      exception: 'Traceback (most recent call last):\n  File "parlarr/integrations/arr.py", line 88, in check\n    response = await client.get("/api/v3/system/status")\nhttpx2.ConnectTimeout: timed out',
    }),
    entry(49, 'info', 'parlarr.transcribe.remote', 'Transcribed 6 chunks of El Faro de Papel S01E02 in 41 s', { jobId: 40, stage: 'transcribe' }),
    entry(45, 'info', 'uvicorn.access', '192.168.1.20 - "GET /api/v1/queue?lane=media&apikey=*** HTTP/1.1" 200'),
    entry(41, 'debug', 'parlarr.sources.gate', 'Rejected forced track 3 (fre, 41 cues): forced flag, below 60 % of the full track'),
    entry(38, 'info', 'parlarr.library.sync', 'Library sync finished: 4 added, 12 updated, 0 removed'),
    entry(30, 'info', 'parlarr.api.lifespan', 'Parlarr started on port 9797'),
  ];
}

export const logFiles: LogFile[] = [
  { name: 'parlarr.log', size: 2_418_112, modifiedAt: '2026-01-15T11:58:42Z' },
  { name: 'parlarr.log.1', size: 10_485_640, modifiedAt: '2026-01-13T22:14:05Z' },
  { name: 'parlarr.log.2', size: 10_485_511, modifiedAt: '2026-01-09T06:41:37Z' },
];

export function backups(): BackupResource[] {
  return [
    { name: 'parlarr_backup_20260115_113000_manual.zip', size: 1_236_992, createdAt: '2026-01-15T11:30:00Z', kind: 'manual' },
    { name: 'parlarr_backup_20260112_030000.zip', size: 1_198_080, createdAt: '2026-01-12T03:00:00Z', kind: 'scheduled' },
    { name: 'parlarr_backup_20260105_030000.zip', size: 1_103_872, createdAt: '2026-01-05T03:00:00Z', kind: 'scheduled' },
    { name: 'parlarr_backup_20251229_030000.zip', size: 987_136, createdAt: '2025-12-29T03:00:00Z', kind: 'scheduled' },
  ];
}

export function updateInfo(overrides: Partial<UpdateInfo> = {}): UpdateInfo {
  return {
    currentVersion: '0.1.0',
    latestVersion: '0.2.0',
    updateAvailable: true,
    releaseUrl: 'https://github.com/signal15/parlarr/releases/tag/v0.2.0',
    changelogUrl: 'https://github.com/signal15/parlarr/compare/v0.1.0...v0.2.0',
    publishedAt: '2026-01-12T17:20:00Z',
    checkedAt: '2026-01-15T09:00:01Z',
    lastAttemptAt: '2026-01-15T09:00:01Z',
    lastError: null,
    ...overrides,
  };
}

export const notChecked = updateInfo({
  latestVersion: null,
  updateAvailable: false,
  releaseUrl: 'https://github.com/signal15/parlarr/releases', // the API's fallback without a release
  changelogUrl: null,
  publishedAt: null,
  checkedAt: null,
  lastAttemptAt: null,
});
