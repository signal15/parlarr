import { CloseButton, Combobox, Group, Kbd, Loader, Text, TextInput, useCombobox } from '@mantine/core';
import { useDebouncedValue, useHotkeys } from '@mantine/hooks';
import { IconSearch } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { getApiKey } from '../api/client';
import { keys } from '../api/keys';
import type { SearchResult } from '../api/shell-types';
import { PosterImage } from '../components/PosterImage';
import { errorMessage } from '../lib/errors';

export type SearchFn = (term: string, signal: AbortSignal) => Promise<SearchResult[]>;

const MIN_CHARS = 2;
const DEBOUNCE_MS = 250;

/** Poster URLs from the API get the key as `apikey` (the browser loads them itself, D-U10). */
function posterSrc(url: string | null): string | null {
  if (!url) return null;
  return `${url}${url.includes('?') ? '&' : '?'}apikey=${encodeURIComponent(getApiKey() ?? '')}`;
}

interface TopSearchProps {
  /** Library search (`GET /library/search?term&limit=8`), wired by PR-16; without it only the
   * "Search movies/series for …" rows are offered. */
  search?: SearchFn;
  /** Mobile overlay: focus on mount and report when the user leaves. */
  autoFocus?: boolean;
  onDone?: () => void;
}

/**
 * Header search (03-ui.md §3.4): `/` or Ctrl/Cmd+K focuses it, results are grouped Movies/Series
 * with arrow-key navigation, and two rows always hand the term to the Movies or Series list.
 */
export function TopSearch({ search, autoFocus, onDone }: TopSearchProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const input = useRef<HTMLInputElement>(null);
  const [term, setTerm] = useState('');
  const trimmed = term.trim();
  const [debounced] = useDebouncedValue(trimmed, DEBOUNCE_MS);
  const combobox = useCombobox({ onDropdownClose: () => combobox.resetSelectedOption() });

  useHotkeys([
    ['/', () => input.current?.focus()],
    ['mod+K', () => input.current?.focus()],
  ]);

  const results = useQuery({
    queryKey: keys.librarySearch(debounced),
    queryFn: ({ signal }) => (search ? search(debounced, signal) : Promise.resolve([])),
    enabled: !!search && debounced.length >= MIN_CHARS,
    staleTime: 60_000,
  });

  const finish = () => {
    setTerm('');
    combobox.closeDropdown();
    input.current?.blur();
    onDone?.();
  };

  const onSubmit = (value: string) => {
    const [kind, id] = value.split(':');
    if (kind === 'goto-movies' || kind === 'goto-series') {
      navigate(`/${kind.slice(5)}?search=${encodeURIComponent(trimmed)}`);
    } else {
      navigate(`/${kind === 'movie' ? 'movies' : 'series'}/${id}`);
    }
    finish();
  };

  const rows = results.data ?? [];
  const group = (kind: 'movie' | 'series') => {
    const items = rows.filter((r) => r.kind === kind);
    if (items.length === 0) return null;
    return (
      <Combobox.Group label={t(kind === 'movie' ? 'shell:search.movies' : 'shell:search.series')}>
        {items.map((r) => (
          <Combobox.Option key={`${r.kind}:${r.id}`} value={`${r.kind}:${r.id}`}>
            <Group gap="sm" wrap="nowrap">
              <PosterImage title={r.title} src={posterSrc(r.posterUrl)} width={32} />
              <div style={{ minWidth: 0 }}>
                <Text size="sm" fw={500} truncate>
                  {r.title}
                </Text>
                {r.year != null && (
                  <Text size="xs" c="var(--parlarr-text-dimmed)">
                    {r.year}
                  </Text>
                )}
              </div>
            </Group>
          </Combobox.Option>
        ))}
      </Combobox.Group>
    );
  };

  const searched = !!search && results.isSuccess && debounced === trimmed;

  return (
    <Combobox store={combobox} onOptionSubmit={onSubmit} position="bottom-start">
      <Combobox.Target>
        <TextInput
          ref={input}
          w="100%"
          value={term}
          autoFocus={autoFocus}
          placeholder={t('shell:search.placeholder')}
          aria-label={t('shell:search.label')}
          leftSection={<IconSearch size={16} aria-hidden />}
          rightSection={
            results.isFetching ? (
              <Loader size={14} />
            ) : term ? (
              <CloseButton size="sm" aria-label={t('shell:search.clear')} onClick={finish} />
            ) : (
              <Kbd size="xs" visibleFrom="sm">
                /
              </Kbd>
            )
          }
          onChange={(e) => {
            setTerm(e.currentTarget.value);
            combobox.openDropdown();
            combobox.updateSelectedOptionIndex();
          }}
          onFocus={() => combobox.openDropdown()}
          onBlur={() => {
            combobox.closeDropdown();
            if (!term) onDone?.();
          }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') finish();
          }}
        />
      </Combobox.Target>
      <Combobox.Dropdown hidden={trimmed.length < MIN_CHARS} miw={320}>
        <Combobox.Options aria-label={t('shell:search.label')}>
          {results.isError && (
            <Text size="sm" c="var(--parlarr-text-dimmed)" px="sm" py="xs">
              {t('shell:search.failed', { message: errorMessage(results.error, t) })}
            </Text>
          )}
          {group('movie')}
          {group('series')}
          {searched && rows.length === 0 && <Combobox.Empty>{t('shell:search.noResults')}</Combobox.Empty>}
          <Combobox.Group label={t('shell:search.inLists')}>
            <Combobox.Option value="goto-movies">{t('shell:search.searchMovies', { term: trimmed })}</Combobox.Option>
            <Combobox.Option value="goto-series">{t('shell:search.searchSeries', { term: trimmed })}</Combobox.Option>
          </Combobox.Group>
        </Combobox.Options>
      </Combobox.Dropdown>
    </Combobox>
  );
}
