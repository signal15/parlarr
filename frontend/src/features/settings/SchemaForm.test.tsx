import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderUi } from '../../test/utils';
import { SECTIONS } from './fixtures/schema';
import { SchemaForm, widgets } from './SchemaForm';
import type { JsonSchema, Values } from './schema';
import './testUtils';

function Harness({ schema, initial, onValue, showAdvanced = false, errors, prefix = 'settings:test' }: {
  schema: JsonSchema;
  initial: Values;
  onValue?: (value: Values, path: string) => void;
  showAdvanced?: boolean;
  errors?: Record<string, string>;
  prefix?: string;
}) {
  const [value, setValue] = useState(initial);
  return (
    <SchemaForm
      schema={schema}
      value={value}
      onChange={(next, path) => {
        setValue(next);
        onValue?.(next, path);
      }}
      errors={errors}
      showAdvanced={showAdvanced}
      prefix={prefix}
      idPrefix="t"
    />
  );
}

const sectionSchema = (name: string) => SECTIONS.find((s) => s.name === name)?.schema as JsonSchema;

const KEYWORDS: JsonSchema = {
  type: 'object',
  properties: {
    name: { type: 'string', title: 'Display name', description: 'Shown in lists.', default: 'Parlarr', minLength: 1 },
    count: { type: 'integer', default: 3, minimum: 1, 'x-unit': 'ms' },
    ratio: { type: 'number', default: 0.5 },
    enabled: { type: 'boolean', default: true },
    mode: { type: 'string', enum: ['fast', 'slow'], default: 'fast' },
    limit: { anyOf: [{ type: 'number' }, { type: 'null' }], default: null },
    port: { type: 'integer', default: 80, 'x-restart': true },
    expert: { type: 'string', default: '', 'x-advanced': true },
    extras: { type: 'object', additionalProperties: { type: 'string' } },
    blob: { type: 'object' },
  },
};

