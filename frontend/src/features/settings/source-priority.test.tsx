import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { json, mockApi, renderUi } from '../../test/utils';
import { widgets } from './SchemaForm';
import type { JsonSchema } from './schema';
import { renderSettings, settingsServer } from './testUtils';
import SourcePriorityWidget, { DEFAULT_PRIORITY, normalise, SourcePriorityModal, type SourcePriorityItem } from './widgets/source-priority';

/** `x-widget: source-priority` (03-ui.md §7.3, PR-18 acceptance 6 and 8). */

const GLOBAL: SourcePriorityItem[] = [
  { kind: 'embedded', enabled: true },
  { kind: 'hybrid', enabled: true },
  { kind: 'sidecar', enabled: true },
  { kind: 'bazarr', enabled: false },
  { kind: 'whisper', enabled: true },
  { kind: 'ocr', enabled: false },
];

function Harness({ schema = {}, initial, onValue }: { schema?: JsonSchema; initial: unknown; onValue: (value: unknown) => void }) {
  const [value, setValue] = useState(initial);
  return (
    <>
      <span id="w-label">Source priority</span>
      <SourcePriorityWidget
        schema={schema}
        value={value}
        onChange={(next) => {
          setValue(next);
          onValue(next);
        }}
        path="priority"
        id="w"
        labelId="w-label"
        label="Source priority"
        rootSchema={{}}
        root={{}}
      />
    </>
  );
}

function render(initial: unknown = DEFAULT_PRIORITY, schema: JsonSchema = { default: DEFAULT_PRIORITY }) {
  const changes: unknown[] = [];
  const view = renderUi(<Harness schema={schema} initial={initial} onValue={(v) => changes.push(v)} />);
  const last = () => changes.at(-1) as SourcePriorityItem[];
  return { ...view, changes, last };
}

const kinds = () => screen.getAllByTestId('source-priority-row').map((row) => row.dataset.kind);

