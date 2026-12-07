import type { components } from '../../api/schema';
import type { Api } from '../../api/shell-types';

/**
 * API models of the Settings pages. Generated types where the backend already publishes them;
 * for routes of PRs that have not merged yet (connections PR-12, filesystem PR-10, Bazarr PR-13,
 * transliteration PR-22) the 02-contracts.md §13.2 shape stands in until `make types` brings the
 * generated one, which then replaces it without a code change.
 */
type Schemas = components['schemas'];

export type SettingsSchema = Schemas['SettingsSchema'];
export type SectionSchema = Schemas['SectionSchema'];
export type CheckResult = Schemas['CheckResult'];
export type LanguageResource = Schemas['LanguageResource'];
export type SystemStatus = Schemas['SystemStatus'];
export type CredentialsUpdate = Schemas['CredentialsUpdate'];
export type ApiKeyResponse = Schemas['ApiKeyResponse'];

export type ConnectionCategory = 'library' | 'subtitles' | 'media_server' | 'notification';

export type ConnectionKindSchema = Api<
  'ConnectionKindSchema',
  { kind: string; category: string; title: string; schema: Record<string, unknown> }
>;

export type ConnectionResource = Api<
  'ConnectionResource',
  {
    id: number;
    kind: string;
    category: string;
    name: string;
    enabled: boolean;
    config: Record<string, unknown>;
    createdAt: string;
    updatedAt: string;
  }
>;

export type ConnectionCreate = Api<
  'ConnectionCreate',
  { kind: string; name: string; enabled?: boolean; config: Record<string, unknown> }
>;

export type ConnectionUpdate = Api<'ConnectionUpdate', { name: string; enabled: boolean; config: Record<string, unknown> }>;

export type ConnectionTestRequest = Api<
  'ConnectionTestRequest',
  { id?: number | null; kind: string; config: Record<string, unknown> }
>;

export type RootFolderResource = Api<
  'RootFolderResource',
  { path: string; localPath: string | null; accessible: boolean; readable: boolean; writable: boolean; inLibraryRoots: boolean }
>;

export type WebhookInfo = Api<'WebhookInfo', { url: string; events: string[]; instructions: string }>;

export type BazarrCommandInfo = Api<'BazarrCommandInfo', { command: string; variables: string[]; instructions: string }>;

export type FilesystemEntry = Api<
  'FilesystemEntry',
  { name: string; path: string; type: 'directory' | 'video'; size: number | null }
>;

export type FilesystemListing = Api<
  'FilesystemListing',
  { path: string | null; parent: string | null; entries: FilesystemEntry[] }
>;

export type LanguageSchemes = Api<
  'LanguageSchemes',
  {
    language: string;
    name: string;
    needsTransliteration: boolean;
    available: boolean;
    missingExtra: string | null;
    defaultScheme: string | null;
    schemes: Record<string, unknown>[];
  }
>;
