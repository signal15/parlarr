import type { TFunction } from 'i18next';

/**
 * JSON Schema handling for the settings forms (03-ui.md §7). Pure functions: the renderer, the
 * validation, the save payload and the Connect tab all walk a section schema the same way.
 */

export type Values = Record<string, unknown>;

export interface ShowIf {
  field: string;
  equals: unknown;
}

/** The keywords and `x-*` hints of 01-architecture.md §6.1 that the renderer understands. */
export interface JsonSchema {
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  const?: unknown;
  anyOf?: JsonSchema[];
  $ref?: string;
  $defs?: Record<string, JsonSchema>;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  items?: JsonSchema;
  additionalProperties?: boolean | JsonSchema;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  minItems?: number;
  maxItems?: number;
  uniqueItems?: boolean;
  format?: string;
  writeOnly?: boolean;
  /** Set by the server when the environment fixes the value (`general.anonymousUsage`, brief D22). */
  readOnly?: boolean;
  'x-widget'?: string;
  'x-group'?: string;
  'x-advanced'?: boolean;
  'x-restart'?: boolean;
  'x-show-if'?: ShowIf;
  'x-unit'?: string;
  'x-secret'?: boolean;
  'x-title'?: string;
  /** Settings section name, on the root schema of a section. */
  'x-section'?: string;
}

export type FieldKind = 'secret' | 'enum' | 'string' | 'integer' | 'number' | 'boolean' | 'array' | 'object' | 'map' | 'unsupported';

const isObject = (value: unknown): value is Values => typeof value === 'object' && value !== null && !Array.isArray(value);

/** Follows `$ref` into the root's `$defs`; keys next to the `$ref` (description, default, x-*) win. */
export function deref(schema: JsonSchema, root: JsonSchema): JsonSchema {
  let current = schema;
  for (let depth = 0; current.$ref && depth < 16; depth++) {
    const { $ref, ...rest } = current;
    current = { ...root.$defs?.[$ref.slice($ref.lastIndexOf('/') + 1)], ...rest };
  }
  return current;
}

/**
 * Resolves a property: `$ref`s, `anyOf: [X, {type: null}]` (X, nullable) and `anyOf` of `const`s
 * (an enum). The outer keys (title, default, x-*) are kept on the result.
 */
export function resolve(schema: JsonSchema, root: JsonSchema): { schema: JsonSchema; nullable: boolean } {
  const outer = deref(schema, root);
  if (!outer.anyOf) return { schema: outer, nullable: false };
  const { anyOf, ...keys } = outer;
  const options = anyOf.map((option) => deref(option, root)).filter((option) => option.type !== 'null');
  const nullable = options.length < anyOf.length;
  if (options.length === 1) return { schema: { ...options[0], ...keys }, nullable };
  if (options.length > 1 && options.every((option) => 'const' in option)) {
    return { schema: { type: typeof options[0].const, ...keys, enum: options.map((option) => option.const) }, nullable };
  }
  return { schema: outer, nullable };
}

export function kindOf(schema: JsonSchema): FieldKind {
  if (schema['x-secret'] || schema.writeOnly || schema.format === 'password') return 'secret';
  if (schema.enum) return 'enum';
  switch (schema.type) {
    case 'string':
    case 'integer':
    case 'number':
    case 'boolean':
      return schema.type;
    case 'array':
      return schema.items ? 'array' : 'unsupported';
    case 'object':
      if (schema.properties) return 'object';
      return schema.additionalProperties ? 'map' : 'unsupported';
    default:
      return 'unsupported';
  }
}

/**
 * Widget a field gets without (or with an unknown) `x-widget`: `key-value` for string maps,
 * `string-list` for arrays of strings or numbers (03-ui.md §7.2).
 */
export function impliedWidget(schema: JsonSchema, root: JsonSchema): string | undefined {
  const kind = kindOf(schema);
  if (kind === 'map') return 'key-value';
  const item = kind === 'array' && schema.items ? resolve(schema.items, root).schema : undefined;
  if (item && !item.enum && (item.type === 'string' || item.type === 'integer' || item.type === 'number')) return 'string-list';
  return undefined;
}

export const joinPath = (base: string, key: string | number): string => (base ? `${base}.${key}` : String(key));

export function getAt(value: unknown, path: string): unknown {
  if (!path) return value;
  let current = value;
  for (const key of path.split('.')) {
    if (current === null || typeof current !== 'object') return undefined;
    current = (current as Values)[key];
  }
  return current;
}

/** Immutable set; array indexes are path segments ("priceTable.2.model"). */
export function setAt<T>(root: T, path: string, next: unknown): T {
  if (!path) return next as T;
  const [head, ...tail] = path.split('.');
  const rest = tail.join('.');
  if (Array.isArray(root)) {
    const copy = [...root];
    copy[Number(head)] = setAt(root[Number(head)], rest, next);
    return copy as T;
  }
  const object: Values = isObject(root) ? root : {};
  return { ...object, [head]: setAt(object[head], rest, next) } as T;
}

