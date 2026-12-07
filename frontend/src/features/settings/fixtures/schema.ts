/** Loose JSON Schema and values (no app imports, so the e2e package can use this file). */
type JsonSchema = Record<string, unknown>;
type Values = Record<string, unknown>;
import type { SectionSchema, SettingsSchema } from '../types';

/**
 * Mocked settings schema with every section of 01-architecture.md §6.2 and invented values (D18),
 * shared by the Vitest suites and the Playwright mocks (`e2e/mocks/fixtures/settings.ts`). The
 * sections that exist on the backend follow its `GET /settings/schema` output; the others follow
 * the architecture tables until their owners ship them.
 */

const str = (description: string, extra: JsonSchema = {}): JsonSchema => ({ type: 'string', description, ...extra });
const int = (description: string, extra: JsonSchema = {}): JsonSchema => ({ type: 'integer', description, ...extra });
const num = (description: string, extra: JsonSchema = {}): JsonSchema => ({ type: 'number', description, ...extra });
const bool = (description: string, extra: JsonSchema = {}): JsonSchema => ({ type: 'boolean', description, ...extra });
const choice = (values: string[], description: string, extra: JsonSchema = {}): JsonSchema => ({ type: 'string', enum: values, description, ...extra });
const strings = (description: string, extra: JsonSchema = {}): JsonSchema => ({
  type: 'array',
  items: { type: 'string' },
  description,
  'x-widget': 'string-list',
  ...extra,
});
const secret = (description: string, extra: JsonSchema = {}): JsonSchema => ({
  anyOf: [{ type: 'string', format: 'password', writeOnly: true }, { type: 'null' }],
  default: null,
  description,
  'x-secret': true,
  ...extra,
});
const ref = (name: string, extra: JsonSchema = {}): JsonSchema => ({ $ref: `#/$defs/${name}`, ...extra });
const object = (title: string, properties: Record<string, JsonSchema>, required?: string[]): JsonSchema => ({ title, type: 'object', properties, required });

export function section(name: string, title: string, tab: string, order: number, properties: Record<string, JsonSchema>, $defs?: Record<string, JsonSchema>): SectionSchema {
  return {
    name,
    title,
    tab,
    order,
    schema: { title: `${title}Settings`, type: 'object', properties, $defs, 'x-section': name, 'x-tab': tab, 'x-order': order, 'x-title': title },
  };
}

const PATH_MAPPING = object('PathMapping', { remote: { type: 'string' }, local: { type: 'string' } }, ['remote', 'local']);
const MODEL_REF = object('ModelRef', { provider: ref('ProviderName'), model: { type: 'string', minLength: 1, 'x-widget': 'model-select' } }, ['provider', 'model']);

const DEFAULT_SYSTEM = 'You translate $source_language_name subtitles into $target_language_name for language learners.\nReturn one object per cue with the same "i".';
const DEFAULT_USER = 'Cues to translate ($cue_count):\n$cues\n\nEarlier cues for context:\n$context';

