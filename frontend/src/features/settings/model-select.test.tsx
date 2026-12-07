import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { apiError, json, mockApi, renderUi } from '../../test/utils';
import { mockSectionValues } from './fixtures/schema';
import type { Values } from './schema';
import { modelList } from './fixtures/models';
import { renderSettings, settingsServer } from './testUtils';
import ModelSelectWidget, { priced } from './widgets/model-select';

const URL_PATH = 'POST /api/v1/settings/translation/models';

function Harness({ section, path, initial, onValue }: { section: Values; path: string; initial: string; onValue: (value: unknown) => void }) {
  const [value, setValue] = useState<unknown>(initial);
  return (
    <>
      <label htmlFor="m">Model</label>
      <ModelSelectWidget
        schema={{}}
        rootSchema={{}}
        root={section}
        path={path}
        id="m"
        labelId="m-label"
        label="Model"
        value={value}
        onChange={(next) => {
          setValue(next);
          onValue(next);
        }}
      />
    </>
  );
}

function render({ path = 'models.translation.model', initial = 'claude-sonnet-example', section = mockSectionValues().translation } = {}) {
  const changes: unknown[] = [];
  renderUi(<Harness section={section} path={path} initial={initial} onValue={(v) => changes.push(v)} />);
  return changes;
}

const listServer = () =>
  mockApi({ [URL_PATH]: (request) => json(modelList(new URL(request.url).searchParams.get('provider') ?? '')) });