export const sameValue = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);

/** `x-show-if`: the sibling path (relative to the section root) must equal the value. */
export function shown(schema: JsonSchema, values: Values): boolean {
  const rule = schema['x-show-if'];
  return !rule || sameValue(getAt(values, rule.field), rule.equals);
}

/** Value for a new array row, an enabled nullable object or a missing nested object. */
export function initialValue(raw: JsonSchema, root: JsonSchema): unknown {
  const { schema, nullable } = resolve(raw, root);
  if (schema.default !== undefined) return structuredClone(schema.default);
  if (nullable) return null;
  if (schema.enum) return schema.enum[0];
  switch (kindOf(schema)) {
    case 'object':
      return Object.fromEntries(Object.entries(schema.properties ?? {}).map(([key, prop]) => [key, initialValue(prop, root)]));
    case 'array':
      return [];
    case 'map':
      return {};
    case 'boolean':
      return false;
    case 'integer':
    case 'number':
      return schema.minimum ?? 0;
    case 'string':
      return '';
    default:
      return null;
  }
}

/** Fields of an object schema split into fieldsets: ungrouped first, then groups in order of first use. */
export function groupFields(properties: Record<string, JsonSchema>, root: JsonSchema): { group: string | null; keys: string[] }[] {
  const groups = new Map<string | null, string[]>([[null, []]]);
  for (const key of Object.keys(properties)) {
    const group = resolve(properties[key], root).schema['x-group'] ?? null;
    groups.set(group, [...(groups.get(group) ?? []), key]);
  }
  return [...groups].filter(([, keys]) => keys.length > 0).map(([group, keys]) => ({ group, keys }));
}

/**
 * Visits every field that is shown (x-show-if true; x-advanced only when `showAdvanced`), depth
 * first, with its dotted path, resolved schema and current value.
 */
export function walk(
  root: JsonSchema,
  values: Values,
  showAdvanced: boolean,
  visit: (path: string, schema: JsonSchema, value: unknown, nullable: boolean, required: boolean) => void,
): void {
  const object = (schema: JsonSchema, base: string, value: unknown) => {
    for (const [key, prop] of Object.entries(schema.properties ?? {})) {
      const { schema: s, nullable } = resolve(prop, root);
      if (!shown(s, values) || (s['x-advanced'] && !showAdvanced)) continue;
      field(joinPath(base, key), s, isObject(value) ? value[key] : undefined, nullable, schema.required?.includes(key) ?? false);
    }
  };
  const field = (path: string, s: JsonSchema, value: unknown, nullable: boolean, required: boolean) => {
    visit(path, s, value, nullable, required);
    const kind = kindOf(s);
    if (kind === 'object' && isObject(value)) object(s, path, value);
    if (kind === 'array' && Array.isArray(value) && s.items) {
      const item = resolve(s.items, root).schema;
      if (kindOf(item) === 'object') value.forEach((row, i) => isObject(row) && object(item, joinPath(path, i), row));
    }
  };
  object(root, '', values);
}

/** Client-side checks of 03-ui.md §7.2 for the shown fields: `{ path: message }`. */
export function validate(root: JsonSchema, values: Values, showAdvanced: boolean, t: TFunction): Record<string, string> {
  const errors: Record<string, string> = {};
  walk(root, values, showAdvanced, (path, s, value, nullable, required) => {
    const kind = kindOf(s);
    const fail = (rule: string, params: Record<string, unknown> = {}) => {
      errors[path] ??= t(`settings:validation.${rule}`, params);
    };
    if (kind === 'secret') return; // write-only: empty means "keep the stored value"
    if (value === undefined || value === null) {
      if (required || (!nullable && (kind === 'integer' || kind === 'number'))) fail('required');
      return;
    }
    if (value === '' && required) fail('required');
    if (typeof value === 'string') {
      if (s.minLength !== undefined && value.length < s.minLength) fail('minLength', { count: s.minLength });
      if (s.maxLength !== undefined && value.length > s.maxLength) fail('maxLength', { count: s.maxLength });
      if (s.pattern && value && !new RegExp(s.pattern, 'u').test(value)) fail('pattern');
    }
    if (typeof value === 'number') {
      if (kind === 'integer' && !Number.isInteger(value)) fail('integer');
      if (s.minimum !== undefined && value < s.minimum) fail('minimum', { value: s.minimum });
      if (s.maximum !== undefined && value > s.maximum) fail('maximum', { value: s.maximum });
      if (s.exclusiveMinimum !== undefined && value <= s.exclusiveMinimum) fail('exclusiveMinimum', { value: s.exclusiveMinimum });
      if (s.exclusiveMaximum !== undefined && value >= s.exclusiveMaximum) fail('exclusiveMaximum', { value: s.exclusiveMaximum });
    }
    if (Array.isArray(value)) {
      if (s.minItems !== undefined && value.length < s.minItems) fail('minItems', { count: s.minItems });
      if (s.maxItems !== undefined && value.length > s.maxItems) fail('maxItems', { count: s.maxItems });
      if (s.uniqueItems && new Set(value.map((v) => JSON.stringify(v))).size < value.length) fail('uniqueItems');
    }
  });
  return errors;
}

