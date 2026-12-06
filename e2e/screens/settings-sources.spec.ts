import type { Page } from '@playwright/test';
import { capture, expect, mockApi, test, type MockHandle } from '../mocks/api';
import { base } from '../mocks/base';
import { connectionsState } from '../mocks/fixtures/connections';
import { settingsState } from '../mocks/fixtures/settings';
import { connections } from '../mocks/handlers/connections';
import { library, libraryState, mockCovers } from '../mocks/handlers/library';
import { settings } from '../mocks/handlers/settings';
import { title } from '../mocks/handlers/title';

/**
 * Settings → Sources (PR-18): the source-priority widget with keyboard reordering, the hybrid
 * group, and the same list as per-connection and per-title overrides (03-ui.md §5.4, §7.3).
 */

type Json = Record<string, unknown>;
const PAGE = 'settings-sources';

/** The `hybrid` field as GET /settings/schema returns it (backend HybridConfig, PR-18). */
const HYBRID_DEF: Json = {
  title: 'HybridConfig',
  type: 'object',
  properties: {
    minConfidence: { type: 'number', title: 'Low-confidence threshold', default: 0.75, minimum: 0, maximum: 1, description: 'Cues whose Whisper text agrees less than this with the subtitle text are flagged for review (0 to 1).' },
    maxOffsetMs: { type: 'integer', title: 'Alignment window', default: 1500, minimum: 0, maximum: 10000, 'x-unit': 'ms', description: 'How far outside a subtitle cue a Whisper word may lie and still belong to it.' },
    batchSize: { type: 'integer', title: 'Cues per fusion batch', default: 40, minimum: 5, maximum: 200, description: 'Cues sent to the model in one fusion request.' },
    systemTemplate: { type: 'string', title: 'Fusion system prompt', default: 'You prepare $source_language_name subtitle lines for language learners.', 'x-widget': 'prompt', 'x-advanced': true, description: 'System prompt of the fusion requests.' },
    userTemplate: { type: 'string', title: 'Fusion user message', default: 'Title: $title\n\nCombine these $cue_count cues:\n$cues_json\n', 'x-widget': 'prompt', 'x-advanced': true, description: 'User message of each fusion batch; must contain $cues_json.' },
  },
};
const HYBRID_VALUES: Json = {
  minConfidence: 0.75,
  maxOffsetMs: 1500,
  batchSize: 40,
  systemTemplate: 'You prepare $source_language_name subtitle lines for language learners.',
  userTemplate: 'Title: $title\n\nCombine these $cue_count cues:\n$cues_json\n',
};
const PRIORITY_ITEM = { title: 'SourcePriorityItem', type: 'object', properties: { kind: { $ref: '#/$defs/SourceKind' }, enabled: { type: 'boolean' } }, required: ['kind', 'enabled'] };
const SOURCE_KIND = { type: 'string', enum: ['hybrid', 'embedded', 'sidecar', 'bazarr', 'whisper', 'ocr'] };

/** The mocked schema plus the backend's hybrid group and the connection override field. */
function withHybrid(api: MockHandle) {
  const state = settingsState(api);
  const sources = state.schema.sections.find((s) => s.name === 'sources')!.schema as { properties: Json; $defs: Json };
  sources.properties.hybrid = { $ref: '#/$defs/HybridConfig', 'x-group': 'Hybrid', description: 'Whisper transcript corrected against the subtitle text.' };
  sources.$defs.HybridConfig = HYBRID_DEF;
  state.values.sources = { ...state.values.sources, hybrid: HYBRID_VALUES };
  for (const kind of connectionsState(api).kinds ?? []) {
    if (kind.kind !== 'radarr' && kind.kind !== 'sonarr') continue;
    const schema = kind.schema as { properties: Json; $defs?: Json };
    schema.properties.sourcePriorityOverride = {
      anyOf: [{ type: 'array', items: { $ref: '#/$defs/SourcePriorityItem' } }, { type: 'null' }],
      default: null,
      description: 'Source priority for titles of this instance (empty = the global setting).',
      'x-widget': 'source-priority',
    };
    schema.$defs = { ...schema.$defs, SourcePriorityItem: PRIORITY_ITEM, SourceKind: SOURCE_KIND };
  }
}

async function openSources(page: Page): Promise<MockHandle> {
  const api = await mockApi(page, [settings, connections, base]);
  withHybrid(api);
  await page.goto('/settings/sources');
  await expect(page.locator(`[data-page-id="${PAGE}"]`)).toBeVisible();
  await expect(page.getByTestId('source-priority')).toBeVisible();
  return api;
}