export const SECTIONS: SectionSchema[] = [
  section('general', 'General', 'general', 10, {
    instanceName: str('Name shown in the browser title.', { default: 'Parlarr', minLength: 1, maxLength: 64 }),
    authMethod: choice(['forms', 'basic'], 'How the web UI asks for credentials.', { default: 'forms', 'x-group': 'Security' }),
    authenticationRequired: choice(['enabled', 'disabledForLocalAddresses'], 'Skip the login for clients on the local network.', { default: 'enabled', 'x-group': 'Security', 'x-widget': 'auth-required' }),
    sessionDays: int('Lifetime of a "remember me" session.', { default: 30, minimum: 1, maximum: 365, 'x-group': 'Security', 'x-advanced': true }),
    trustedProxies: strings('IPs or CIDRs whose X-Forwarded-For header is trusted.', { default: [], 'x-group': 'Security', 'x-advanced': true }),
    trustedForwarders: strings('Port forwarders whose clients may use the local-address bypass.', {
      default: [],
      'x-group': 'Security',
      'x-advanced': true,
      'x-show-if': { field: 'authenticationRequired', equals: 'disabledForLocalAddresses' },
    }),
    allowedHosts: strings('Host names accepted for the local bypass and setup.', { default: [], 'x-group': 'Security', 'x-advanced': true }),
    corsAllowedOrigins: strings('Exact origins allowed to call the API from a browser; empty turns CORS off.', { default: [], 'x-group': 'Security', 'x-advanced': true }),
    logLevel: { anyOf: [{ type: 'string', enum: ['debug', 'info', 'warning', 'error'] }, { type: 'null' }], default: null, description: 'Overrides PARLARR_LOG_LEVEL.', 'x-group': 'Logging' },
    backupIntervalDays: int('Days between automatic backups.', { default: 7, minimum: 1, maximum: 30, 'x-group': 'Backups' }),
    backupRetentionDays: int('Days to keep automatic backups.', { default: 28, minimum: 1, maximum: 365, 'x-group': 'Backups' }),
    updateCheck: bool('Check GitHub for new releases once a day.', { default: true, 'x-group': 'Updates' }),
    anonymousUsage: bool('A daily anonymous ping shows the developer how many people use Parlarr and which versions to support.', { default: true, 'x-group': 'Privacy', 'x-widget': 'anonymous-usage' }),
  }),
  section('jobs', 'Jobs', 'general', 20, {
    maxConcurrentJobs: int('Jobs that run at the same time.', { default: 2, minimum: 1, maximum: 8, 'x-group': 'Queue' }),
    probeWorkers: int('Parallel ffprobe runs during library scans.', { default: 2, minimum: 1, maximum: 8, 'x-group': 'Queue', 'x-advanced': true }),
    ffmpegLimit: int('Parallel ffmpeg processes.', { default: 2, minimum: 1, maximum: 8, 'x-group': 'Queue' }),
    transcriptionLimit: int('Parallel transcriptions.', { default: 1, minimum: 1, maximum: 8, 'x-group': 'Queue' }),
    translationLimit: int('Parallel translation requests across all jobs.', { default: 4, minimum: 1, maximum: 32, 'x-group': 'Queue' }),
    maxAttempts: int('Attempts before a job fails.', { default: 3, minimum: 1, maximum: 10, 'x-group': 'Queue' }),
    retryDelaysS: { type: 'array', items: { type: 'integer' }, default: [60, 300, 1800], description: 'Wait before each retry, in seconds.', 'x-group': 'Queue', 'x-advanced': true },
    cancelGraceS: int('Time a cancelled job gets to stop cleanly.', { default: 30, minimum: 5, maximum: 300, 'x-group': 'Queue', 'x-unit': 's', 'x-advanced': true }),
    historyRetentionDays: int('Finished jobs older than this are removed.', { default: 90, minimum: 7, maximum: 3650, 'x-group': 'Queue' }),
  }),
  section('languages', 'Languages', 'languages', 10, {
    nativeLanguage: str('Your language: target of the gloss and the natural translation.', { default: 'en', 'x-widget': 'language' }),
    learningLanguages: { type: 'array', items: ref('LearningLanguage'), default: [], description: 'Languages you are learning, in priority order.', 'x-widget': 'learning-languages' },
    flagAudioLanguages: bool('Also flag titles whose audio includes a learning language.', { default: true }),
  }, {
    LearningLanguage: object('LearningLanguage', { code: { type: 'string' }, transliteration: { type: 'boolean', default: true }, scheme: { anyOf: [{ type: 'string' }, { type: 'null' }], default: null } }, ['code']),
  }),
  section('media_management', 'Media Management', 'media_management', 10, {
    libraryRoots: { type: 'array', items: { type: 'string' }, default: [], description: 'Every path Parlarr accepts must be inside one of these folders.', 'x-widget': 'path-list' },
    pathMappings: { type: 'array', items: ref('PathMapping'), default: [], description: 'How paths reported by Sonarr, Radarr and Bazarr map to paths Parlarr sees.', 'x-widget': 'path-mappings' },
    filePattern: str('Name of the subtitle file next to the video.', { default: '{base}.{lang}.learn.ass', 'x-group': 'File naming' }),
    bothLayoutsPattern: str('Name used when both layouts are written; must contain {layout}.', { default: '{base}.{lang}.learn.{layout}.ass', 'x-group': 'File naming' }),
    srtFallback: bool('Also write a three-line SRT for players without ASS support.', { default: false, 'x-group': 'File naming' }),
    overwrite: choice(['never', 'own_files'], 'Parlarr never overwrites files it did not create.', { default: 'never', 'x-group': 'Files' }),
    deleteOutputsWithMedia: bool('Remove Parlarr\'s outputs when Sonarr or Radarr deletes the video.', { default: true, 'x-group': 'Files' }),
    workDirMaxGb: num('Size cap of the scratch space under /config/work.', { default: 5, minimum: 0.5, maximum: 500, 'x-unit': 'GB', 'x-group': 'Cleanup', 'x-advanced': true }),
    keepFailedWorkDays: int('Days to keep the work folder of a failed job.', { default: 7, minimum: 0, maximum: 90, 'x-group': 'Cleanup' }),
  }, { PathMapping: PATH_MAPPING }),
  section('sources', 'Sources', 'sources', 10, {
    priority: { type: 'array', items: ref('SourcePriorityItem'), description: 'Sources to try, in order.', 'x-widget': 'source-priority' },
    qualityGate: ref('QualityGateConfig', { description: 'Rejects subtitle tracks that lie about their content.', 'x-group': 'Track-quality gate' }),
    bilingualSplit: bool('Split bilingual tracks and keep the wanted language.', { default: true }),
    ocr: ref('OcrConfig', { 'x-group': 'OCR' }),
  }, {
    SourceKind: { type: 'string', enum: ['hybrid', 'embedded', 'sidecar', 'bazarr', 'whisper', 'ocr'] },
    SourcePriorityItem: object('SourcePriorityItem', { kind: ref('SourceKind'), enabled: { type: 'boolean' } }, ['kind', 'enabled']),
    QualityGateConfig: object('QualityGateConfig', {
      rejectForced: bool('Reject tracks marked forced.', { default: true }),
      rejectTitleKeywords: strings('Reject tracks whose title contains one of these words.', { default: ['forced', 'signs', 'songs', 'commentary'] }),
      minCueRatio: num('Minimum cue count compared with the most complete other track.', { default: 0.6, minimum: 0, maximum: 1 }),
      minCues: int('Minimum number of cues.', { default: 20, minimum: 0 }),
      minLanguageShare: num('Share of cues that must be in the target language.', { default: 0.7, minimum: 0, maximum: 1 }),
    }),
    OcrConfig: object('OcrConfig', {
      tesseractLanguages: { type: 'object', additionalProperties: { type: 'string' }, description: 'Override map from language code to Tesseract traineddata.', 'x-widget': 'key-value', 'x-advanced': true },
      minConfidence: int('Lines below this OCR confidence are dropped.', { default: 60, minimum: 0, maximum: 100 }),
      psm: int('Tesseract page segmentation mode.', { default: 6, minimum: 0, maximum: 13, 'x-advanced': true }),
    }),
  }),
  section('processing', 'Processing', 'sources', 20, {
    segmentation: ref('SegmentationConfig', { 'x-group': 'Processing' }),
    hallucination: ref('HallucinationConfig', { 'x-group': 'Processing' }),
  }, {
    SegmentationConfig: object('SegmentationConfig', {
      maxCharsPerLine: int('Line length limit.', { default: 42, minimum: 10, maximum: 200 }),
      maxLines: int('Lines per cue.', { default: 2, minimum: 1, maximum: 4 }),
      minDurationMs: int('Shortest cue.', { default: 1000, minimum: 0, maximum: 10000, 'x-unit': 'ms' }),
      maxDurationMs: int('Longest cue.', { default: 7000, minimum: 500, maximum: 60000, 'x-unit': 'ms' }),
    }),
    HallucinationConfig: object('HallucinationConfig', {
      noSpeechProb: num('Drop segments above this no-speech probability.', { default: 0.6, minimum: 0, maximum: 1 }),
      collapseRepeats: bool('Collapse exact back-to-back repeats.', { default: true }),
      junkPatterns: strings('Regular expressions of lines to drop.', { default: [], 'x-advanced': true }),
    }),
  }),
  section('transcription', 'Transcription', 'transcription', 10, {
    backend: choice(['remote', 'local', 'none'], 'Where speech recognition runs.', { default: 'remote' }),
    remote: ref('RemoteTranscriptionConfig', { 'x-show-if': { field: 'backend', equals: 'remote' } }),
    local: ref('LocalTranscriptionConfig', { 'x-show-if': { field: 'backend', equals: 'local' } }),
    vad: bool("faster-whisper's voice activity detection filter: skips silence before transcribing.", { default: true, 'x-show-if': { field: 'backend', equals: 'local' } }),
  }, {
    PathMapping: PATH_MAPPING,
    RemoteTranscriptionConfig: object('RemoteTranscriptionConfig', {
      baseUrl: str('Server root, e.g. http://mac.lan:8080.', { default: '' }),
      endpointPath: str('Path of the transcription endpoint.', { default: '/v1/audio/transcriptions', 'x-advanced': true }),
      apiKey: secret('Sent as Authorization: Bearer.'),
      model: str('Model name the server expects.', { default: 'whisper-1' }),
      languageHint: bool('Send the expected language.', { default: true }),
      prompt: str('Initial prompt for the model.', { default: '', 'x-widget': 'textarea', 'x-advanced': true }),
      timeoutS: int('Per request.', { default: 3600, minimum: 30, maximum: 14400, 'x-unit': 's', 'x-advanced': true }),
      uploadFormat: choice(['flac', 'opus'], 'Audio format of uploads (16 kHz mono).', { default: 'flac' }),
      maxUploadMb: int('Larger audio is split into chunks.', { default: 25, minimum: 1, maximum: 2000, 'x-unit': 'MB' }),
      extraFields: { type: 'object', additionalProperties: { type: 'string' }, description: 'Extra multipart fields for server-specific options, such as voice activity detection (speaches: vad_filter = true).', 'x-widget': 'key-value', 'x-advanced': true },
      sharedPath: bool('Send the media path instead of uploading audio.', { default: false, 'x-group': 'Shared path' }),
      sharedPathField: str('Multipart field that carries the path.', { default: 'file_path', 'x-group': 'Shared path', 'x-show-if': { field: 'remote.sharedPath', equals: true } }),
      sharedPathMappings: { type: 'array', items: ref('PathMapping'), description: 'Local paths → paths the server sees.', 'x-group': 'Shared path', 'x-widget': 'path-mappings', 'x-show-if': { field: 'remote.sharedPath', equals: true } },
      allowLinkLocal: bool('Allow link-local addresses (blocked by default).', { default: false, 'x-advanced': true }),
    }),
    LocalTranscriptionConfig: object('LocalTranscriptionConfig', {
      model: str('faster-whisper model, downloaded on first use.', { default: 'small' }),
      device: choice(['cpu', 'cuda', 'auto'], 'Where the model runs.', { default: 'cpu' }),
      beamSize: int('Beam size.', { default: 5, minimum: 1, maximum: 10, 'x-advanced': true }),
    }),
  }),
  section('translation', 'Translation', 'translation', 10, {
    anthropic: ref('AnthropicProviderConfig', { 'x-group': 'Anthropic' }),
    openaiCompatible: ref('OpenAICompatibleProviderConfig', { 'x-group': 'OpenAI-compatible' }),
    models: ref('TaskModels', { description: 'Model per task.', 'x-group': 'Models' }),
    temperature: num('Sampling temperature.', { default: 0.2, minimum: 0, maximum: 2, 'x-group': 'Requests' }),
    batchSize: int('Cues per request.', { default: 40, minimum: 5, maximum: 200, 'x-group': 'Requests' }),
    concurrency: int('Parallel batches per job.', { default: 2, minimum: 1, maximum: 16, 'x-group': 'Requests' }),
    requestTimeoutS: int('Per request.', { default: 300, minimum: 10, maximum: 1800, 'x-unit': 's', 'x-group': 'Requests', 'x-advanced': true }),
    referenceMode: bool('May consult native-language subtitles for the natural translation.', { default: false, 'x-group': 'Prompts' }),
    systemTemplate: str('System prompt ($variables are filled in per batch).', { default: DEFAULT_SYSTEM, 'x-widget': 'prompt', 'x-group': 'Prompts' }),
    userTemplate: str('User prompt of each batch.', { default: DEFAULT_USER, 'x-widget': 'prompt', 'x-group': 'Prompts' }),
    priceTable: { type: 'array', items: ref('ModelPrice'), description: 'Prices per million tokens, used for estimates and budgets.', 'x-widget': 'price-table', 'x-group': 'Costs' },
  }, {
    ProviderName: { type: 'string', enum: ['anthropic', 'openai_compatible'] },
    BaseUrl: { type: 'string' },
    AnthropicProviderConfig: object('AnthropicProviderConfig', {
      apiKey: secret('Anthropic API key.'),
      baseUrl: ref('BaseUrl', { default: 'https://api.anthropic.com' }),
      allowLinkLocal: bool('Allow link-local addresses.', { default: false, 'x-advanced': true }),
    }),
    OpenAICompatibleProviderConfig: object('OpenAICompatibleProviderConfig', {
      baseUrl: ref('BaseUrl', { default: '', description: 'e.g. http://ollama:11434/v1; /chat/completions is appended.', 'x-widget': 'openai-base-url' }),
      apiKey: secret('API key, if the server needs one.'),
      structuredOutput: choice(['auto', 'json_schema', 'tools', 'prompt'], 'How structured answers are requested.', { default: 'auto' }),
    }),
    ModelRef: MODEL_REF,
    TaskModels: object('TaskModels', {
      translation: ref('ModelRef'),
      fusion: { anyOf: [ref('ModelRef'), { type: 'null' }], default: null, description: 'Empty = the translation model.' },
      review: { anyOf: [ref('ModelRef'), { type: 'null' }], default: null, description: 'Empty = the translation model.' },
    }),
    ModelPrice: object('ModelPrice', {
      provider: ref('ProviderName'),
      model: { type: 'string', minLength: 1 },
      inputPerMtokUsd: { type: 'number', minimum: 0 },
      outputPerMtokUsd: { type: 'number', minimum: 0 },
      cachedInputPerMtokUsd: { anyOf: [{ type: 'number', minimum: 0 }, { type: 'null' }], default: null },
      cacheWritePerMtokUsd: { anyOf: [{ type: 'number', minimum: 0 }, { type: 'null' }], default: null },
    }, ['provider', 'model', 'inputPerMtokUsd', 'outputPerMtokUsd']),
  }),
  section('budgets', 'Budgets', 'translation', 30, {
    jobLimitUsd: { anyOf: [{ type: 'number', minimum: 0 }, { type: 'null' }], default: 10, description: 'A job pauses when it would cost more.', 'x-unit': 'USD', 'x-group': 'Budgets' },
    dailyLimitUsd: { anyOf: [{ type: 'number', minimum: 0 }, { type: 'null' }], default: 25, description: 'Spending cap per calendar day.', 'x-unit': 'USD', 'x-group': 'Budgets' },
    monthlyLimitUsd: { anyOf: [{ type: 'number', minimum: 0 }, { type: 'null' }], default: 200, description: 'Spending cap per calendar month.', 'x-unit': 'USD', 'x-group': 'Budgets' },
    pauseOnUnknownPrice: bool('Pause jobs whose model has no price.', { default: true, 'x-group': 'Budgets' }),
    autoResume: bool('Resume budget-paused jobs when the window resets.', { default: true, 'x-group': 'Budgets' }),
  }),
  section('transliteration', 'Transliteration', 'transliteration', 10, {
    flagDisagreements: bool('Flag cues where the model and the library disagree.', { default: true }),
    llmFallback: bool('Use the model\'s romanisation when no library is installed for a language.', { default: true }),
    stressMarks: bool('Cyrillic: carry stress marks into the romanisation.', { default: false }),
    vowelRestoration: choice(['llm', 'none'], 'Arabic and Hebrew: restore vowels before transliterating.', { default: 'llm' }),
  }),
  section('output_style', 'Output & Style', 'output_style', 10, {
    layout: ref('LayoutMode', { default: 'inline', description: 'Inline lines, word columns, or both files.' }),
    palette: { type: 'array', items: ref('HexColor'), minItems: 2, maxItems: 16, description: 'Word colours; each word and its gloss share a colour.', 'x-widget': 'palette', 'x-group': 'Colours' },
    naturalColor: ref('HexColor', { default: '#FFFFFF', description: 'Colour of the translation line.', 'x-widget': 'colour', 'x-group': 'Colours' }),
    outlineColor: ref('HexColor', { default: '#000000', 'x-widget': 'colour', 'x-group': 'Colours' }),
    sourceSize: int('', { default: 58, minimum: 10, maximum: 200, 'x-unit': 'px', 'x-group': 'Text' }),
    translitSize: int('', { default: 40, minimum: 10, maximum: 200, 'x-unit': 'px', 'x-group': 'Text' }),
    glossSize: int('', { default: 42, minimum: 10, maximum: 200, 'x-unit': 'px', 'x-group': 'Text' }),
    naturalSize: int('', { default: 46, minimum: 10, maximum: 200, 'x-unit': 'px', 'x-group': 'Text' }),
    sourceBold: bool('', { default: true, 'x-group': 'Text' }),
    glossItalic: bool('', { default: true, 'x-group': 'Text' }),
    outline: num('', { default: 3.5, minimum: 0, maximum: 20, 'x-unit': 'px', 'x-group': 'Text' }),
    shadow: num('', { default: 1.5, minimum: 0, maximum: 20, 'x-unit': 'px', 'x-group': 'Text' }),
    backingBox: bool('Draw a translucent box behind the text.', { default: false, 'x-group': 'Position and box' }),
    backingOpacity: num('', { default: 0.6, minimum: 0, maximum: 1, 'x-show-if': { field: 'backingBox', equals: true }, 'x-group': 'Position and box' }),
    marginV: int('', { default: 50, minimum: 0, maximum: 1080, 'x-unit': 'px', 'x-group': 'Position and box' }),
    marginH: int('', { default: 80, minimum: 0, maximum: 960, 'x-unit': 'px', 'x-group': 'Position and box' }),
    maxWidthPct: int('Column-row wrap width.', { default: 90, minimum: 50, maximum: 100, 'x-unit': '%', 'x-group': 'Position and box' }),
    spaceUnspacedScripts: bool('Put spaces between the words of Chinese, Japanese, Thai, Lao, Khmer and Burmese text so each coloured word stands apart.', { default: true, 'x-group': 'Text' }),
    fonts: { type: 'object', additionalProperties: ref('FontFamily'), propertyNames: ref('FontKey'), description: 'Font family per language code (e.g. he) or script (e.g. Arabic); the bundled Noto fonts are used otherwise.', 'x-widget': 'font-map', 'x-group': 'Fonts' },
    embedFonts: bool('Embed the used characters of each font in the .ass file, for players that do not have the fonts.', { default: false, 'x-group': 'Fonts' }),
    columnGapPx: int('Space between word columns in column layout.', { default: 28, minimum: 0, maximum: 400, 'x-unit': 'px', 'x-group': 'Column layout' }),
    rowGapPx: int('Space between wrapped rows in column layout.', { default: 12, minimum: 0, maximum: 400, 'x-unit': 'px', 'x-group': 'Column layout' }),
  }, {
    FontFamily: { type: 'string', pattern: '^[^{}\\\\,\\x00-\\x1f\\x7f]{1,100}$' },
    FontKey: { type: 'string', pattern: '^(?:[a-z]{2,3}|[A-Z][a-z]+)$' },
    HexColor: { type: 'string', pattern: '^#[0-9A-Fa-f]{6}$' },
    LayoutMode: { type: 'string', enum: ['inline', 'column', 'both'] },
  }),
  section('ui', 'UI', 'ui', 10, {
    theme: choice(['dark', 'light', 'auto'], 'Colour scheme of the web UI.', { default: 'dark' }),
    uiLanguage: str('Language of the web UI.', { default: 'en', 'x-widget': 'language' }),
    firstDayOfWeek: choice(['sunday', 'monday'], 'First column of calendars.', { default: 'monday', 'x-group': 'Dates' }),
    shortDateFormat: choice(['MMM D YYYY', 'DD MMM YYYY', 'MM/D/YYYY', 'MM/DD/YYYY', 'DD/MM/YYYY', 'YYYY-MM-DD'], 'Dates in tables.', { default: 'MMM D YYYY', 'x-group': 'Dates' }),
    longDateFormat: choice(['dddd, MMMM D YYYY', 'dddd, D MMMM YYYY'], 'Dates in details.', { default: 'dddd, MMMM D YYYY', 'x-group': 'Dates' }),
    timeFormat: choice(['12h', '24h'], 'Clock format.', { default: '24h', 'x-group': 'Dates' }),
    showRelativeDates: bool('Show "2 hours ago" instead of the date for recent times.', { default: true, 'x-group': 'Dates' }),
    libraryView: choice(['poster', 'table', 'overview'], 'Default view of the library.', { default: 'poster' }),
    colorImpairedMode: bool('Patterns and labels in addition to colours.', { default: false }),
  }),
];

