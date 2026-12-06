import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState, type ComponentType } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { apiError, json, mockApi, renderUi } from '../../test/utils';
import type { WidgetProps } from './extension';
import { widgets } from './SchemaForm';
import { PREVIEW_DEBOUNCE_MS } from './tabs/output_style';
import { renderSettings, settingsServer } from './testUtils';
import { ciede2000, colourDistance, contrastRatio, MIN_ADJACENT_DISTANCE, paletteWarnings, simulateCvd, srgbToLab } from './widgets/palette';

/** PR-21: palette and font-map widgets and the live preview of Settings → Output & Style. */

const SAFE = ['#7D91E4', '#D78205', '#00B1F9', '#FE632A', '#B975FF', '#1DAD00', '#FF4BC1', '#55FF00'];
const PRESETS = [{ id: 'parlarr', name: 'Parlarr (colour-blind safe)', colors: SAFE, colorblindSafe: true }];
// The default with its first two colours swapped: only its own order keeps neighbours apart.
const SWAPPED = [SAFE[1], SAFE[0], ...SAFE.slice(2)];
const FONTS = [
  { family: 'Noto Sans', scripts: ['Latin', 'Cyrillic', 'Greek'], file: 'NotoSans-Regular.ttf', available: true },
  { family: 'Noto Sans CJK JP', scripts: ['Han', 'Hiragana', 'Katakana'], file: 'NotoSansCJK-Regular.ttc', available: true },
  { family: 'Noto Naskh Arabic', scripts: [], file: null, available: false },
];
const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const png = (headers: Record<string, string> = {}) => new Response(PNG, { status: 200, headers: { 'Content-Type': 'image/png', ...headers } });

beforeEach(() => {
  // jsdom has no object URLs.
  URL.createObjectURL = vi.fn(() => 'blob:preview');
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => vi.restoreAllMocks());

describe('colour metrics (same as backend/parlarr/renderer/style.py, brief D13)', () => {
  // Expected values computed with the Python implementation.
  it('CIEDE2000, CVD simulation and contrast match the backend', () => {
    expect(ciede2000(srgbToLab('#7D91E4'), srgbToLab('#D78205'))).toBeCloseTo(50.3263, 3);
    expect(simulateCvd('#FF0000', 'deutan')).toBe('#A39000');
    expect(simulateCvd('#00B1F9', 'tritan')).toBe('#00C4CA');
    expect(simulateCvd('#00FF00', 'protan')).toBe('#FFE500');
    expect(contrastRatio('#55FF00', '#000000')).toBeCloseTo(15.6903, 3);
    expect(contrastRatio('#FF4BC1', '#000000')).toBeCloseTo(7.0285, 3);
    expect(colourDistance('#FF0000', '#00AA00', 'deutan')).toBeCloseTo(2.5798, 3);
  });

  it('the colour-blind-safe default has no warnings; in another order its neighbours merge', () => {
    expect(paletteWarnings(SAFE, '#000000')).toEqual([]);
    const swapped = paletteWarnings(SWAPPED, '#000000');
    expect(swapped.map((w) => w.type === 'close' && [w.first, w.second, w.vision])).toEqual([
      [1, 2, 'deutan'],
      [7, 0, 'deutan'],
    ]);
    expect(swapped.every((w) => w.type === 'close' && w.distance < MIN_ADJACENT_DISTANCE)).toBe(true);
  });

  it('two colours are one pair, not two', () => {
    expect(paletteWarnings(['#FF0000', '#00AA00'], '#000000').filter((w) => w.type === 'close')).toHaveLength(1);
  });
});

function Harness({ name, initial, root = {} }: { name: string; initial: unknown; root?: Record<string, unknown> }) {
  const Widget = widgets[name] as ComponentType<WidgetProps>;
  const [value, setValue] = useState(initial);
  return (
    <>
      <span id="w-label">Field</span>
      <Widget schema={{}} value={value} onChange={setValue} path="field" id="w" labelId="w-label" label="Field" rootSchema={{}} root={{ ...root, field: value }} />
      <output data-testid="value">{JSON.stringify(value)}</output>
    </>
  );
}
const current = () => JSON.parse(screen.getByTestId('value').textContent ?? 'null') as unknown;

describe('palette widget', () => {
  it('is discovered', () => {
    expect(widgets.palette).toBeDefined();
    expect(widgets['font-map']).toBeDefined();
  });

  it('warns when two adjacent colours are too close under deuteranopia (acceptance 3)', async () => {
    mockApi({ 'GET /api/v1/style/palettes': () => json(PRESETS) });
    renderUi(<Harness name="palette" initial={[...SAFE]} root={{ outlineColor: '#000000' }} />);
    expect(screen.getByTestId('palette-check')).toHaveTextContent('Neighbouring colours stay distinct');
    const second = screen.getByLabelText('Colour 2');
    fireEvent.change(screen.getByLabelText('Colour 1'), { target: { value: '#FF0000' } });
    fireEvent.change(second, { target: { value: '#00aa00' } });
    const warnings = await screen.findAllByTestId('palette-warning');
    expect(warnings.map((w) => w.textContent).join(' ')).toMatch(/Colours 1 and 2 look alike with deuteranopia/);
    expect((current() as string[]).slice(0, 2)).toEqual(['#FF0000', '#00AA00']);
  });

  it('warns about low contrast against the outline colour', () => {
    mockApi({ 'GET /api/v1/style/palettes': () => json(PRESETS) });
    renderUi(<Harness name="palette" initial={['#202020', '#D78205']} root={{ outlineColor: '#000000' }} />);
    expect(screen.getByText(/Colour 1 has low contrast against the outline/)).toBeInTheDocument();
  });

  it('applies the colour-blind-safe preset, reorders, adds and removes', async () => {
    mockApi({ 'GET /api/v1/style/palettes': () => json(PRESETS) });
    renderUi(<Harness name="palette" initial={['#111111', '#222222']} root={{ outlineColor: '#000000' }} />);
    expect(screen.getAllByTestId('palette-warning').length).toBeGreaterThan(0);
    await userEvent.click(screen.getByRole('button', { name: 'Presets' }));
    const safe = await screen.findByRole('menuitem', { name: /Parlarr/ });
    expect(screen.getAllByRole('menuitem')).toHaveLength(1);
    expect(within(safe).getByText('Colour-blind safe')).toBeInTheDocument();
    await userEvent.click(safe);
    expect(current()).toEqual(SAFE);
    expect(screen.getByRole('button', { name: 'Preset: Parlarr (colour-blind safe)' })).toBeInTheDocument();
    expect(screen.queryByTestId('palette-warning')).toBeNull();

    await userEvent.click(screen.getByRole('button', { name: 'Move colour 1 down' }));
    expect(current()).toEqual(SWAPPED);
    expect(screen.getByRole('button', { name: 'Presets' })).toBeInTheDocument();
    expect(screen.getAllByTestId('palette-warning')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Move colour 1 up' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Remove colour 8' }));
    expect(current()).toHaveLength(7);
    await userEvent.click(screen.getByRole('button', { name: 'Add colour' }));
    expect(current()).toHaveLength(8);
  });

  it('keeps at least two colours and at most sixteen', () => {
    mockApi({ 'GET /api/v1/style/palettes': () => json(PRESETS) });
    const { unmount } = renderUi(<Harness name="palette" initial={['#111111', '#222222']} />);
    expect(screen.getByRole('button', { name: 'Remove colour 1' })).toBeDisabled();
    unmount();
    renderUi(<Harness name="palette" initial={Array.from({ length: 16 }, () => '#D78205')} />);
    expect(screen.getByRole('button', { name: 'Add colour' })).toBeDisabled();
  });
});

