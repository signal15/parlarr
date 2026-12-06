import type { components } from '../../../frontend/src/api/schema';

/**
 * Typed factories for the Activity screens (03-ui.md §13.1). Everything is invented (D18): titles,
 * paths, models and costs. Times are relative to the fixed test clock, 2026-01-15T12:00:00Z.
 */
type Schemas = components['schemas'];
export type JobSummary = Schemas['JobSummary'];
export type JobDetail = Schemas['JobDetail'];
export type StageResource = Schemas['StageResource'];
export type BlocklistResource = Schemas['BlocklistResource'];
export type CostSummary = Schemas['CostSummary'];
export type LedgerEntry = Schemas['LedgerEntry'];

const at = (hh: number, mm: number, day = 15) => `2026-01-${String(day).padStart(2, '0')}T${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}:00Z`;

export function job(overrides: Partial<JobSummary> & Pick<JobSummary, 'id' | 'title'>): JobSummary {
  return {
    type: 'generate',
    lane: 'media',
    status: 'queued',
    priority: 0,
    videoPath: `/media/movies/${overrides.title}/${overrides.title}.mkv`,
    language: 'fr',
    requestedBy: 'ui',
    attempt: 1,
    maxAttempts: 3,
    currentStage: null,
    progress: 0,
    progressMessage: null,
    etaSeconds: null,
    pauseReason: null,
    errorCode: null,
    errorMessage: null,
    costUsd: 0,
    inputTokens: 0,
    outputTokens: 0,
    cachedTokens: 0,
    createdAt: at(11, 0),
    startedAt: null,
    finishedAt: null,
    notBefore: null,
    ...overrides,
  };
}

const episode = (series: string, s: number, e: number) =>
  `/media/series/${series}/Season ${String(s).padStart(2, '0')}/${series} - S${String(s).padStart(2, '0')}E${String(e).padStart(2, '0')}.mkv`;

export function queueJobs(): JobSummary[] {
  return [
    job({
      id: 101, title: 'Le Voyage de Mireille (2021)', status: 'running', priority: 10, currentStage: 'translate', progress: 0.62,
      etaSeconds: 540, costUsd: 0.84, inputTokens: 182_400, outputTokens: 61_250, cachedTokens: 40_000, createdAt: at(11, 20), startedAt: at(11, 22),
    }),
    job({
      id: 102, title: 'Kanazawa Rain Diary S02E05', videoPath: episode('Kanazawa Rain Diary', 2, 5), language: 'ja', status: 'running',
      currentStage: 'transcribe', progress: 0.21, etaSeconds: 1260, requestedBy: 'webhook', createdAt: at(11, 40), startedAt: at(11, 41),
    }),
    job({
      id: 103, title: 'Rue des Cerisiers Bleus S01E04', videoPath: episode('Rue des Cerisiers Bleus', 1, 4), status: 'paused',
      pauseReason: 'budget_daily', currentStage: 'translate', progress: 0.48, costUsd: 2.1, requestedBy: 'rule', createdAt: at(10, 5), startedAt: at(10, 6),
    }),
    job({
      id: 104, title: 'El Jardín de las Horas Lentas (2022)', language: 'es', status: 'paused', pauseReason: 'budget_job',
      currentStage: 'translate', progress: 0.71, costUsd: 5.02, createdAt: at(9, 30), startedAt: at(9, 31),
    }),
    job({ id: 105, title: 'Marée Basse à Saint-Ouen (2019)', priority: -10, requestedBy: 'webhook', createdAt: at(11, 52) }),
    job({ id: 106, title: 'Les Chaussettes de Clémence (2022)', attempt: 2, notBefore: at(12, 10), createdAt: at(11, 10) }),
  ];
}

export function laneJobs(): JobSummary[] {
  return [
    job({ id: 201, type: 'probe', lane: 'probe', title: 'Probe: Kanazawa Rain Diary S02E06', videoPath: episode('Kanazawa Rain Diary', 2, 6), language: null, status: 'running', currentStage: 'probe', progress: 0.5, etaSeconds: 4, requestedBy: 'webhook' }),
    job({ id: 301, type: 'library_sync', lane: 'system', title: 'Library sync (all connections)', videoPath: null, language: null, status: 'running', progress: 0.35, etaSeconds: 40, requestedBy: 'schedule' }),
  ];
}