describe('SchemaForm keywords', () => {
  it('renders each JSON Schema type with its control and help', async () => {
    const changes: Values[] = [];
    renderUi(<Harness schema={KEYWORDS} initial={{ name: 'Parlarr', count: 3, ratio: 0.5, enabled: true, mode: 'fast', limit: null, port: 80, extras: { a: 'b' }, blob: { x: 1 } }} onValue={(v) => changes.push(v)} />);
    const name = screen.getByLabelText('Display name');
    expect(name).toHaveValue('Parlarr');
    expect(screen.getByText('Shown in lists.')).toBeInTheDocument();
    expect(screen.getByLabelText('Count')).toHaveValue('3');
    expect(screen.getByText('ms')).toBeInTheDocument();
    expect(screen.getByLabelText('Enabled')).toBeChecked();
    expect(screen.getByLabelText('Mode')).toHaveValue('fast');
    expect(screen.getByText('Restart required')).toBeInTheDocument();
    expect(screen.queryByLabelText('Expert')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Key, row 1')).toHaveValue('a');

    await userEvent.clear(name);
    await userEvent.type(name, 'Home');
    expect(changes.at(-1)?.name).toBe('Home');
    await userEvent.clear(screen.getByLabelText('Count'));
    await userEvent.type(screen.getByLabelText('Count'), '7');
    expect(changes.at(-1)?.count).toBe(7);
    await userEvent.click(screen.getByLabelText('Enabled'));
    expect(changes.at(-1)?.enabled).toBe(false);
    await userEvent.type(screen.getByLabelText('Limit'), '12');
    expect(changes.at(-1)?.limit).toBe(12);
    await userEvent.clear(screen.getByLabelText('Limit'));
    expect(changes.at(-1)?.limit).toBeNull();
  });

  it('shows anything it does not know read-only with a console warning', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    renderUi(<Harness schema={KEYWORDS} initial={{ blob: { x: 1 } }} />);
    expect(screen.getByTestId('unsupported-blob')).toHaveTextContent('"x": 1');
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('"blob"'));
    warn.mockRestore();
  });

  it('enum options come from i18n, "Reset to default" restores the default', async () => {
    const changes: Values[] = [];
    renderUi(<Harness schema={sectionSchema('ui')} initial={{ theme: 'light' }} prefix="settings:ui" onValue={(v) => changes.push(v)} />);
    expect(screen.getByLabelText('Theme')).toHaveValue('Light');
    await userEvent.click(screen.getByRole('button', { name: 'Reset Theme to default' }));
    expect(changes.at(-1)?.theme).toBe('dark');
    expect(screen.getByLabelText('Theme')).toHaveValue('Dark');
  });

  it('an empty select shows its default as the translated option label, never the raw value (#134)', () => {
    renderUi(<Harness schema={sectionSchema('ui')} initial={{ theme: null, firstDayOfWeek: null }} prefix="settings:ui" />);
    expect(screen.getByLabelText('Theme')).toHaveAttribute('placeholder', 'Dark');
    expect(screen.getByLabelText('First day of the week')).toHaveAttribute('placeholder', 'Monday');
  });

  it('help texts come from the catalogue (#134)', () => {
    // The fixture's description differs from the backend's; the catalogue holds the backend's.
    renderUi(<Harness schema={sectionSchema('ui')} initial={{}} prefix="settings:ui" />);
    expect(screen.getByText('First day of the week in calendars.')).toBeInTheDocument();
    expect(screen.queryByText('First column of calendars.')).not.toBeInTheDocument();
  });

  it('groups fields under their x-group legend, ungrouped fields first', () => {
    renderUi(<Harness schema={sectionSchema('general')} initial={{}} prefix="settings:general" />);
    const legends = [...document.querySelectorAll('legend')].map((l) => l.textContent);
    expect(legends).toEqual(['Security', 'Logging', 'Backups', 'Updates', 'Privacy']);
    const security = screen.getByText('Security').closest('fieldset') as HTMLElement;
    expect(within(security).getByLabelText('Authentication')).toBeInTheDocument();
  });

  it('x-advanced fields appear with "Show advanced" and carry the Advanced label', () => {
    renderUi(<Harness schema={sectionSchema('general')} initial={{}} prefix="settings:general" showAdvanced />);
    expect(screen.getByLabelText('Session lifetime (days)')).toBeInTheDocument();
    expect(screen.getAllByText('Advanced').length).toBeGreaterThan(0);
  });

  it('x-show-if hides a field until the sibling matches, and keeps its value', async () => {
    const changes: Values[] = [];
    const initial = mockTranscription();
    renderUi(<Harness schema={sectionSchema('transcription')} initial={initial} prefix="settings:transcription" onValue={(v) => changes.push(v)} />);
    expect(screen.getByLabelText('Server URL')).toBeInTheDocument();
    expect(screen.queryByLabelText('Path field name')).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText('Send media path'));
    expect(screen.getByLabelText('Path field name')).toHaveValue('file_path');
    await userEvent.click(screen.getByLabelText('Backend'));
    await userEvent.click(screen.getByRole('option', { name: 'Local (faster-whisper)' }));
    expect(screen.queryByLabelText('Server URL')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Device')).toBeInTheDocument();
    expect((changes.at(-1)?.remote as Values).baseUrl).toBe('http://whisper.lan:8080');
  });

  it('the VAD switch is shown for the local backend only; remote servers take it in extra fields (#133)', async () => {
    const changes: Values[] = [];
    renderUi(<Harness schema={sectionSchema('transcription')} initial={mockTranscription()} prefix="settings:transcription" onValue={(v) => changes.push(v)} />);
    expect(screen.queryByLabelText('Voice activity detection')).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText('Backend'));
    await userEvent.click(screen.getByRole('option', { name: 'Local (faster-whisper)' }));
    expect(screen.getByLabelText('Voice activity detection')).toBeChecked();
    expect(changes.at(-1)?.vad).toBe(true);
  });

  it('nested objects render as fieldsets; nullable objects switch on with defaults and off to null', async () => {
    const changes: Values[] = [];
    renderUi(
      <Harness
        schema={sectionSchema('translation')}
        initial={{ models: { translation: { provider: 'anthropic', model: 'm' }, fusion: null, review: null } }}
        prefix="settings:translation"
        onValue={(v) => changes.push(v)}
      />,
    );
    expect(screen.getByText('Translation model', { selector: 'legend' })).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText('Hybrid fusion model'));
    expect((changes.at(-1)?.models as Values).fusion).toEqual({ provider: 'anthropic', model: '' });
    expect(screen.getByText('Hybrid fusion model', { selector: 'legend' })).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText('Hybrid fusion model'));
    expect((changes.at(-1)?.models as Values).fusion).toBeNull();
  });

  it('arrays of objects get add, move and remove; a missing widget falls back to them', async () => {
    const changes: Values[] = [];
    // The sources priority list with a widget that is not installed (PR-18 ships source-priority).
    const schema = structuredClone(sectionSchema('sources')) as { properties: Record<string, JsonSchema> };
    schema.properties.priority['x-widget'] = 'not-installed-priority';
    expect(widgets['not-installed-priority']).toBeUndefined();
    renderUi(
      <Harness
        schema={schema}
        initial={{ priority: [{ kind: 'embedded', enabled: true }, { kind: 'whisper', enabled: false }] }}
        prefix="settings:sources"
        onValue={(v) => changes.push(v)}
      />,
    );
    expect(screen.getAllByTestId('priority-row')).toHaveLength(2);
    await userEvent.click(screen.getByRole('button', { name: 'Move item 2 up' }));
    expect((changes.at(-1)?.priority as Values[]).map((r) => r.kind)).toEqual(['whisper', 'embedded']);
    await userEvent.click(screen.getByRole('button', { name: 'Remove item 1' }));
    expect(changes.at(-1)?.priority).toEqual([{ kind: 'embedded', enabled: true }]);
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(changes.at(-1)?.priority).toEqual([{ kind: 'embedded', enabled: true }, { kind: 'hybrid', enabled: false }]);
  });

  it('widgets that are not installed fall back to the string list and key-value', () => {
    const schema = structuredClone(sectionSchema('output_style')) as { properties: Record<string, JsonSchema> };
    schema.properties.palette['x-widget'] = 'not-installed-list';
    schema.properties.fonts['x-widget'] = 'not-installed-map';
    expect(widgets['not-installed-list']).toBeUndefined();
    renderUi(
      <Harness schema={schema} initial={{ palette: ['#FFD54F', '#4FC3F7'], fonts: { ja: 'Noto Sans CJK JP' } }} prefix="settings:output_style" />,
    );
    expect(screen.getByText('#FFD54F')).toBeInTheDocument();
    expect(screen.getByLabelText('Key, row 1')).toHaveValue('ja');
    expect(screen.getByLabelText('Value, row 1')).toHaveValue('Noto Sans CJK JP');
  });

  it('shows errors next to their fields', () => {
    renderUi(
      <Harness
        schema={sectionSchema('transcription')}
        initial={mockTranscription()}
        prefix="settings:transcription"
        errors={{ 'remote.baseUrl': 'Enter a URL', 'remote.maxUploadMb': 'Too big' }}
      />,
    );
    expect(screen.getByLabelText('Server URL')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByText('Enter a URL')).toBeInTheDocument();
    expect(screen.getByText('Too big')).toBeInTheDocument();
  });
});