describe('source-priority', () => {
  it('is discovered by its file name', () => {
    expect(widgets['source-priority']).toBe(SourcePriorityWidget);
  });

  it('lists the six kinds in order with a description, a position and an enable switch', () => {
    render();
    expect(screen.getByRole('list', { name: 'Source priority' })).toBeInTheDocument();
    expect(kinds()).toEqual(['hybrid', 'embedded', 'sidecar', 'bazarr', 'whisper', 'ocr']);
    const first = screen.getAllByRole('listitem')[0];
    expect(within(first).getByText('Hybrid')).toBeInTheDocument();
    expect(within(first).getByText(/corrected against the first enabled subtitle source/)).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Use OCR of image subtitles' })).not.toBeChecked();
    expect(screen.getByRole('switch', { name: 'Use Whisper only' })).toBeChecked();
    expect(within(screen.getAllByRole('listitem')[5]).getByText('Off')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Move Hybrid up' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Move OCR of image subtitles down' })).toBeDisabled();
    // The field label points at the first focusable control.
    expect(document.getElementById('w')).toBe(screen.getByRole('button', { name: /^Reorder Hybrid, position 1 of 6/ }));
  });

  it('toggles a kind on and off', async () => {
    const { last } = render();
    await userEvent.click(screen.getByRole('switch', { name: 'Use Embedded subtitles' }));
    expect(last().find((i) => i.kind === 'embedded')?.enabled).toBe(false);
    await userEvent.click(screen.getByRole('switch', { name: 'Use OCR of image subtitles' }));
    expect(last()).toEqual(DEFAULT_PRIORITY.map((i) => ({ kind: i.kind, enabled: i.kind !== 'embedded' })));
  });

  it('moves with the up and down buttons and keeps focus on the moved row', async () => {
    const { last } = render();
    const down = screen.getByRole('button', { name: 'Move Hybrid down' });
    await userEvent.click(down);
    expect(last().map((i) => i.kind)).toEqual(['embedded', 'hybrid', 'sidecar', 'bazarr', 'whisper', 'ocr']);
    expect(screen.getByRole('button', { name: 'Move Hybrid down' })).toHaveFocus();
    await userEvent.click(screen.getByRole('button', { name: 'Move Hybrid up' }));
    expect(kinds()[0]).toBe('hybrid');
    // "Move up" is disabled on the first row now: focus goes to the row's handle.
    expect(screen.getByRole('button', { name: /^Reorder Hybrid, position 1 of 6/ })).toHaveFocus();
  });

  it('reorders from the keyboard with the handle and announces each move', async () => {
    const { last } = render();
    const handle = screen.getByRole('button', { name: /^Reorder Whisper only, position 5 of 6/ });
    handle.focus();
    await userEvent.keyboard('{ArrowUp}{ArrowUp}{ArrowUp}{ArrowUp}{ArrowUp}');
    expect(last().map((i) => i.kind)).toEqual(['whisper', 'hybrid', 'embedded', 'sidecar', 'bazarr', 'ocr']);
    const moved = screen.getByRole('button', { name: /^Reorder Whisper only, position 1 of 6/ });
    expect(moved).toHaveFocus();
    expect(screen.getByTestId('source-priority-status')).toHaveTextContent('Whisper only moved to position 1 of 6.');
    await userEvent.keyboard('{ArrowDown}');
    expect(kinds().slice(0, 2)).toEqual(['hybrid', 'whisper']);
    expect(screen.getByRole('button', { name: /^Reorder Whisper only, position 2 of 6/ })).toHaveFocus();
    await userEvent.keyboard('{ArrowLeft}a');
    expect(kinds().slice(0, 2)).toEqual(['hybrid', 'whisper']); // other keys do nothing
  });

  it('reorders by dragging a handle onto another row', () => {
    const { last } = render();
    const rows = screen.getAllByTestId('source-priority-row');
    const handle = within(rows[4]).getByRole('button', { name: /^Reorder Whisper only/ });
    expect(handle).toHaveAttribute('draggable', 'true');
    const dataTransfer = { setData: () => undefined, effectAllowed: '' };
    fireEvent.dragStart(handle, { dataTransfer });
    expect(rows[4]).toHaveAttribute('data-dragging', 'true');
    fireEvent.dragOver(rows[1], { dataTransfer });
    fireEvent.drop(rows[1], { dataTransfer });
    expect(last().map((i) => i.kind)).toEqual(['hybrid', 'whisper', 'embedded', 'sidecar', 'bazarr', 'ocr']);
  });

  it('warns when nothing is enabled and when hybrid has no subtitle source to correct against', async () => {
    render(DEFAULT_PRIORITY.map((i) => ({ ...i, enabled: ['hybrid', 'whisper'].includes(i.kind) })));
    const warning = screen.getByTestId('source-priority-warning');
    expect(warning).toHaveTextContent('Hybrid needs an enabled subtitle source');
    // Above the rows, so a phone user toggling the top rows sees it.
    expect(warning.compareDocumentPosition(screen.getByTestId('source-priority')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await userEvent.click(screen.getByRole('switch', { name: 'Use Hybrid' }));
    expect(screen.queryByTestId('source-priority-warning')).toBeNull();
    await userEvent.click(screen.getByRole('switch', { name: 'Use Whisper only' }));
    expect(screen.getByTestId('source-priority-warning')).toHaveTextContent('No source is enabled, so nothing can be generated.');
  });

  it('is disabled with the form', () => {
    renderUi(
      <SourcePriorityWidget schema={{}} value={DEFAULT_PRIORITY} onChange={() => undefined} path="p" id="w" labelId="w-label" label="P" rootSchema={{}} root={{}} disabled />,
    );
    for (const button of screen.getAllByRole('button')) expect(button).toBeDisabled();
    for (const toggle of screen.getAllByRole('switch')) expect(toggle).toBeDisabled();
  });

  it('normalises subsets, duplicates and unknown kinds to every kind exactly once', () => {
    expect(normalise([{ kind: 'whisper', enabled: true }, { kind: 'whisper', enabled: false }, { kind: 'telepathy', enabled: true }, null])).toEqual([
      { kind: 'whisper', enabled: true },
      { kind: 'hybrid', enabled: false },
      { kind: 'embedded', enabled: false },
      { kind: 'sidecar', enabled: false },
      { kind: 'bazarr', enabled: false },
      { kind: 'ocr', enabled: false },
    ]);
    expect(normalise(null)).toHaveLength(6);
  });
});

