import { ActionIcon, Autocomplete, defaultOptionsFilter, Group, Loader, Stack, Text, Tooltip, type OptionsFilter } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { request } from '../../../api/client';
import { keys } from '../../../api/keys';
import type { components } from '../../../api/schema';
import type { WidgetProps } from '../extension';
import { getAt, type Values } from '../schema';
import classes from '../settings.module.css';

type ModelList = components['schemas']['ModelList'];
type Provider = 'anthropic' | 'openai_compatible';

/** fnmatch-style `*` and `?` of the price table's model patterns. ponytail: no `[seq]` classes. */
function matches(pattern: string, model: string): boolean {
  const source = pattern.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.');
  return new RegExp(`^${source}$`).test(model);
}

/** The whole list while the field holds a listed ID (opening it shows every model), else a search. */
const filter: OptionsFilter = (input) =>
  input.options.some((option) => 'value' in option && option.value === input.search)
    ? input.options.slice(0, input.limit)
    : (defaultOptionsFilter(input) as ReturnType<OptionsFilter>);

/** Whether the (unsaved) price table has an entry for the model, exact or by pattern. */
export function priced(section: Values | undefined, provider: string, model: string): boolean {
  const table = getAt(section, 'priceTable');
  return Array.isArray(table) && table.some((row) => {
    const entry = row as Values;
    return entry.provider === provider && typeof entry.model === 'string' && matches(entry.model, model);
  });
}

/**
 * Whether the provider's connection holds a key typed in this form while its base URL differs from
 * the one first shown (the saved one): the server sends a typed key wherever the URL points, so a
 * half-typed address must not receive it. The stored key is bound to its URL on the server.
 */
function movesTypedKey(connection: string, initial: string | undefined, provider: Provider): boolean {
  const name = provider === 'anthropic' ? 'anthropic' : 'openaiCompatible';
  const now: unknown = JSON.parse(connection);
  const key = getAt(now, `${name}.apiKey`);
  const before = initial === undefined ? undefined : getAt(JSON.parse(initial), `${name}.baseUrl`);
  return typeof key === 'string' && key !== '' && getAt(now, `${name}.baseUrl`) !== before;
}

interface ModelPickerProps {
  id: string;
  provider: Provider;
  /** The unsaved `translation` section: its provider connections and price table. */
  section: Values | undefined;
  value: string;
  onChange: (value: string) => void;
  error?: string;
  disabled?: boolean;
}

/**
 * The model field of one task (issue #11): a searchable list of the provider's models from
 * `POST /settings/translation/models` that still takes any typed ID (servers without a model list),
 * a refresh button, and short hints for a model without a price or outside the list.
 */