describe('secret fields', () => {
  it('never show the stored value: "Set", keep by default, typing replaces, Clear sends ""', async () => {
    const changes: Values[] = [];
    renderUi(<Harness schema={sectionSchema('transcription')} initial={mockTranscription()} prefix="settings:transcription" onValue={(v) => changes.push(v)} />);
    const input = screen.getByLabelText('API key');
    expect(input).toHaveValue('');
    expect(input).toHaveAttribute('placeholder', 'Saved — leave empty to keep');
    expect(screen.getByTestId('t-remote-apiKey-status')).toHaveTextContent('Set');

    await userEvent.type(input, 'sk-1');
    expect((changes.at(-1)?.remote as Values).apiKey).toBe('sk-1');
    expect(screen.getByTestId('t-remote-apiKey-status')).toHaveTextContent('Will be replaced');
    await userEvent.clear(input);
    expect((changes.at(-1)?.remote as Values).apiKey).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect((changes.at(-1)?.remote as Values).apiKey).toBe('');
    expect(input).toHaveAttribute('placeholder', 'Will be cleared when you save');
    await userEvent.click(screen.getByRole('button', { name: 'Undo clear' }));
    expect((changes.at(-1)?.remote as Values).apiKey).toBeNull();
  });

  it('an unset secret says so and has nothing to clear', async () => {
    const value = mockTranscription();
    (value.remote as Values).apiKeySet = false;
    renderUi(<Harness schema={sectionSchema('transcription')} initial={value} prefix="settings:transcription" />);
    expect(screen.getByTestId('t-remote-apiKey-status')).toHaveTextContent('Not set');
    expect(screen.queryByRole('button', { name: 'Clear' })).not.toBeInTheDocument();
    // Typing where nothing is stored replaces nothing: no "Will be replaced" chip.
    await userEvent.type(screen.getByLabelText('API key'), 'sk-1');
    expect(screen.queryByTestId('t-remote-apiKey-status')).not.toBeInTheDocument();
  });
});

function mockTranscription(): Values {
  return {
    backend: 'remote',
    remote: { baseUrl: 'http://whisper.lan:8080', apiKey: null, apiKeySet: true, model: 'base', sharedPath: false, sharedPathField: 'file_path', maxUploadMb: 25 },
    local: { model: 'small', device: 'cpu', beamSize: 5 },
    vad: true,
  };
}