export const TABS = ['general', 'languages', 'media_management', 'sources', 'transcription', 'translation', 'transliteration', 'output_style', 'connect', 'ui'];

export function mockSettingsSchema(sections: SectionSchema[] = SECTIONS): SettingsSchema {
  return { tabs: TABS, sections: structuredClone(sections) };
}

/** The schema as the server sends it under PARLARR_ANONYMOUS_USAGE=false: the setting is `readOnly` (brief D22). */
export function lockedUsageSchema(): SettingsSchema {
  const schema = mockSettingsSchema();
  const general = schema.sections.find((s) => s.name === 'general')?.schema as { properties: Record<string, JsonSchema> };
  general.properties.anonymousUsage = { ...general.properties.anonymousUsage, readOnly: true };
  return schema;
}

/** Saved values per section as `GET /settings/{section}` returns them (secrets masked). */
export function mockSectionValues(): Record<string, Values> {
  return structuredClone({
    general: {
      instanceName: 'Parlarr',
      authMethod: 'forms',
      authenticationRequired: 'disabledForLocalAddresses',
      sessionDays: 30,
      trustedProxies: ['172.18.0.1'],
      trustedForwarders: [],
      allowedHosts: ['parlarr.home.example'],
      corsAllowedOrigins: [],
      logLevel: null,
      backupIntervalDays: 7,
      backupRetentionDays: 28,
      updateCheck: true,
      anonymousUsage: true,
    },
    jobs: {
      maxConcurrentJobs: 2,
      probeWorkers: 2,
      ffmpegLimit: 2,
      transcriptionLimit: 1,
      translationLimit: 4,
      maxAttempts: 3,
      retryDelaysS: [60, 300, 1800],
      cancelGraceS: 30,
      historyRetentionDays: 90,
    },
    languages: {
      nativeLanguage: 'en',
      learningLanguages: [
        { code: 'fr', transliteration: true, scheme: null },
        { code: 'ja', transliteration: true, scheme: 'ja.hepburn' },
        { code: 'es', transliteration: true, scheme: null },
      ],
      flagAudioLanguages: true,
    },
    media_management: {
      libraryRoots: ['/media/movies', '/media/tv'],
      pathMappings: [{ remote: '/data/tv', local: '/media/tv' }],
      filePattern: '{base}.{lang}.learn.ass',
      bothLayoutsPattern: '{base}.{lang}.learn.{layout}.ass',
      srtFallback: false,
      overwrite: 'own_files',
      deleteOutputsWithMedia: true,
      workDirMaxGb: 5,
      keepFailedWorkDays: 7,
    },
    sources: {
      priority: [
        { kind: 'hybrid', enabled: true },
        { kind: 'embedded', enabled: true },
        { kind: 'sidecar', enabled: true },
        { kind: 'bazarr', enabled: true },
        { kind: 'whisper', enabled: true },
        { kind: 'ocr', enabled: false },
      ],
      qualityGate: { rejectForced: true, rejectTitleKeywords: ['forced', 'signs', 'songs', 'commentary'], minCueRatio: 0.6, minCues: 20, minLanguageShare: 0.7 },
      bilingualSplit: true,
      ocr: { tesseractLanguages: { zh: 'chi_sim' }, minConfidence: 60, psm: 6 },
    },
    processing: {
      segmentation: { maxCharsPerLine: 42, maxLines: 2, minDurationMs: 1000, maxDurationMs: 7000 },
      hallucination: { noSpeechProb: 0.6, collapseRepeats: true, junkPatterns: ['^\\W+$'] },
    },
    transcription: {
      backend: 'remote',
      remote: {
        baseUrl: 'http://whisper.lan:8080',
        endpointPath: '/v1/audio/transcriptions',
        apiKey: null,
        apiKeySet: true,
        model: 'large-v3-turbo',
        languageHint: true,
        prompt: '',
        timeoutS: 3600,
        uploadFormat: 'flac',
        maxUploadMb: 25,
        extraFields: {},
        sharedPath: false,
        sharedPathField: 'file_path',
        sharedPathMappings: [],
        allowLinkLocal: false,
      },
      local: { model: 'small', device: 'cpu', beamSize: 5 },
      vad: true,
    },
    translation: {
      anthropic: { apiKey: null, apiKeySet: true, baseUrl: 'https://api.anthropic.com', allowLinkLocal: false },
      openaiCompatible: { baseUrl: 'http://ollama.lan:11434/v1', apiKey: null, apiKeySet: false, structuredOutput: 'auto' },
      models: { translation: { provider: 'anthropic', model: 'claude-sonnet-example' }, fusion: null, review: { provider: 'openai_compatible', model: 'local-reviewer-8b' } },
      temperature: 0.2,
      batchSize: 40,
      concurrency: 2,
      requestTimeoutS: 300,
      referenceMode: false,
      systemTemplate: DEFAULT_SYSTEM,
      userTemplate: DEFAULT_USER,
      priceTable: [
        { provider: 'anthropic', model: 'claude-sonnet-example', inputPerMtokUsd: 3, outputPerMtokUsd: 15, cachedInputPerMtokUsd: 0.3, cacheWritePerMtokUsd: 3.75 },
        { provider: 'anthropic', model: 'claude-haiku-*', inputPerMtokUsd: 1, outputPerMtokUsd: 5, cachedInputPerMtokUsd: 0.1, cacheWritePerMtokUsd: null },
        { provider: 'openai_compatible', model: 'local-reviewer-8b', inputPerMtokUsd: 0, outputPerMtokUsd: 0, cachedInputPerMtokUsd: null, cacheWritePerMtokUsd: null },
      ],
    },
    budgets: { jobLimitUsd: 10, dailyLimitUsd: 25, monthlyLimitUsd: null, pauseOnUnknownPrice: true, autoResume: true },
    transliteration: { flagDisagreements: true, llmFallback: true, stressMarks: false, vowelRestoration: 'llm' },
    output_style: {
      layout: 'inline',
      palette: ['#7D91E4', '#D78205', '#00B1F9', '#FE632A', '#B975FF', '#1DAD00', '#FF4BC1', '#55FF00'],
      naturalColor: '#FFFFFF',
      outlineColor: '#000000',
      sourceSize: 58,
      translitSize: 40,
      glossSize: 42,
      naturalSize: 46,
      sourceBold: true,
      glossItalic: true,
      outline: 3.5,
      shadow: 1.5,
      backingBox: false,
      backingOpacity: 0.6,
      marginV: 50,
      marginH: 80,
      maxWidthPct: 90,
      spaceUnspacedScripts: true,
      fonts: { ja: 'Noto Sans CJK JP' },
      embedFonts: false,
      columnGapPx: 28,
      rowGapPx: 12,
    },
    ui: {
      theme: 'dark',
      uiLanguage: 'en',
      firstDayOfWeek: 'monday',
      shortDateFormat: 'MMM D YYYY',
      longDateFormat: 'dddd, MMMM D YYYY',
      timeFormat: '24h',
      showRelativeDates: true,
      libraryView: 'poster',
      colorImpairedMode: false,
    },
  } as Record<string, Values>);
}