describe('source-priority override (default null)', () => {
  it('inherits the global order until a custom order is switched on, seeded from it', async () => {
    mockApi({ 'GET /api/v1/settings/sources': () => json({ priority: GLOBAL }) });
    const { last } = render(null, { default: null });
    expect(await screen.findByText('Uses the order in Settings → Sources: Embedded subtitles → Hybrid → Subtitle file → Whisper only')).toBeInTheDocument();
    expect(screen.queryByTestId('source-priority')).toBeNull();
    const custom = screen.getByRole('switch', { name: "Use a custom source order for this server's titles" });
    expect(document.getElementById('w')).toBe(custom);
    await userEvent.click(custom);
    expect(last()).toEqual(GLOBAL);
    expect(kinds()).toEqual(GLOBAL.map((i) => i.kind));
    await userEvent.click(screen.getByRole('switch', { name: 'Use Bazarr' }));
    expect(last().find((i) => i.kind === 'bazarr')?.enabled).toBe(true);
    await userEvent.click(custom);
    expect(last()).toBeNull();
  });

  it('bulk modal: saves a custom order or null, and starts empty on every opening', async () => {
    mockApi({ 'GET /api/v1/settings/sources': () => json({ priority: DEFAULT_PRIORITY }) });
    const saved: unknown[] = [];
    function Bulk() {
      const [opened, setOpened] = useState(true);
      return (
        <>
          <button type="button" onClick={() => setOpened(true)}>
            open
          </button>
          <SourcePriorityModal opened={opened} onClose={() => setOpened(false)} help="Applies to 2 selected titles." saving={false} onSave={(v) => { saved.push(v); setOpened(false); }} />
        </>
      );
    }
    renderUi(<Bulk />);
    const dialog = await screen.findByRole('dialog', { name: 'Set source priority' });
    await userEvent.click(within(dialog).getByRole('switch', { name: 'Use a custom source order for the selected titles' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Move Embedded subtitles up' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect((saved[0] as SourcePriorityItem[]).map((i) => i.kind).slice(0, 2)).toEqual(['embedded', 'hybrid']);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await userEvent.click(screen.getByRole('button', { name: 'open' }));
    const again = await screen.findByRole('dialog', { name: 'Set source priority' });
    expect(within(again).getByRole('switch', { name: 'Use a custom source order for the selected titles' })).not.toBeChecked();
    await userEvent.click(within(again).getByRole('button', { name: 'Save' }));
    expect(saved[1]).toBeNull();
  });
});

describe('Settings → Sources', () => {
  it('acceptance 6: reordering and toggling saves sources.priority', async () => {
    const server = settingsServer();
    renderSettings('sources');
    const list = await screen.findByRole('list', { name: 'Source priority' });
    await userEvent.click(within(list).getByRole('button', { name: 'Move Subtitle file up' }));
    await userEvent.click(within(list).getByRole('switch', { name: 'Use Embedded subtitles' }));
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(server.puts.find((p) => p.section === 'sources')).toBeDefined());
    const body = server.puts.find((p) => p.section === 'sources')?.body as { priority: SourcePriorityItem[]; qualityGate: unknown };
    expect(body.priority).toEqual([
      { kind: 'hybrid', enabled: true },
      { kind: 'sidecar', enabled: true },
      { kind: 'embedded', enabled: false },
      { kind: 'bazarr', enabled: true },
      { kind: 'whisper', enabled: true },
      { kind: 'ocr', enabled: false },
    ]);
    expect(body.qualityGate).toBeDefined(); // the full section is sent
  });
});