const rows = (page: Page) => page.getByTestId('source-priority-row');
const order = (page: Page) => rows(page).evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.kind));

test('the priority list, the gate, OCR and the hybrid group', async ({ page }) => {
  await openSources(page);
  await expect(rows(page)).toHaveCount(6);
  expect(await order(page)).toEqual(['hybrid', 'embedded', 'sidecar', 'bazarr', 'whisper', 'ocr']);
  await expect(page.getByRole('switch', { name: 'Use OCR of image subtitles' })).not.toBeChecked();
  await expect(page.getByText('Track-quality gate', { exact: true }).first()).toBeVisible();
  await expect(page.getByLabel('Minimum cue ratio')).toHaveValue('0.6');
  await expect(page.getByLabel('Minimum language share')).toHaveValue('0.7');
  await expect(page.getByText('Rejects subtitle tracks that lie about their content.')).toBeVisible();
  await capture(page, PAGE, 'priority');
  await capture(page, PAGE, 'priority', { fullPage: true, axe: false });
  await page.getByLabel('Low-confidence threshold').scrollIntoViewIfNeeded();
  await expect(page.getByLabel('Low-confidence threshold')).toHaveValue('0.75');
  await expect(page.getByLabel('Alignment window')).toHaveValue('1500');
  await capture(page, PAGE, 'hybrid');
});

test('acceptance 8: keyboard reordering and toggling save sources.priority', async ({ page }) => {
  const api = await openSources(page);
  const handle = page.getByRole('button', { name: /^Reorder Subtitle file, position 3 of 6/ });
  await handle.focus();
  await page.keyboard.press('ArrowUp');
  await page.keyboard.press('ArrowUp');
  await expect(page.getByRole('button', { name: /^Reorder Subtitle file, position 1 of 6/ })).toBeFocused();
  await expect(page.getByTestId('source-priority-status')).toHaveText('Subtitle file moved to position 1 of 6.');
  // Tab reaches the switch of the same row; Space toggles it.
  await page.getByRole('switch', { name: 'Use Embedded subtitles' }).focus();
  await page.keyboard.press('Space');
  await expect(page.getByRole('switch', { name: 'Use Embedded subtitles' })).not.toBeChecked();
  await expect(rows(page).nth(2)).toContainText('Off');
  await page.getByRole('button', { name: /^Reorder Subtitle file/ }).focus();
  await capture(page, PAGE, 'keyboard-reordered');
  await page.keyboard.press('ControlOrMeta+s');
  await expect.poll(() => settingsState(api).puts.filter((p) => p.section === 'sources').length).toBe(1);
  const body = settingsState(api).puts.find((p) => p.section === 'sources')!.body;
  expect(body.priority).toEqual([
    { kind: 'sidecar', enabled: true },
    { kind: 'hybrid', enabled: true },
    { kind: 'embedded', enabled: false },
    { kind: 'bazarr', enabled: true },
    { kind: 'whisper', enabled: true },
    { kind: 'ocr', enabled: false },
  ]);
  expect(body.hybrid).toMatchObject({ minConfidence: 0.75, batchSize: 40 });
  await page.reload();
  await expect(page.getByTestId('source-priority')).toBeVisible();
  expect(await order(page)).toEqual(['sidecar', 'hybrid', 'embedded', 'bazarr', 'whisper', 'ocr']);
});

test('dragging a row with the mouse reorders the list', async ({ page }, info) => {
  test.skip(!!info.project.use.isMobile, 'touch screens use the up and down buttons');
  await openSources(page);
  await rows(page).nth(4).getByRole('button', { name: /^Reorder Whisper only/ }).dragTo(rows(page).nth(0));
  expect(await order(page)).toEqual(['whisper', 'hybrid', 'embedded', 'sidecar', 'bazarr', 'ocr']);
});

test('warnings when nothing can be generated and when hybrid has nothing to correct against', async ({ page }) => {
  await openSources(page);
  for (const name of ['Embedded subtitles', 'Subtitle file', 'Bazarr']) await page.getByRole('switch', { name: `Use ${name}` }).press('Space');
  await expect(page.getByTestId('source-priority-warning')).toContainText('Hybrid needs an enabled subtitle source');
  await expect(page.getByTestId('source-priority-warning')).toBeInViewport(); // above the rows, seen on phones
  await capture(page, PAGE, 'hybrid-warning');
  for (const name of ['Hybrid', 'Whisper only']) await page.getByRole('switch', { name: `Use ${name}` }).press('Space');
  await expect(page.getByTestId('source-priority-warning')).toContainText('No source is enabled');
  await expect(page.getByTestId('source-priority-warning')).toBeInViewport(); // above the rows, seen on phones
  await capture(page, PAGE, 'none-enabled');
});

