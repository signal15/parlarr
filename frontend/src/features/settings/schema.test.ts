import { describe, expect, it } from 'vitest';
import i18n from '../../i18n';
import { SECTIONS } from './fixtures/schema';
import { hostOf, isPublicHost } from './privacy';
import {
  deref,
  errorAt,
  fieldLabel,
  getAt,
  groupFields,
  humanize,
  impliedWidget,
  initialValue,
  kindOf,
  labelPath,
  placeErrors,
  resolve,
  restartPaths,
  setAt,
  shown,
  slug,
  toPayload,
  validate,
  visiblePaths,
  type JsonSchema,
} from './schema';
import { exampleName } from './tabs/media_management';
import { templateVariables } from './widgets/prompt';

const t = i18n.t.bind(i18n);
const at = (schema: JsonSchema, path: string) => getAt(schema, path) as JsonSchema;
const root = (name: string) => SECTIONS.find((s) => s.name === name)?.schema as JsonSchema;

describe('schema resolution', () => {
  const transcription = root('transcription');
  const translation = root('translation');

  it('follows $ref and keeps the keys next to it', () => {
    const remote = deref(at(transcription, 'properties.remote'), transcription);
    expect(remote.type).toBe('object');
    expect(remote['x-show-if']).toEqual({ field: 'backend', equals: 'remote' });
    const baseUrl = deref(at(translation, '$defs.AnthropicProviderConfig.properties.baseUrl'), translation);
    expect(baseUrl).toMatchObject({ type: 'string', default: 'https://api.anthropic.com' });
  });

  it('unwraps nullable anyOf and anyOf of consts', () => {
    const fusion = resolve(at(translation, '$defs.TaskModels.properties.fusion'), translation);
    expect(fusion.nullable).toBe(true);
    expect(fusion.schema.properties).toHaveProperty('model');
    expect(fusion.schema.description).toBe('Empty = the translation model.');
    const consts = resolve({ anyOf: [{ const: 'a' }, { const: 'b' }], default: 'a' }, {});
    expect(consts).toEqual({ schema: { type: 'string', default: 'a', enum: ['a', 'b'] }, nullable: false });
  });

  it('classifies field kinds and implied widgets', () => {
    const apiKey = resolve(at(transcription, '$defs.RemoteTranscriptionConfig.properties.apiKey'), transcription).schema;
    expect(kindOf(apiKey)).toBe('secret');
    expect(kindOf({ type: 'string', enum: ['x'] })).toBe('enum');
    expect(kindOf({ type: 'object', additionalProperties: { type: 'string' } })).toBe('map');
    expect(kindOf({ type: 'array' })).toBe('unsupported');
    expect(kindOf({ type: 'object' })).toBe('unsupported');
    expect(kindOf({})).toBe('unsupported');
    expect(impliedWidget({ type: 'array', items: { type: 'integer' } }, {})).toBe('string-list');
    expect(impliedWidget({ type: 'object', additionalProperties: true }, {})).toBe('key-value');
    expect(impliedWidget({ type: 'array', items: { type: 'object', properties: {} } }, {})).toBeUndefined();
    expect(impliedWidget({ type: 'array', items: { type: 'string', enum: ['a'] } }, {})).toBeUndefined();
  });
});

describe('paths', () => {
  it('reads and writes dotted paths immutably, arrays included', () => {
    const value = { a: { b: [{ c: 1 }, { c: 2 }] } };
    expect(getAt(value, 'a.b.1.c')).toBe(2);
    expect(getAt(value, 'a.x.y')).toBeUndefined();
    expect(getAt(value, '')).toBe(value);
    const next = setAt(value, 'a.b.1.c', 3);
    expect(next.a.b[1].c).toBe(3);
    expect(value.a.b[1].c).toBe(2);
    expect(Array.isArray(next.a.b)).toBe(true);
    expect(setAt({}, 'x.y', true)).toEqual({ x: { y: true } });
    expect(setAt(1, '', 2)).toBe(2);
  });

  it('builds i18n paths and labels', () => {
    expect(labelPath('priceTable.2.model')).toBe('priceTable.model');
    expect(humanize('instanceName')).toBe('Instance name');
    expect(humanize('max_upload_mb')).toBe('Max upload mb');
    expect(slug('Track-quality gate')).toBe('trackQualityGate');
    expect(slug('OpenAI-compatible')).toBe('openaiCompatible');
    // i18n wins; then a hand-written title; Pydantic's generated titles fall back to the key.
    expect(fieldLabel(t, 'settings:transcription', 'remote.baseUrl', {})).toBe('Server URL');
    expect(fieldLabel(t, 'settings:x', 'someField', { title: 'Somefield' })).toBe('Some field');
    expect(fieldLabel(t, 'settings:x', 'someField', { title: 'A hand title' })).toBe('A hand title');
  });
});