describe('model-select', () => {
  it("lists the provider's models without the retired ones and shows retirement dates", async () => {
    const { calls } = listServer();
    const changes = render();
    await userEvent.click(screen.getByRole('combobox', { name: 'Model' }));
    expect(await screen.findByRole('option', { name: /claude-haiku-example/ })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /claude-sonnet-older/ })).toHaveTextContent('retires 2027-03-01');
    expect(screen.queryByRole('option', { name: /claude-sonnet-oldest/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('option', { name: /claude-haiku-example/ }));
    expect(changes.at(-1)).toBe('claude-haiku-example');
    const request = calls[0];
    expect(new URL(request.url).searchParams.get('provider')).toBe('anthropic');
    // Only the provider connections travel; the stored key stays on the server.
    expect(Object.keys((await request.json()) as Values).sort()).toEqual(['anthropic', 'openaiCompatible']);
  });

  it('accepts a typed ID that is not in the list and says so', async () => {
    listServer();
    const changes = render({ initial: '' });
    const input = screen.getByRole('combobox', { name: 'Model' });
    await userEvent.type(input, 'claude-private-preview');
    expect(changes.at(-1)).toBe('claude-private-preview');
    expect(await screen.findByText("claude-private-preview is not in the provider's model list.")).toBeInTheDocument();
  });

  it('refresh asks the server again past its cache', async () => {
    const { calls } = listServer();
    render();
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(new URL(calls[0].url).searchParams.get('refresh')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Refresh the model list' }));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(new URL(calls[1].url).searchParams.get('refresh')).toBe('true');
  });

  it('hints at a missing price, but not for a priced pattern or a local server', async () => {
    listServer();
    render({ initial: 'claude-sonnet-older' });
    expect(await screen.findByTestId('model-no-price')).toHaveTextContent('No price for this model in the price table');
    const section = mockSectionValues().translation;
    expect(priced(section, 'anthropic', 'claude-haiku-example')).toBe(true); // "claude-haiku-*"
    expect(priced(section, 'openai_compatible', 'claude-haiku-example')).toBe(false);
  });

  it('a local OpenAI-compatible server gets no price hint; the provider is the sibling field', async () => {
    const { calls } = listServer();
    render({ path: 'models.review.model', initial: 'unpriced-local-model' });
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(new URL(calls[0].url).searchParams.get('provider')).toBe('openai_compatible');
    expect(await screen.findByText(/unpriced-local-model is not in/)).toBeInTheDocument();
    expect(screen.queryByTestId('model-no-price')).not.toBeInTheDocument();
  });

  it('without a model list the field still takes a typed ID', async () => {
    mockApi({ [URL_PATH]: () => apiError(502, 'upstream_error', 'the model list could not be fetched: connection failed') });
    const changes = render({ initial: '' });
    expect(await screen.findByTestId('model-list-error')).toHaveTextContent(
      'Model list unavailable (the model list could not be fetched: connection failed). You can still type a model ID.',
    );
    await userEvent.type(screen.getByRole('combobox', { name: 'Model' }), 'my-model');
    expect(changes.at(-1)).toBe('my-model');
  });

  it('Settings → Translation shows a picker for each model field, listing its own provider', async () => {
    const { calls } = settingsServer();
    renderSettings('translation');
    const pickers = await screen.findAllByRole('combobox', { name: 'Model' });
    expect(pickers.map((p) => (p as HTMLInputElement).value)).toEqual(['claude-sonnet-example', 'local-reviewer-8b']);
    await waitFor(() => {
      const providers = calls.filter((c) => c.url.includes('/translation/models')).map((c) => new URL(c.url).searchParams.get('provider'));
      expect(new Set(providers)).toEqual(new Set(['anthropic', 'openai_compatible']));
    });
    expect(screen.getAllByRole('button', { name: 'Refresh the model list' })).toHaveLength(2);
  });

  it('a typed key asks once, after the typing pauses, and hides the stale error meanwhile', async () => {
    const keysSent: unknown[] = [];
    mockApi({
      [URL_PATH]: async (request) => {
        const body = (await request.json()) as { anthropic: Values };
        keysSent.push(body.anthropic.apiKey);
        return body.anthropic.apiKey ? json(modelList('anthropic')) : apiError(502, 'upstream_error', 'HTTP 401: invalid x-api-key');
      },
    });
    function KeyHarness() {
      const [section, setSection] = useState<Values>(mockSectionValues().translation);
      return (
        <>
          <label htmlFor="k">Key</label>
          <input id="k" onChange={(event) => setSection({ ...section, anthropic: { ...(section.anthropic as Values), apiKey: event.target.value } })} />
          <label htmlFor="m">Model</label>
          <ModelSelectWidget schema={{}} rootSchema={{}} root={section} path="models.translation.model" id="m" labelId="m-label" label="Model" value="claude-sonnet-example" onChange={() => undefined} />
        </>
      );
    }
    renderUi(<KeyHarness />);
    expect(await screen.findByTestId('model-list-error')).toHaveTextContent('HTTP 401');
    await userEvent.type(screen.getByLabelText('Key'), 'sk-new');
    expect(screen.queryByTestId('model-list-error')).not.toBeInTheDocument(); // stale while typing
    await waitFor(() => expect(keysSent).toEqual([null, 'sk-new']), { timeout: 3000 }); // not per keystroke
    await userEvent.click(screen.getByRole('combobox', { name: 'Model' }));
    expect(await screen.findByRole('option', { name: /claude-haiku-example/ })).toBeInTheDocument();
  });
  it('a typed key never goes to a half-typed address: the list waits for an explicit ask', async () => {
    const sent: Values[] = [];
    mockApi({
      [URL_PATH]: async (request) => {
        sent.push(((await request.json()) as { openaiCompatible: Values }).openaiCompatible);
        return json(modelList('openai_compatible'));
      },
    });
    function UrlHarness() {
      const [section, setSection] = useState<Values>(mockSectionValues().translation);
      const set = (field: string, value: string) =>
        setSection((prev) => ({ ...prev, openaiCompatible: { ...(prev.openaiCompatible as Values), [field]: value } }));
      return (
        <>
          <label htmlFor="k">Key</label>
          <input id="k" onChange={(event) => set('apiKey', event.target.value)} />
          <label htmlFor="u">URL</label>
          <input id="u" onChange={(event) => set('baseUrl', event.target.value)} />
          <label htmlFor="m">Model</label>
          <ModelSelectWidget schema={{}} rootSchema={{}} root={section} path="models.review.model" id="m" labelId="m-label" label="Model" value="local-reviewer-8b" onChange={() => undefined} />
        </>
      );
    }
    renderUi(<UrlHarness />);
    await waitFor(() => expect(sent).toHaveLength(1)); // the saved connection, with the stored key
    await userEvent.type(screen.getByLabelText('Key'), 'sk-typed');
    await waitFor(() => expect(sent).toHaveLength(2)); // same address: asked once the typing pauses
    await userEvent.type(screen.getByLabelText('URL'), 'http://10.0.0.1');
    await new Promise((resolve) => setTimeout(resolve, 900)); // past the debounce
    expect(sent).toHaveLength(2);
    expect(screen.getByTestId('model-list-held')).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('URL'), '0:8000/v1');
    await userEvent.click(screen.getByRole('combobox', { name: 'Model' }));
    await waitFor(() => expect(sent).toHaveLength(3));
    expect(sent[2]).toMatchObject({ apiKey: 'sk-typed', baseUrl: 'http://10.0.0.10:8000/v1' });
  });
});