test('per-connection override in the Connect form', async ({ page }) => {
  const api = await mockApi(page, [settings, connections, base]);
  withHybrid(api);
  await page.goto('/settings/connect');
  await page.getByRole('button', { name: 'Edit Radarr 4K' }).click();
  const dialog = page.getByRole('dialog', { name: /Edit Radarr/ });
  await expect(dialog.getByTestId('source-priority-inherited')).toContainText('Uses the order in Settings → Sources: Hybrid → Embedded subtitles');
  await dialog.getByRole('switch', { name: "Use a custom source order for this server's titles" }).click();
  await dialog.getByRole('button', { name: 'Move Whisper only up' }).click();
  await dialog.getByRole('switch', { name: 'Use Hybrid' }).press('Space');
  await capture(page, 'settings-connect', 'source-priority-override');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  const saved = connectionsState(api).writes.filter((w) => w.method === 'PUT').at(-1)?.body as { config: Json } | undefined;
  expect(saved?.config.sourcePriorityOverride).toEqual([
    { kind: 'hybrid', enabled: false },
    { kind: 'embedded', enabled: true },
    { kind: 'sidecar', enabled: true },
    { kind: 'whisper', enabled: true },
    { kind: 'bazarr', enabled: true },
    { kind: 'ocr', enabled: false },
  ]);
});

test('per-title override in the title Overrides modal', async ({ page }) => {
  const api = await mockApi(page, [title, library, settings, base]);
  await mockCovers(page, api);
  await page.goto('/movies/1');
  await expect(page.getByTestId('source-chain')).toBeVisible();
  const toolbar = page.getByRole('toolbar');
  const edit = toolbar.getByRole('button', { name: 'Edit overrides', exact: true });
  if (await edit.isVisible()) await edit.click();
  else {
    await toolbar.getByRole('button', { name: 'More' }).click();
    await page.getByRole('menuitem', { name: 'Edit overrides' }).click();
  }
  const dialog = page.getByRole('dialog', { name: /Overrides/ });
  await dialog.getByRole('switch', { name: 'Use a custom source order for this title' }).click();
  const handle = dialog.getByRole('button', { name: /^Reorder Whisper only, position 5 of 6/ });
  await handle.focus();
  for (let i = 0; i < 4; i += 1) await page.keyboard.press('ArrowUp');
  await expect(dialog.getByRole('button', { name: /^Reorder Whisper only, position 1 of 6/ })).toBeFocused();
  await capture(page, 'title-movie', 'overrides-source-priority');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  const sent = libraryState(api).sent.at(-1)?.body as { sourcePriorityOverride: { kind: string }[] };
  expect(sent.sourcePriorityOverride.map((i) => i.kind)).toEqual(['whisper', 'hybrid', 'embedded', 'sidecar', 'bazarr', 'ocr']);
});

test('bulk Set source priority from the library', async ({ page }) => {
  const api = await mockApi(page, [library, settings, base]);
  await mockCovers(page, api);
  await page.goto('/movies');
  await page.getByRole('button', { name: 'Select', exact: true }).click();
  const items = page.getByRole('checkbox');
  await items.nth(0).click();
  await items.nth(2).click();
  await page.getByRole('button', { name: 'Set source priority' }).click();
  const dialog = page.getByRole('dialog', { name: 'Set source priority' });
  await expect(dialog).toContainText('Applies to 2 selected titles.');
  await dialog.getByRole('switch', { name: 'Use a custom source order for the selected titles' }).click();
  await dialog.getByRole('switch', { name: 'Use Hybrid' }).press('Space');
  await capture(page, 'library-movies', 'bulk-source-priority');
  await dialog.getByRole('button', { name: 'Save' }).click();
  await expect(dialog).toBeHidden();
  const sent = libraryState(api).sent.at(-1)?.body as { ids: number[]; sourcePriorityOverride: { kind: string; enabled: boolean }[] };
  expect(sent.ids).toHaveLength(2);
  expect(sent.sourcePriorityOverride[0]).toEqual({ kind: 'hybrid', enabled: false });
});