describe('form logic', () => {
  it('x-show-if compares the sibling path', () => {
    expect(shown({ 'x-show-if': { field: 'remote.sharedPath', equals: true } }, { remote: { sharedPath: true } })).toBe(true);
    expect(shown({ 'x-show-if': { field: 'backend', equals: 'local' } }, { backend: 'remote' })).toBe(false);
    expect(shown({}, {})).toBe(true);
  });

  it('initial values follow defaults, enums, nullables and types', () => {
    const translation = root('translation');
    expect(initialValue(at(translation, 'properties.priceTable.items'), translation)).toEqual({
      provider: 'anthropic',
      model: '',
      inputPerMtokUsd: 0,
      outputPerMtokUsd: 0,
      cachedInputPerMtokUsd: null,
      cacheWritePerMtokUsd: null,
    });
    expect(initialValue({ type: 'object', additionalProperties: true }, {})).toEqual({});
    expect(initialValue({ type: 'boolean' }, {})).toBe(false);
    expect(initialValue({ type: 'array', items: {} }, {})).toEqual([]);
    expect(initialValue({ type: 'integer', minimum: 5 }, {})).toBe(5);
    expect(initialValue({}, {})).toBeNull();
  });

  it('groups fields in order of first use, ungrouped first', () => {
    const general = root('general');
    expect(groupFields(general.properties ?? {}, general).map((g) => g.group)).toEqual([null, 'Security', 'Logging', 'Backups', 'Updates', 'Privacy']);
  });

  it('validates the shown fields only', () => {
    const transcription = root('transcription');
    const values = {
      backend: 'local',
      remote: { baseUrl: '', maxUploadMb: 0 },
      local: { model: 'small', device: 'cpu', beamSize: 11 },
      vad: true,
    };
    const errors = validate(transcription, values, true, t);
    expect(errors).toEqual({ 'local.beamSize': 'Must be at most 10' });
    expect(validate(transcription, { ...values, backend: 'remote' }, true, t)).toMatchObject({ 'remote.maxUploadMb': 'Must be at least 1' });
    const general = root('general');
    expect(validate(general, { instanceName: '', sessionDays: 0.5, backupIntervalDays: null, backupRetentionDays: 28 }, true, t)).toEqual({
      instanceName: 'At least 1 character',
      sessionDays: 'Must be a whole number',
      backupIntervalDays: 'Required',
    });
    // Advanced fields are not validated while hidden.
    expect(validate(general, { instanceName: 'x', sessionDays: 0, backupIntervalDays: 7, backupRetentionDays: 28 }, false, t)).toEqual({});
    const style = root('output_style');
    expect(validate(style, { naturalColor: 'white', palette: ['#000000'] }, true, t)).toMatchObject({
      naturalColor: 'Not in the expected format',
      palette: 'Add at least 2 items',
    });
    const translation = root('translation');
    expect(validate(translation, { priceTable: [{ provider: 'anthropic', model: '', inputPerMtokUsd: -1, outputPerMtokUsd: 1 }] }, true, t)).toMatchObject({
      'priceTable.0.model': 'Required',
      'priceTable.0.inputPerMtokUsd': 'Must be at least 0',
    });
    expect(validate({ type: 'object', properties: { tags: { type: 'array', items: { type: 'string' }, uniqueItems: true, maxItems: 1 } } }, { tags: ['a', 'a'] }, true, t)).toEqual({
      tags: 'At most 1 item',
    });
    expect(
      validate({ type: 'object', properties: { n: { type: 'number', exclusiveMinimum: 0, exclusiveMaximum: 1 }, s: { type: 'string', maxLength: 2 } } }, { n: 1, s: 'abc' }, true, t),
    ).toEqual({ n: 'Must be less than 1', s: 'At most 2 characters' });
  });

  it('toPayload omits untouched secrets, sends cleared ones as "" and drops the Set flags', () => {
    const transcription = root('transcription');
    const untouched = toPayload(transcription, transcription, { backend: 'remote', remote: { baseUrl: 'http://w', apiKey: null, apiKeySet: true } });
    expect(untouched).toEqual({ backend: 'remote', remote: { baseUrl: 'http://w' } });
    const cleared = toPayload(transcription, transcription, { remote: { apiKey: '', apiKeySet: true } }) as { remote: object };
    expect(cleared.remote).toEqual({ apiKey: '' });
    const typed = toPayload(transcription, transcription, { remote: { apiKey: 'sk-new', apiKeySet: false } }) as { remote: object };
    expect(typed.remote).toEqual({ apiKey: 'sk-new' });
    const list = toPayload({ type: 'array', items: at(transcription, '$defs.RemoteTranscriptionConfig') }, transcription, [{ apiKey: null, apiKeySet: true, model: 'm' }]);
    expect(list).toEqual([{ model: 'm' }]);
  });

  it('finds the x-restart fields, nested ones included', () => {
    const schema: JsonSchema = {
      type: 'object',
      properties: { port: { type: 'integer', 'x-restart': true }, db: { $ref: '#/$defs/Db' } },
      $defs: { Db: { type: 'object', properties: { url: { type: 'string', 'x-restart': true }, pool: { type: 'integer' } } } },
    };
    expect(restartPaths(schema)).toEqual(['port', 'db.url']);
  });

  it('places 422 errors on shown fields and lists the rest', () => {
    const transcription = root('transcription');
    const values = { backend: 'remote', remote: { baseUrl: '', sharedPath: false } };
    const visible = visiblePaths(transcription, values, false);
    expect(visible.has('remote.baseUrl')).toBe(true);
    expect(visible.has('remote.endpointPath')).toBe(false);
    const { placed, unplaced } = placeErrors(
      { 'remote.baseUrl': 'bad url', 'remote.endpointPath': 'bad path', '': 'whole body', 'remote.extraFields.x': 'nested' },
      visible,
    );
    expect(placed).toEqual({ 'remote.baseUrl': 'bad url' });
    expect(unplaced).toEqual(['remote.endpointPath: bad path', 'whole body', 'remote.extraFields.x: nested']);
    const advanced = visiblePaths(transcription, values, true);
    expect(placeErrors({ 'remote.extraFields.x': 'nested' }, advanced).placed).toEqual({ 'remote.extraFields.x': 'nested' });
    expect(errorAt({ 'priceTable.1.model': 'Required' }, 'priceTable')).toBe('Required');
    expect(errorAt({}, 'x')).toBeUndefined();
  });
});

