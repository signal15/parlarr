import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { json, mockApi, renderRoutes } from '../../test/utils';
import { RulesPage } from './RulesPage';
import { bodies, commonRoutes, rule } from './testing';

const PREVIEW = {
  matches: [{ videoPath: '/media/a.mkv', mediaFileId: 1, titleKind: 'movie', titleId: 3, title: 'Invented Film (2021)', language: 'fr', layout: null }],
  totalMatches: 23,
  estimatedCostUsd: 4.2,
};

function render() {
  return renderRoutes([{ path: '/recommendations/rules', element: <RulesPage /> }], { path: '/recommendations/rules' });
}

describe('Auto-generate rules', () => {
  it('lists rules with triggers, filters, scope and limits', async () => {
    mockApi({ ...commonRoutes(), 'GET /api/v1/rules': json([rule(), rule({ id: 5, name: 'Films only', kinds: ['movie'], onImport: false, scheduled: true, languages: [], tags: [], maxCostUsdPerItem: null })]) });
    render();
    expect(await screen.findByText('Invented rule')).toBeInTheDocument();
    expect(screen.getByText('On import')).toBeInTheDocument();
    expect(screen.getByText('Scheduled')).toBeInTheDocument();
    expect(screen.getByText('Languages: fr')).toBeInTheDocument();
    expect(screen.getByText('Tags: learn')).toBeInTheDocument();
    expect(screen.getByText('New episodes only')).toBeInTheDocument();
    expect(screen.getByText('At most $1.50 per item')).toBeInTheDocument();
    expect(screen.getByText('No per-item limit')).toBeInTheDocument();
    expect(screen.getByText('Any')).toBeInTheDocument();
    expect(screen.getAllByText('Never')).toHaveLength(2);
  });

  it('shows an empty state with Add rule', async () => {
    mockApi({ ...commonRoutes(), 'GET /api/v1/rules': json([]) });
    render();
    expect(await screen.findByText('No rules yet')).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole('button', { name: 'Add rule' }).at(-1) as HTMLElement);
    expect(await screen.findByRole('dialog', { name: 'Add rule' })).toBeInTheDocument();
  });

  it('rule editor: validates, previews without saving, then saves the whole rule', async () => {
    const { calls } = mockApi({
      ...commonRoutes(),
      'GET /api/v1/rules': json([]),
      'POST /api/v1/rules/preview': json(PREVIEW),
      'POST /api/v1/rules': json(rule({ name: 'Evenings' })),
    });
    render();
    await screen.findByText('No rules yet');
    await userEvent.click(screen.getAllByRole('button', { name: 'Add rule' })[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Add rule' });
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /^On import/ }));
    await userEvent.click(within(dialog).getByRole('checkbox', { name: 'Series' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(within(dialog).getByText('Enter a name.')).toBeInTheDocument();
    expect(within(dialog).getByText('Choose at least one trigger.')).toBeInTheDocument();
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0);

    await userEvent.type(within(dialog).getByLabelText(/^Name/), 'Evenings');
    await userEvent.click(within(dialog).getByRole('checkbox', { name: /^Scheduled/ }));
    const tags = within(dialog).getAllByLabelText('Tags').find((el) => el.tagName === 'INPUT') as HTMLElement;
    await userEvent.type(tags, 'learn{Enter}');
    await userEvent.click(within(dialog).getByRole('radio', { name: /^Latest season/ }));
    await userEvent.type(within(dialog).getByLabelText(/^Max cost per item/), '2.5');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Preview' }));
    expect(await within(dialog).findByText('23 files match now · Estimated cost $4.20')).toBeInTheDocument();
    expect(within(dialog).getByText('Invented Film (2021)')).toBeInTheDocument();
    expect(within(dialog).getByText('and 22 more')).toBeInTheDocument();
    expect(await bodies(calls, 'POST', '/rules')).toEqual([]);

    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Add rule' })).not.toBeInTheDocument());
    const [saved] = await bodies(calls, 'POST', '/rules');
    expect(saved).toEqual({
      name: 'Evenings',
      enabled: true,
      onImport: false,
      scheduled: true,
      kinds: ['movie'],
      connectionIds: [],
      languages: [],
      tags: ['learn'],
      qualityProfiles: [],
      episodeScope: 'latest_season',
      layout: null,
      maxCostUsdPerItem: 2.5,
      maxItemsPerRun: 20,
    });
  });

  it('rule editor: server validation errors appear next to their field', async () => {
    mockApi({
      ...commonRoutes(),
      'GET /api/v1/rules': json([]),
      'POST /api/v1/rules': json(
        {
          code: 'validation_error',
          message: 'Request validation failed',
          details: [
            { loc: ['body', 'languages'], msg: "Value error, unknown language 'xx'", type: 'value_error' },
            { loc: ['body', 'tags', 0], msg: 'String should have at most 128 characters', type: 'string_too_long' },
          ],
          requestId: 'req-test-1',
        },
        422,
      ),
    });
    render();
    await screen.findByText('No rules yet');
    await userEvent.click(screen.getAllByRole('button', { name: 'Add rule' })[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Add rule' });
    await userEvent.type(within(dialog).getByLabelText(/^Name/), 'Evenings');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(await within(dialog).findByText("Value error, unknown language 'xx'")).toBeInTheDocument();
    expect(within(dialog).getByText('String should have at most 128 characters')).toBeInTheDocument();
  });

  it('edit saves with PUT; the switch toggles enabled; run now and delete', async () => {
    const stored = rule();
    const { calls } = mockApi({
      ...commonRoutes(),
      'GET /api/v1/rules': json([stored]),
      'PUT /api/v1/rules/4': json(stored),
      'POST /api/v1/rules/4/run': json({ id: 77, created: true, status: 'queued' }),
      'DELETE /api/v1/rules/4': json(null, 204),
    });
    render();
    await userEvent.click(await screen.findByRole('switch', { name: 'Enable Invented rule' }));
    await waitFor(async () => expect((await bodies(calls, 'PUT', '/rules/4'))[0]).toMatchObject({ name: 'Invented rule', enabled: false }));

    await userEvent.click(screen.getByRole('button', { name: 'Edit' }));
    const dialog = await screen.findByRole('dialog', { name: 'Edit rule' });
    const name = within(dialog).getByLabelText(/^Name/);
    await userEvent.clear(name);
    await userEvent.type(name, 'Renamed');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(async () => expect((await bodies(calls, 'PUT', '/rules/4'))[1]).toMatchObject({ name: 'Renamed', tags: ['learn'] }));

    await userEvent.click(screen.getByRole('button', { name: 'Run now' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/rules/4/run'))).toBe(true));

    await userEvent.click(screen.getByRole('button', { name: 'Delete' }));
    const confirm = await screen.findByRole('dialog', { name: 'Delete rule' });
    expect(within(confirm).getByText(/Delete the rule "Invented rule"\?/)).toBeInTheDocument();
    await userEvent.click(within(confirm).getByRole('button', { name: 'Delete rule' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true));
  });
});