/**
 * Body for PUT and Test (03-ui.md §7.4, 01 §7): the full object with untouched secrets (`null`)
 * omitted, cleared secrets as `""`, typed ones as typed, and the `<field>Set` flags removed.
 */
export function toPayload(schema: JsonSchema, root: JsonSchema, value: unknown): unknown {
  const s = resolve(schema, root).schema;
  if (Array.isArray(value) && s.items) return value.map((item) => toPayload(s.items as JsonSchema, root, item));
  const properties = s.properties;
  if (!isObject(value) || !properties) return value;
  const secrets = new Set(Object.keys(properties).filter((key) => kindOf(resolve(properties[key], root).schema) === 'secret'));
  const out: Values = {};
  for (const [key, item] of Object.entries(value)) {
    if (key.endsWith('Set') && secrets.has(key.slice(0, -3))) continue;
    if (secrets.has(key)) {
      if (item !== null && item !== undefined) out[key] = item;
    } else {
      out[key] = properties[key] ? toPayload(properties[key], root, item) : item;
    }
  }
  return out;
}

/** Paths of the `x-restart` fields (all of them, shown or not). */
export function restartPaths(root: JsonSchema): string[] {
  const paths: string[] = [];
  const object = (schema: JsonSchema, base: string, depth: number) => {
    for (const [key, prop] of Object.entries(schema.properties ?? {})) {
      const s = resolve(prop, root).schema;
      if (s['x-restart']) paths.push(joinPath(base, key));
      else if (kindOf(s) === 'object' && depth < 8) object(s, joinPath(base, key), depth + 1);
    }
  };
  object(root, '', 0);
  return paths;
}

/** i18n path of a field: the dotted path without array indexes ("priceTable.model"). */
export const labelPath = (path: string): string =>
  path
    .split('.')
    .filter((key) => !/^\d+$/.test(key))
    .join('.');

/** "instanceName" → "Instance name". */
export function humanize(key: string): string {
  const words = key.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ').toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "Track-quality gate" → "trackQualityGate" (i18n key of an `x-group`). */
export function slug(text: string): string {
  const [first = '', ...rest] = text.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  return first.toLowerCase() + rest.map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase()).join('');
}

/**
 * Label after i18n (03-ui.md §10): the schema `title` when someone wrote one; Pydantic's generated
 * titles ("Instancename", "RemoteTranscriptionConfig") have no spaces, so those become the key.
 */
export function fieldLabel(t: TFunction, prefix: string, path: string, schema: JsonSchema): string {
  const key = path.slice(path.lastIndexOf('.') + 1);
  const fallback = schema.title && /\s/.test(schema.title) ? schema.title : humanize(/^\d+$/.test(key) ? path : key);
  return t(`${prefix}.${labelPath(path)}.label`, { defaultValue: fallback });
}

export function fieldHelp(t: TFunction, prefix: string, path: string, schema: JsonSchema): string {
  return t(`${prefix}.${labelPath(path)}.help`, { defaultValue: schema.description ?? '' });
}

export function optionLabel(t: TFunction, prefix: string, path: string, value: unknown): string {
  return t(`${prefix}.${labelPath(path)}.options.${String(value)}`, { defaultValue: String(value) });
}

export function groupLabel(t: TFunction, prefix: string, group: string): string {
  return t(`${prefix}.groups.${slug(group)}`, { defaultValue: group });
}

/**
 * Splits 422 field errors into those a shown field displays (the field itself, or a shown list,
 * map or widget that owns the path) and the rest, which the section alert lists.
 */
export function placeErrors(errors: Record<string, string>, visible: Map<string, boolean>): { placed: Record<string, string>; unplaced: string[] } {
  const placed: Record<string, string> = {};
  const unplaced: string[] = [];
  for (const [path, message] of Object.entries(errors)) {
    const segments = path.split('.');
    const owned = segments.slice(0, -1).some((_, i) => visible.get(segments.slice(0, i + 1).join('.')) === true);
    if (path && (visible.has(path) || owned)) placed[path] = message;
    else unplaced.push(path ? `${path}: ${message}` : message);
  }
  return { placed, unplaced };
}

/** Shown field paths → whether the field owns the paths below it (anything but a nested object). */
export function visiblePaths(root: JsonSchema, values: Values, showAdvanced: boolean): Map<string, boolean> {
  const paths = new Map<string, boolean>();
  walk(root, values, showAdvanced, (path, schema) => paths.set(path, kindOf(schema) !== 'object'));
  return paths;
}

/** The error of a field, or the first one under it (widgets own their sub-fields). */
export function errorAt(errors: Record<string, string>, path: string): string | undefined {
  if (errors[path]) return errors[path];
  const nested = Object.keys(errors).find((key) => key.startsWith(`${path}.`));
  return nested && errors[nested];
}
