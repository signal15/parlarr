type JsonSchema = Record<string, unknown>;
import type { BazarrCommandInfo, CheckResult, ConnectionKindSchema, ConnectionResource, RootFolderResource, WebhookInfo } from '../types';

/**
 * Connection kinds and invented connections for the Connect tab (02-contracts.md §11.1, §13.2),
 * shared by Vitest and the Playwright mocks. Host names and keys are made up (D18).
 */

const secret = (description: string): JsonSchema => ({
  anyOf: [{ type: 'string', format: 'password', writeOnly: true }, { type: 'null' }],
  default: null,
  description,
  'x-secret': true,
});
const linkLocal: JsonSchema = { type: 'boolean', default: false, description: 'Allow link-local addresses.', 'x-advanced': true };
const events: Record<string, JsonSchema> = {
  onJobCompleted: { type: 'boolean', default: true, 'x-group': 'Events' },
  onJobFailed: { type: 'boolean', default: true, 'x-group': 'Events' },
  onBudgetCap: { type: 'boolean', default: true, 'x-group': 'Events' },
  onNewRecommendations: { type: 'boolean', default: false, 'x-group': 'Events' },
  onModelRetirement: { type: 'boolean', default: true, 'x-group': 'Events' },
};
const pathMappings: JsonSchema = {
  type: 'array',
  items: { $ref: '#/$defs/PathMapping' },
  default: [],
  description: 'Local paths → paths the media server sees.',
  'x-widget': 'path-mappings',
};
const PATH_MAPPING: JsonSchema = { type: 'object', properties: { remote: { type: 'string' }, local: { type: 'string' } }, required: ['remote', 'local'] };

const arr = (title: string): JsonSchema => ({
  title: `${title}Config`,
  type: 'object',
  properties: {
    baseUrl: { type: 'string', default: '', description: `${title} address, e.g. http://${title.toLowerCase()}.lan:${title === 'Sonarr' ? 8989 : 7878}.` },
    apiKey: secret(`Settings → General → API Key in ${title}.`),
    syncEnabled: { type: 'boolean', default: true, description: 'Import the library from this server.' },
    rescanAfterWrite: { type: 'boolean', default: true, description: 'Ask the server to rescan after writing a subtitle.' },
    tagsFilter: { type: 'array', items: { type: 'string' }, default: [], description: 'Sync only titles with one of these tags; empty = all.', 'x-widget': 'string-list' },
    allowLinkLocal: linkLocal,
  },
  required: ['baseUrl'],
});

export const MOCK_KINDS: ConnectionKindSchema[] = [
  { kind: 'sonarr', category: 'library', title: 'Sonarr', schema: arr('Sonarr') as Record<string, unknown> },
  { kind: 'radarr', category: 'library', title: 'Radarr', schema: arr('Radarr') as Record<string, unknown> },
  {
    kind: 'bazarr',
    category: 'subtitles',
    title: 'Bazarr',
    schema: {
      title: 'BazarrConfig',
      type: 'object',
      properties: {
        baseUrl: { type: 'string', default: '', description: 'Bazarr address.' },
        apiKey: secret('Settings → General → API Key in Bazarr.'),
        searchOnMissing: { type: 'boolean', default: true, description: 'Ask Bazarr for a subtitle when none is found.' },
        allowLinkLocal: linkLocal,
      },
    },
  },
  {
    kind: 'jellyfin',
    category: 'media_server',
    title: 'Jellyfin',
    schema: {
      title: 'JellyfinConfig',
      type: 'object',
      properties: { baseUrl: { type: 'string', default: '' }, apiKey: secret('Jellyfin API key.'), pathMappings, allowLinkLocal: linkLocal },
      $defs: { PathMapping: PATH_MAPPING },
    },
  },
  {
    kind: 'plex',
    category: 'media_server',
    title: 'Plex',
    schema: {
      title: 'PlexConfig',
      type: 'object',
      properties: { baseUrl: { type: 'string', default: '' }, token: secret('Plex token.'), pathMappings, allowLinkLocal: linkLocal },
      $defs: { PathMapping: PATH_MAPPING },
    },
  },
  {
    kind: 'ntfy',
    category: 'notification',
    title: 'ntfy',
    schema: {
      title: 'NtfyConfig',
      type: 'object',
      properties: {
        serverUrl: { type: 'string', default: 'https://ntfy.sh' },
        topic: { type: 'string', minLength: 1 },
        accessToken: secret('Access token for protected topics.'),
        priority: { type: 'integer', default: 3, minimum: 1, maximum: 5 },
        ...events,
        allowLinkLocal: linkLocal,
      },
      required: ['topic'],
    },
  },
  {
    kind: 'email',
    category: 'notification',
    title: 'Email',
    schema: {
      title: 'EmailConfig',
      type: 'object',
      properties: {
        smtpHost: { type: 'string' },
        smtpPort: { type: 'integer', default: 587, minimum: 1, maximum: 65535 },
        security: { type: 'string', enum: ['starttls', 'ssl', 'none'], default: 'starttls' },
        username: { type: 'string', default: '' },
        password: secret('SMTP password.'),
        fromAddress: { type: 'string' },
        toAddresses: { type: 'array', items: { type: 'string' }, default: [] },
        ...events,
        allowLinkLocal: linkLocal,
      },
      required: ['smtpHost', 'fromAddress'],
    },
  },
];