export function historyJobs(): JobSummary[] {
  const finished = (id: number, title: string, hh: number, mm: number, minutes: number, extra: Partial<JobSummary> = {}) =>
    job({
      id, title, status: 'completed', progress: 1, currentStage: 'write', createdAt: at(hh - 1, mm),
      startedAt: at(hh, mm), finishedAt: new Date(Date.parse(at(hh, mm)) + minutes * 60_000).toISOString(), ...extra,
    });
  return [
    finished(91, 'Rue des Cerisiers Bleus S01E03', 11, 5, 36, { videoPath: episode('Rue des Cerisiers Bleus', 1, 3), costUsd: 1.84, requestedBy: 'rule' }),
    finished(90, 'Probe: Rue des Cerisiers Bleus S01E03', 11, 2, 0.2, { type: 'probe', lane: 'probe', language: null, requestedBy: 'system' }),
    job({
      id: 89, title: 'Marée Basse à Saint-Ouen (2019)', status: 'failed', currentStage: 'transcribe', progress: 0.12, attempt: 3,
      errorCode: 'transcription_failed', errorMessage: 'The transcription server at whisper.lan answered 503 Service Unavailable three times in a row.',
      createdAt: at(9, 0), startedAt: at(9, 1), finishedAt: at(9, 48), costUsd: 0,
    }),
    finished(88, 'Le Petit Atelier de Lune S03E01', 8, 15, 52, { videoPath: episode('Le Petit Atelier de Lune', 3, 1), costUsd: 2.37 }),
    job({ id: 87, title: 'Kanazawa Rain Diary S02E04', videoPath: episode('Kanazawa Rain Diary', 2, 4), language: 'ja', status: 'cancelled', currentStage: 'translate', progress: 0.33, costUsd: 0.61, createdAt: at(7, 0), startedAt: at(7, 2), finishedAt: at(7, 20) }),
    job({
      id: 86, title: 'El Jardín de las Horas Lentas (2022)', language: 'es', status: 'failed', currentStage: 'render', progress: 0.93, attempt: 1, maxAttempts: 1,
      errorCode: 'layout_unavailable', errorMessage: 'The column layout is not available in this version.', createdAt: at(6, 0), startedAt: at(6, 1), finishedAt: at(6, 40), costUsd: 3.12,
    }),
    finished(85, 'Library sync (all connections)', 6, 0, 1.5, { type: 'library_sync', lane: 'system', videoPath: null, language: null, requestedBy: 'schedule' }),
    job({
      id: 84, title: 'Les Chaussettes de Clémence (2022)', status: 'failed', currentStage: 'translate', progress: 0.4, attempt: 3,
      errorCode: 'translation_failed', errorMessage: 'The provider returned invalid JSON for batch 5 after 2 repair attempts.', createdAt: at(18, 0, 14), startedAt: at(18, 1, 14), finishedAt: at(19, 10, 14), costUsd: 0.96,
    }),
    finished(83, 'Backup', 3, 0, 0.3, { type: 'backup', lane: 'system', videoPath: null, language: null, requestedBy: 'schedule' }),
  ];
}

const stage = (name: string, position: number, status: string, extra: Partial<StageResource> = {}): StageResource => ({
  stage: name,
  position,
  status,
  progress: status === 'completed' ? 1 : 0,
  message: null,
  attempt: 1,
  error: null,
  startedAt: null,
  finishedAt: null,
  data: null,
  ...extra,
});

const GENERATE_STAGES = ['probe', 'select', 'transcribe', 'acquire', 'fuse', 'segment', 'clean', 'translate', 'transliterate', 'verify', 'render', 'write'];
const SKIPPED = new Set(['transcribe', 'fuse', 'transliterate']);

/**
 * Job detail: a generate job walks the 12 stages up to its current one. The current stage (running,
 * paused or failed) wins over the skip list; a completed job has every stage done. Token totals
 * come from the job's ledger rows, so the drawer's header matches its Billed calls table.
 */