describe('helpers of the tab extensions and widgets', () => {
  it('lesson9: a LAN whisper server is local, a cloud API is not (privacy notice)', () => {
    for (const url of ['http://whisper.lan:8080', 'http://192.168.1.20:9000', 'http://10.0.0.5', 'http://172.20.1.1', 'http://localhost:8080', 'http://whisper:8080', 'http://[::1]:8080', 'http://[fd00::5]', 'http://mac.local', 'http://box.home.arpa', 'http://100.64.1.1', 'http://[::ffff:192.168.1.1]', 'http://[::ffff:127.0.0.1]:9000']) {
      expect(isPublicHost(url), url).toBe(false);
    }
    for (const url of ['https://api.openai.com', 'http://8.8.8.8', 'https://whisper.example.com', 'http://[2001:db8::1]', 'api.openai.com', 'http://[::ffff:8.8.8.8]', 'http://[::ffff:8.8.8.8]:9000']) {
      expect(isPublicHost(url), url).toBe(true);
    }
    expect(isPublicHost('http://')).toBe(false);
    expect(isPublicHost('')).toBe(false);
    expect(hostOf('https://api.openai.com/v1')).toBe('api.openai.com');
    expect(hostOf('http://[')).toBe('http://[');
  });

  it('finds string.Template variables', () => {
    expect(templateVariables('Hi $name and ${other}, $$escaped $name')).toEqual(['name', 'other']);
  });

  it('renders the file name example with invented data', () => {
    expect(exampleName('{base}.{lang}.learn.ass')).toBe('Invented Film (2021).fr.learn.ass');
    expect(exampleName('{base}.{lang3}.{native}.{layout}.ass', 'column')).toBe('Invented Film (2021).fre.en.column.ass');
  });
});