export function mockConnections(): ConnectionResource[] {
  const at = '2026-01-10T09:30:00Z';
  return structuredClone([
    {
      id: 1,
      kind: 'sonarr',
      category: 'library',
      name: 'Sonarr',
      enabled: true,
      config: { baseUrl: 'http://sonarr.lan:8989', apiKey: null, apiKeySet: true, syncEnabled: true, rescanAfterWrite: true, tagsFilter: [], allowLinkLocal: false },
      createdAt: at,
      updatedAt: at,
    },
    {
      id: 2,
      kind: 'radarr',
      category: 'library',
      name: 'Radarr 4K',
      enabled: false,
      config: { baseUrl: 'http://radarr4k.lan:7878', apiKey: null, apiKeySet: true, syncEnabled: true, rescanAfterWrite: true, tagsFilter: ['learn'], allowLinkLocal: false },
      createdAt: at,
      updatedAt: at,
    },
    {
      id: 3,
      kind: 'jellyfin',
      category: 'media_server',
      name: 'Living room Jellyfin',
      enabled: true,
      config: { baseUrl: 'http://jellyfin.lan:8096', apiKey: null, apiKeySet: false, pathMappings: [{ remote: '/data/tv', local: '/media/tv' }], allowLinkLocal: false },
      createdAt: at,
      updatedAt: at,
    },
    {
      id: 4,
      kind: 'ntfy',
      category: 'notification',
      name: 'Phone',
      enabled: true,
      config: {
        serverUrl: 'https://ntfy.example.org',
        topic: 'parlarr-jobs',
        accessToken: null,
        accessTokenSet: true,
        priority: 3,
        onJobCompleted: true,
        onJobFailed: true,
        onBudgetCap: true,
        onNewRecommendations: false,
        onModelRetirement: true,
        allowLinkLocal: false,
      },
      createdAt: at,
      updatedAt: at,
    },
  ]);
}

export function mockWebhook(id: number, apiKey: string): WebhookInfo {
  const kind = id === 2 ? 'radarr' : 'sonarr';
  return {
    url: `http://parlarr.lan:9797/api/v1/webhook/${kind}?apikey=${apiKey}`,
    events: ['On Import', 'On Upgrade', 'On Rename', 'On File Delete'],
    instructions: `In ${kind === 'sonarr' ? 'Sonarr' : 'Radarr'}: Settings → Connect → + → Webhook. Paste the URL, method POST, and tick the events above.`,
  };
}

export const MOCK_ROOT_FOLDERS: RootFolderResource[] = [
  { path: '/tv', localPath: '/media/tv', accessible: true, readable: true, writable: true, inLibraryRoots: true },
  { path: '/tv-kids', localPath: '/media/tv-kids', accessible: true, readable: true, writable: true, inLibraryRoots: false },
  { path: '/archive/tv', localPath: null, accessible: false, readable: false, writable: false, inLibraryRoots: false },
  // Sonarr reaches it, but the mapped local path is not mounted in Parlarr's container (issue #7).
  { path: '/anime', localPath: '/media/anime', accessible: true, readable: false, writable: false, inLibraryRoots: false },
  // Parlarr can read it but cannot write subtitles into it.
  { path: '/tv-shared', localPath: '/media/tv-shared', accessible: true, readable: true, writable: false, inLibraryRoots: false },
];

/** The save warning when library roots are missing or read-only (`POST /settings/media_management/test`). */
export const MOCK_ROOTS_WARNING: CheckResult = {
  ok: false,
  message: "/media/movies does not exist inside Parlarr's container; Parlarr cannot write to /media/tv. Library roots are paths as Parlarr sees them: mount the media at that path in Parlarr's container and give the user Parlarr runs as (PUID and PGID) read and write access.",
  details: {},
};

export function mockBazarrCommand(apiKey: string): BazarrCommandInfo {
  return {
    command: `sh -c 'curl -fsS -X POST "$0" --data-urlencode "video=$1" --data-urlencode "subtitle=$2" --data-urlencode "language=$3" --data-urlencode "language3=$4" --data-urlencode "provider=$5" -o /dev/null' "http://parlarr.lan:9797/api/v1/webhook/bazarr?apikey=${apiKey}" {{episode}} {{subtitles}} {{subtitles_language_code2}} {{subtitles_language_code3}} {{provider}}`,
    variables: ['{{episode}}', '{{subtitles}}', '{{subtitles_language_code2}}', '{{subtitles_language_code3}}', '{{provider}}'],
    instructions: 'In Bazarr: Settings → Subtitles → Post-Processing. Turn on "Use Custom Post-Processing" and paste the command.',
  };
}