export function jobDetail(summary: JobSummary): JobDetail {
  const current = summary.currentStage ? GENERATE_STAGES.indexOf(summary.currentStage) : -1;
  const started = summary.startedAt ? Date.parse(summary.startedAt) : Date.parse(at(11, 0));
  const stages =
    summary.type === 'generate'
      ? GENERATE_STAGES.map((name, i) => {
          const position = i + 1;
          const t0 = new Date(started + i * 75_000).toISOString();
          const t1 = new Date(started + (i + 1) * 75_000 - 9_000).toISOString();
          if (i === current && summary.status === 'failed') return stage(name, position, 'failed', { progress: 0.4, startedAt: t0, error: summary.errorMessage, attempt: summary.attempt });
          if (i === current && summary.status !== 'completed')
            return stage(name, position, summary.status === 'running' ? 'running' : 'pending', {
              progress: name === 'translate' ? 0.5 : 0.3,
              startedAt: t0,
              message: name === 'translate' ? 'Translating cues 561–720 of 1,412' : name === 'transcribe' ? 'Chunk 3 of 14' : null,
            });
          if (SKIPPED.has(name) && !(summary.language === 'ja' && name === 'transcribe')) return stage(name, position, 'skipped');
          if (summary.status === 'completed' || (current >= 0 && i < current)) return stage(name, position, 'completed', { startedAt: t0, finishedAt: t1 });
          return stage(name, position, 'pending');
        })
      : [];
  const calls = ledger().filter((e) => e.jobId === summary.id);
  const tokens = calls.length
    ? {
        inputTokens: calls.reduce((n, e) => n + e.inputTokens, 0),
        outputTokens: calls.reduce((n, e) => n + e.outputTokens, 0),
        cachedTokens: calls.reduce((n, e) => n + e.cachedInputTokens, 0),
      }
    : {};
  const batches: JobDetail['batches'] =
    summary.currentStage === 'translate' ? { translate: { total: 9, completed: 4, failed: summary.status === 'failed' ? 1 : 0 } } : {};
  return {
    ...summary,
    ...tokens,
    payload: { videoPath: summary.videoPath, language: summary.language, layout: null, regenerate: false, titleKind: 'movie', titleId: 12 },
    stages,
    batches,
    warnings: summary.id === 101 ? [{ code: 'source_fixed', message: '6 typos in the subtitle source were corrected', stage: 'translate' }] : [],
    result:
      summary.status === 'completed' && summary.type === 'generate'
        ? { language: summary.language, sourceKind: 'embedded', cueSetId: 31, cueCount: 1412, flaggedCount: 23, outputs: [summary.videoPath?.replace(/\.mkv$/, '.fr.learn.ass')], costUsd: summary.costUsd }
        : null,
  };
}

export function blocklist(): BlocklistResource[] {
  return [
    { id: 4, videoPath: episode('Kanazawa Rain Diary', 2, 3), language: 'ja', jobId: 72, reason: 'Added from Activity', createdAt: at(10, 30) },
    { id: 3, videoPath: '/media/movies/Le Voyage de Mireille (2021)/Le Voyage de Mireille (2021) - Director’s Cut.mkv', language: 'fr', jobId: null, reason: 'Duplicate cut, the theatrical version is enough', createdAt: at(18, 0, 12) },
    { id: 2, videoPath: '/media/movies/Concert pour Quatre Saisons (2018)/Concert pour Quatre Saisons (2018).mkv', language: null, jobId: null, reason: 'Music only', createdAt: at(9, 0, 8) },
    { id: 1, videoPath: episode('Le Petit Atelier de Lune', 1, 1), language: 'fr', jobId: 12, reason: 'Added manually', createdAt: at(9, 0, 2) },
  ];
}

export function costSummary(): CostSummary {
  return {
    todayUsd: 3.2,
    monthUsd: 41.5,
    totalUsd: 128.75,
    dailyLimitUsd: 25,
    monthlyLimitUsd: 50,
    jobLimitUsd: 5,
    byModel: [
      { provider: 'anthropic', model: 'claude-test-model', costUsd: 33.4, inputTokens: 2_412_000, outputTokens: 598_300 },
      { provider: 'anthropic', model: 'claude-test-review', costUsd: 6.85, inputTokens: 212_500, outputTokens: 70_100 },
      { provider: 'openai_compatible', model: 'whisper-large-test', costUsd: 1.25, inputTokens: 0, outputTokens: 0 },
    ],
    unknownPriceCalls: 2,
  };
}

export function ledger(): LedgerEntry[] {
  const entry = (id: number, minutesAgo: number, extra: Partial<LedgerEntry>): LedgerEntry => ({
    id,
    jobId: 101,
    task: 'translation',
    provider: 'anthropic',
    model: 'claude-test-model',
    inputTokens: 18_240,
    outputTokens: 6_125,
    cachedInputTokens: 4_000,
    cacheWriteTokens: 0,
    audioMs: 0,
    costUsd: 0.1462,
    createdAt: new Date(Date.parse(at(12, 0)) - minutesAgo * 60_000).toISOString(),
    ...extra,
  });
  return [
    entry(12, 2, {}),
    entry(11, 6, { inputTokens: 17_980, outputTokens: 6_010, costUsd: 0.1431 }),
    entry(10, 9, { cacheWriteTokens: 12_000, cachedInputTokens: 0, costUsd: 0.1897 }),
    entry(9, 15, { jobId: 102, task: 'transcription', provider: 'openai_compatible', model: 'whisper-large-test', inputTokens: 0, outputTokens: 0, cachedInputTokens: 0, audioMs: 1_260_000, costUsd: 0.126 }),
    entry(8, 31, { jobId: 91, task: 'review', model: 'claude-test-review', inputTokens: 9_800, outputTokens: 3_200, costUsd: 0.0852 }),
    entry(7, 44, { jobId: 91, task: 'translation', model: 'claude-local-unpriced', provider: 'openai_compatible', costUsd: null }),
    entry(6, 58, { jobId: 91 }),
    entry(5, 75, { jobId: 88, task: 'fusion', costUsd: 0.2215 }),
  ];
}