describe('colour widget', () => {
  it('is a colour input with a swatch and stores upper-case hex', () => {
    expect(widgets.colour).toBeDefined();
    const { container } = renderUi(<Harness name="colour" initial="#000000" />);
    const input = container.querySelector<HTMLInputElement>('#w');
    expect(input).toHaveValue('#000000');
    expect(container.querySelector('.mantine-ColorInput-colorPreview')).not.toBeNull();
    fireEvent.change(input as HTMLInputElement, { target: { value: '#ff8800' } });
    expect(current()).toBe('#FF8800');
  });

  it('renders the translation and outline colours of Output & Style', async () => {
    settingsServer({
      'GET /api/v1/style/palettes': () => json(PRESETS),
      'GET /api/v1/style/fonts': () => json(FONTS),
      'POST /api/v1/style/preview': () => png(),
    });
    const { container } = renderSettings('output-style');
    await screen.findByLabelText('Source size');
    expect(container.querySelectorAll('.mantine-ColorInput-root')).toHaveLength(SAFE.length + 2);
  });
});

describe('font-map widget', () => {
  it('offers installed fonts, disables missing ones and notes a configured missing font', async () => {
    mockApi({ 'GET /api/v1/style/fonts': () => json(FONTS) });
    renderUi(<Harness name="font-map" initial={{ ar: 'Noto Naskh Arabic', ja: 'Noto Sans CJK JP' }} />);
    expect(await screen.findByText('Noto Naskh Arabic is not installed: the default Noto font is used instead.')).toBeInTheDocument();
    expect(screen.getAllByLabelText('Language or script, row 2').find((e) => e.tagName === 'INPUT')).toHaveValue('ja');
    await userEvent.click(screen.getAllByLabelText('Font family, row 2').filter((e) => e.tagName === 'INPUT')[0]);
    expect(await screen.findByRole('option', { name: 'Noto Sans' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('option', { name: 'Noto Sans' }));
    expect(current()).toEqual({ ar: 'Noto Naskh Arabic', ja: 'Noto Sans' });
  });

  it('adds a row for an unused script and removes rows', async () => {
    mockApi({ 'GET /api/v1/style/fonts': () => json(FONTS) });
    renderUi(<Harness name="font-map" initial={{}} />);
    expect(screen.getByText('No overrides: each script uses its bundled Noto font.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(screen.getAllByLabelText('Language or script, row 1').find((e) => e.tagName === 'INPUT')).toHaveValue('Latin');
    await userEvent.click(screen.getByRole('button', { name: 'Remove item 1' }));
    expect(current()).toEqual({});
  });
});

describe('Output & Style live preview', () => {
  const styleRoutes = (preview: (request: Request) => Response | Promise<Response>) => ({
    'GET /api/v1/style/palettes': () => json(PRESETS),
    'GET /api/v1/style/fonts': () => json(FONTS),
    'POST /api/v1/style/preview': preview,
  });
  // Fake timers that also follow the real clock: waits still time out, and the debounce is
  // crossed by advancing the clock instead of racing it (CQ-68).
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());
  const debounce = () => act(() => vi.advanceTimersByTimeAsync(PREVIEW_DEBOUNCE_MS));
  const sendsLater = { timeout: PREVIEW_DEBOUNCE_MS * 3 };
  /** Waits for the tab, crosses the first debounce and returns the first frame. */
  const firstFrame = async () => {
    await screen.findByLabelText('Source size', undefined, sendsLater);
    await debounce();
    return screen.findByTestId('preview-image', undefined, sendsLater);
  };

  it('a change updates the preview within one debounce interval and Save persists output_style (acceptance 4)', async () => {
    const bodies: Record<string, unknown>[] = [];
    const server = settingsServer(
      styleRoutes(async (request) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return png();
      }),
    );
    renderSettings('output-style');
    expect(await firstFrame()).toBeInTheDocument();
    expect(bodies[0]).toMatchObject({ layout: 'inline', language: 'fr', videoPath: null, positionMs: 0 });
    expect((bodies[0].style as Record<string, unknown>).sourceSize).toBe(58);

    const sent64 = () => bodies.some((b) => (b.style as Record<string, unknown>).sourceSize === 64);
    fireEvent.change(screen.getByLabelText('Source size'), { target: { value: '64' } });
    expect(sent64()).toBe(false); // debounced: nothing is sent at once
    await debounce(); // one debounce interval later the request goes out
    await waitFor(() => expect(sent64()).toBe(true), sendsLater);
    expect(screen.getByTestId('preview-image')).toBeInTheDocument(); // the old frame stays meanwhile

    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(server.puts.map((p) => p.section)).toContain('output_style'));
    expect(server.puts.find((p) => p.section === 'output_style')?.body.sourceSize).toBe(64);
  });

  it('says that saving marks existing files out of date and that Generate re-renders them for free', async () => {
    settingsServer(styleRoutes(() => png()));
    renderSettings('output-style');
    expect(await screen.findByTestId('style-out-of-date-note', undefined, sendsLater)).toHaveTextContent(
      'Saving a style change marks existing subtitle files out of date. Generate re-renders them for free, without transcription or translation.',
    );
  });

  it('layout and language controls change the request', async () => {
    const bodies: Record<string, unknown>[] = [];
    settingsServer(
      styleRoutes(async (request) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return png();
      }),
    );
    renderSettings('output-style');
    await firstFrame();
    await userEvent.click(screen.getByRole('radio', { name: 'Column' }));
    await debounce();
    await waitFor(() => expect(bodies.at(-1)).toMatchObject({ layout: 'column' }), sendsLater);
  });

  it('without libass it explains why and points to System → Status (lesson 8)', async () => {
    settingsServer(styleRoutes(() => apiError(503, 'libass_unavailable', 'The preview needs ffmpeg built with libass')));
    renderSettings('output-style');
    await screen.findByLabelText('Source size', undefined, sendsLater);
    await debounce();
    const alert = await screen.findByTestId('preview-unavailable', undefined, sendsLater);
    expect(alert).toHaveTextContent('Rendering the preview needs ffmpeg built with libass');
    expect(within(alert).getByRole('link', { name: 'Check System → Status' })).toHaveAttribute('href', '/system/status');
  });

  it('a video frame: picks a file in the library and sends its path and position', async () => {
    const bodies: Record<string, unknown>[] = [];
    const listings: URLSearchParams[] = [];
    settingsServer({
      ...styleRoutes(async (request) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return png({ 'X-Video-Duration-Ms': '5400000' });
      }),
      'GET /api/v1/filesystem': (request) => {
        const params = new URL(request.url).searchParams;
        listings.push(params);
        const path = params.get('path');
        if (!path) return json({ path: null, parent: null, entries: [{ name: '/media', path: '/media', type: 'directory', size: null }] });
        return json({ path, parent: null, entries: [{ name: 'Invented Film (2021).mkv', path: '/media/Invented Film (2021).mkv', type: 'video', size: 1000 }] });
      },
    });
    renderSettings('output-style');
    await firstFrame();
    await userEvent.click(screen.getByRole('radio', { name: 'Video frame' }));
    const dialog = await screen.findByRole('dialog', { name: 'Choose a video' });
    // Only the library roots are offered (#133): every listing asks for libraryOnly.
    expect(within(dialog).getByLabelText('Video path')).toHaveAttribute('placeholder', 'Library roots');
    await userEvent.click(await within(dialog).findByText('/media'));
    expect(listings.map((params) => params.get('libraryOnly'))).toEqual(listings.map(() => 'true'));
    // The open folder is not a video: "Use this file" waits for a listed or typed file.
    const useFile = within(dialog).getByRole('button', { name: 'Use this file' });
    expect(useFile).toBeDisabled();
    const pathField = within(dialog).getByLabelText('Video path');
    fireEvent.change(pathField, { target: { value: '/media/Typed.mkv' } });
    expect(useFile).toBeEnabled();
    fireEvent.change(pathField, { target: { value: '/media' } });
    expect(useFile).toBeDisabled();
    await userEvent.click(await within(dialog).findByText('Invented Film (2021).mkv'));
    await debounce();
    await waitFor(() => expect(bodies.at(-1)).toMatchObject({ videoPath: '/media/Invented Film (2021).mkv', positionMs: 60_000 }), sendsLater);
    expect(screen.getByTestId('preview-video')).toHaveTextContent('Invented Film (2021).mkv');
    expect(await screen.findByRole('slider', { name: 'Preview position' })).toHaveAttribute('aria-valuemax', '5400');
  });

  it.each([
    ['goes back up from a library root to the list of roots', [{ name: '/media', path: '/media', type: 'directory', size: null }]],
    ['says where to add a library root when none is set', []],
  ])('the video picker %s', async (_, roots) => {
    settingsServer({
      ...styleRoutes(() => png()),
      'GET /api/v1/filesystem': (request) => {
        const path = new URL(request.url).searchParams.get('path');
        return json(path ? { path, parent: null, entries: [] } : { path: null, parent: null, entries: roots });
      },
    });
    renderSettings('output-style');
    await firstFrame();
    await userEvent.click(screen.getByRole('radio', { name: 'Video frame' }));
    const dialog = await screen.findByRole('dialog', { name: 'Choose a video' });
    const up = within(dialog).getByRole('button', { name: 'Up' });
    if (!roots.length) {
      expect(await within(dialog).findByText(/No library roots are set/)).toBeInTheDocument();
      expect(up).toBeDisabled();
      return;
    }
    await userEvent.click(await within(dialog).findByText('/media'));
    expect(await within(dialog).findByText('No folders or videos here.')).toBeInTheDocument();
    await userEvent.click(up);
    expect(await within(dialog).findByText('/media')).toBeInTheDocument();
    expect(up).toBeDisabled();
  });

  it('the video picker treats a path outside the library roots as a limit with a way back', async () => {
    settingsServer({
      ...styleRoutes(() => png()),
      'GET /api/v1/filesystem': (request) =>
        new URL(request.url).searchParams.get('path')
          ? apiError(403, 'path_not_allowed')
          : json({ path: null, parent: null, entries: [{ name: '/media', path: '/media', type: 'directory', size: null }] }),
    });
    renderSettings('output-style');
    await firstFrame();
    await userEvent.click(screen.getByRole('radio', { name: 'Video frame' }));
    const dialog = await screen.findByRole('dialog', { name: 'Choose a video' });
    const pathField = within(dialog).getByLabelText('Video path');
    fireEvent.change(pathField, { target: { value: '/' } });
    fireEvent.keyDown(pathField, { key: 'Enter' });
    expect(await within(dialog).findByText('That path is outside the configured library roots.')).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Show library roots' }));
    expect(await within(dialog).findByText('/media')).toBeInTheDocument();
    expect(pathField).toHaveValue('');
  });

  it('invalid values keep the last frame and say so', async () => {
    let calls = 0;
    settingsServer(
      styleRoutes(() => {
        calls += 1;
        return calls === 1 ? png() : apiError(422, 'validation_error');
      }),
    );
    renderSettings('output-style');
    await firstFrame();
    fireEvent.change(screen.getByLabelText('Source size'), { target: { value: '70' } });
    await debounce();
    expect(await screen.findByText(/Some values are invalid/, undefined, sendsLater)).toBeInTheDocument();
    expect(screen.getByTestId('preview-image')).toBeInTheDocument();
  });
});