/** `GET /languages` (a subset of the backend table). */
export const MOCK_LANGUAGES = [
  { code: 'en', name: 'English', nativeName: 'English', iso639_2b: 'eng', iso639_3: 'eng', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'fr', name: 'French', nativeName: 'français', iso639_2b: 'fre', iso639_3: 'fra', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'es', name: 'Spanish', nativeName: 'español', iso639_2b: 'spa', iso639_3: 'spa', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'de', name: 'German', nativeName: 'Deutsch', iso639_2b: 'ger', iso639_3: 'deu', script: 'Latin', rtl: false, needsTransliteration: false },
  { code: 'ja', name: 'Japanese', nativeName: '日本語', iso639_2b: 'jpn', iso639_3: 'jpn', script: 'Han', rtl: false, needsTransliteration: true },
  { code: 'ko', name: 'Korean', nativeName: '한국어', iso639_2b: 'kor', iso639_3: 'kor', script: 'Hangul', rtl: false, needsTransliteration: true },
  { code: 'ru', name: 'Russian', nativeName: 'русский', iso639_2b: 'rus', iso639_3: 'rus', script: 'Cyrillic', rtl: false, needsTransliteration: true },
  { code: 'ar', name: 'Arabic', nativeName: 'العربية', iso639_2b: 'ara', iso639_3: 'ara', script: 'Arabic', rtl: true, needsTransliteration: true },
];
