/**
 * TanStack Query keys (03-ui.md §1): the only place keys are built. The first element is the REST
 * resource, then an id or the query-params object, so `invalidateQueries({ queryKey: ['queue'] })`
 * reaches every page of the queue.
 */
type Params = Record<string, unknown>;

export const keys = {
  queue: (params?: Params) => ['queue', ...(params ? [params] : [])] as const,
  history: (params?: Params) => ['history', ...(params ? [params] : [])] as const,
  job: (id: number) => ['jobs', id] as const,
  blocklist: (params?: Params) => ['blocklist', ...(params ? [params] : [])] as const,
  costsSummary: () => ['costs', 'summary'] as const,
  costsLedger: (params: Params) => ['costs', 'ledger', params] as const,
  movies: (params: Params) => ['movies', 'list', params] as const,
  movie: (id: number) => ['movies', id] as const,
  seriesList: (params: Params) => ['series', 'list', params] as const,
  series: (id: number) => ['series', id] as const,
  mediaFile: (id: number) => ['mediafiles', id] as const,
  probe: (videoPath: string) => ['probe', videoPath] as const,
  outputs: (videoPaths: string[]) => ['outputs', videoPaths] as const,
  cueSets: (videoPath: string, language: string) => ['cuesets', 'list', { videoPath, language }] as const,
  cueSet: (id: number) => ['cuesets', id] as const,
  cues: (id: number, params: Params) => ['cuesets', id, 'cues', params] as const,
  librarySearch: (term: string) => ['library', 'search', term] as const,
  recommendations: (params: Params) => ['recommendations', params] as const,
  /** `POST /estimate` bodies (read-only, so cached like a query). */
  estimate: (body: Params) => ['estimate', body] as const,
  rules: () => ['rules'] as const,
  rule: (id: number) => ['rules', id] as const,
  settingsSchema: () => ['settings', 'schema'] as const,
  settings: (section: string) => ['settings', section] as const,
  connectionsSchema: () => ['connections', 'schema'] as const,
  connections: (params: Params) => ['connections', params] as const,
  rootFolders: (id: number) => ['connections', id, 'rootfolders'] as const,
  connectionWebhook: (id: number) => ['connections', id, 'webhook'] as const,
  bazarrCommand: () => ['integrations', 'bazarr', 'command'] as const,
  languages: () => ['languages'] as const,
  systemStatus: () => ['system', 'status'] as const,
  systemHealth: () => ['system', 'health'] as const,
  systemTasks: () => ['system', 'tasks'] as const,
  systemLogs: (params: Params) => ['system', 'logs', params] as const,
  systemLogFiles: () => ['system', 'logfiles'] as const,
  systemBackups: () => ['system', 'backups'] as const,
  systemUpdates: () => ['system', 'updates'] as const,
  palettes: () => ['style', 'palettes'] as const,
  fonts: () => ['style', 'fonts'] as const,
  /** `POST /settings/translation/models` per provider and unsaved connection (read-only). */
  translationModels: (provider: string, connection: string) => ['translationModels', provider, connection] as const,
  transliterationSchemes: () => ['transliteration', 'schemes'] as const,
  /** The preview also depends on the saved `vowelRestoration`, which the request body does not carry. */
  transliterationPreview: (body: string | null, vowelRestoration: string) => ['transliteration', 'preview', { body, vowelRestoration }] as const,
  filesystem: (path: string) => ['filesystem', path] as const,
  setupStatus: () => ['setup', 'status'] as const,
  /** `{urlBase}/initialize.json`: not under /api/v1, refetched with everything else on reconnect. */
  initialize: () => ['initialize'] as const,
};