export function ModelPicker({ id, provider, section, value, onChange, error, disabled }: ModelPickerProps) {
  const { t } = useTranslation();
  const refresh = useRef(false);
  // Only the connection matters; typing a key or URL asks again once the typing pauses. A string,
  // so an equal connection from the next render is no change.
  const current = JSON.stringify({ anthropic: getAt(section, 'anthropic'), openaiCompatible: getAt(section, 'openaiCompatible') });
  const [debounced] = useDebouncedValue(current, 600);
  const [initial, setInitial] = useState(section === undefined ? undefined : current);
  if (initial === undefined && section !== undefined) setInitial(current);
  // The connection the user last asked for (refresh, opening the list): asked at once, never held.
  const [asked, setAsked] = useState<string | null>(null);
  const explicit = asked === current;
  const connection = explicit ? current : debounced;
  const held = !explicit && movesTypedKey(connection, initial, provider);
  const pending = connection !== current; // an answer for the previous connection is stale
  const list = useQuery({
    queryKey: keys.translationModels(provider, connection),
    queryFn: ({ signal }) => {
      const params = { provider, refresh: refresh.current || undefined };
      refresh.current = false;
      return request<ModelList>('POST', '/settings/translation/models', { params, body: JSON.parse(connection) as Values, signal });
    },
    staleTime: 5 * 60_000,
    retry: false,
    enabled: section !== undefined && !held,
  });
  const offered = (list.data?.models ?? []).filter((model) => model.lifecycle !== 'retired');
  const byId = new Map(offered.map((model) => [model.id, model]));
  const local = provider === 'anthropic' ? false : list.data?.local;
  const model = value.trim();
  const reload = () => {
    refresh.current = true;
    if (held || pending) setAsked(current);
    else void list.refetch();
  };
  const ask = () => {
    if (held || pending) setAsked(current);
  };
  const reason = list.error instanceof Error ? list.error.message : ''; // ApiError: the server's message

  return (
    <Stack gap={4} className={classes.long}>
      <Group gap={6} wrap="nowrap" align="flex-start">
        <Autocomplete
          id={id}
          flex={1}
          miw={0}
          data={offered.map((m) => m.id)}
          value={value}
          onChange={onChange}
          error={error}
          disabled={disabled}
          placeholder={t('models:placeholder')}
          filter={filter}
          limit={200}
          maxDropdownHeight={300}
          rightSection={pending || list.isFetching ? <Loader size={14} role="status" aria-label={t('models:loading')} data-loading /> : null}
          onDropdownOpen={ask}
          comboboxProps={{ withinPortal: true }}
          renderOption={({ option }) => {
            const info = byId.get(option.value);
            return (
              <Group gap="xs" justify="space-between" wrap="nowrap" w="100%">
                <Text size="sm" style={{ overflowWrap: 'anywhere' }}>
                  {option.value}
                </Text>
                {info?.lifecycle === 'deprecated' ? (
                  <Text size="xs" c="var(--parlarr-warning)" style={{ flexShrink: 0 }}>
                    {info.retiresAt ? t('models:retires', { date: info.retiresAt.slice(0, 10) }) : t('models:deprecated')}
                  </Text>
                ) : info?.displayName && info.displayName !== option.value ? (
                  <Text size="xs" c="var(--parlarr-text-secondary)" visibleFrom="sm" style={{ flexShrink: 0 }}>
                    {info.displayName}
                  </Text>
                ) : null}
              </Group>
            );
          }}
        />
        <Tooltip label={t('models:refresh')}>
          <ActionIcon variant="default" size={36} aria-label={t('models:refresh')} onClick={reload} disabled={disabled || list.isFetching}>
            <IconRefresh size={16} />
          </ActionIcon>
        </Tooltip>
      </Group>
      {held && !list.data && (
        <Text size="xs" c="var(--parlarr-text-secondary)" data-testid="model-list-held">
          {t('models:held')}
        </Text>
      )}
      {list.isError && !pending && (
        <Text size="xs" c="var(--parlarr-text-secondary)" data-testid="model-list-error">
          {t('models:unavailable', { reason })}
        </Text>
      )}
      {list.isSuccess && !pending && model !== '' && !byId.has(model) && (
        <Text size="xs" c="var(--parlarr-text-secondary)">
          {t('models:notListed', { model })}
        </Text>
      )}
      {local === false && model !== '' && !priced(section, provider, model) && (
        <Group gap={4} wrap="nowrap" align="flex-start" data-testid="model-no-price">
          <IconAlertTriangle size={14} color="var(--parlarr-warning)" aria-hidden style={{ flexShrink: 0, marginTop: 2 }} />
          <Text size="xs" c="var(--parlarr-text-secondary)">
            {t('models:noPrice')}
          </Text>
        </Group>
      )}
    </Stack>
  );
}

/** `x-widget: model-select` on `ModelRef.model`: the provider is the sibling `provider` field. */
export default function ModelSelectWidget({ id, path, root, value, onChange, error, disabled }: WidgetProps) {
  const provider = getAt(root, path.replace(/model$/, 'provider')) === 'openai_compatible' ? 'openai_compatible' : 'anthropic';
  return <ModelPicker id={id} provider={provider} section={root} value={typeof value === 'string' ? value : ''} onChange={onChange} error={error} disabled={disabled} />;
}
