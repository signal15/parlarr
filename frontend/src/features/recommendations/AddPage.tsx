import { Alert, Box, Button, Checkbox, Group, Loader, Paper, Select, Skeleton, Stack, Tabs, Text, TextInput } from '@mantine/core';
import { useDebouncedValue, useMediaQuery } from '@mantine/hooks';
import { IconAlertTriangle, IconArrowUp, IconFolder, IconMovie, IconSearch } from '@tabler/icons-react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useSearchParams } from 'react-router';
import { api, mediaUrl } from '../../api/client';
import { keys } from '../../api/keys';
import { EmptyState } from '../../components/EmptyState';
import { ErrorState } from '../../components/ErrorState';
import { Page } from '../../components/Page';
import { PosterImage } from '../../components/PosterImage';
import { formatBytes, formatDuration, formatUsd } from '../../lib/format';
import { alertStyles } from '../../theme/tone';
import { useLanguages } from '../settings/queries';
import {
  announceGenerate,
  LAYOUTS,
  useLanguageSettings,
  type EstimateResponse,
  type FilesystemListing,
  type GenerateRequest,
  type GenerateResponse,
  type LayoutMode,
  type SearchResult,
} from './data';
import classes from './recommendations.module.css';

const MIN_TERM = 2;

/** Search the library by title; a result opens its detail page, where Generate lives. */
function LibrarySearch() {
  const { t } = useTranslation();
  const [term, setTerm] = useState('');
  const [debounced] = useDebouncedValue(term.trim(), 300);
  const search = useQuery({
    queryKey: keys.librarySearch(debounced),
    queryFn: ({ signal }) => api.get<SearchResult[]>('/library/search', { term: debounced, limit: 40 }, signal),
    enabled: debounced.length >= MIN_TERM,
  });
  return (
    <Stack gap="md">
      <TextInput
        label={t('recommendations:add.search')}
        placeholder={t('recommendations:add.searchPlaceholder')}
        leftSection={<IconSearch size={16} aria-hidden />}
        rightSection={search.isFetching ? <Loader size={14} /> : null}
        value={term}
        onChange={(event) => setTerm(event.currentTarget.value)}
        maw={480}
        type="search"
        data-autofocus
      />
      {debounced.length < MIN_TERM ? (
        <Text size="sm" c="var(--parlarr-text-secondary)">
          {t('recommendations:add.searchHint')}
        </Text>
      ) : search.isError ? (
        <ErrorState error={search.error} onRetry={() => void search.refetch()} section />
      ) : search.isPending ? (
        <div className={classes.results} data-loading>
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} h={200} radius="md" />
          ))}
        </div>
      ) : search.data.length === 0 ? (
        <EmptyState icon={IconMovie} title={t('recommendations:add.noResults', { term: debounced })} description={t('recommendations:add.noResultsHint')} />
      ) : (
        <div className={classes.results} role="list">
          {search.data.map((result) => (
            <div key={`${result.kind}:${result.id}`} role="listitem">
            <Link
              to={result.kind === 'movie' ? `/movies/${result.id}` : `/series/${result.id}`}
              className={classes.resultCard}
            >
              <div className={classes.resultPoster}>
                <PosterImage title={result.title} src={result.posterUrl ? mediaUrl(result.posterUrl) : null} width={108} />
              </div>
              <Text size="sm" fw={600} lineClamp={2}>
                {result.title}
              </Text>
              <Text size="xs" c="var(--parlarr-text-secondary)">
                {[result.year, t(`recommendations:kind.${result.kind}`)].filter(Boolean).join(' · ')}
              </Text>
            </Link>
            </div>
          ))}
        </div>
      )}
    </Stack>
  );
}

/** Pick video files inside the library roots and generate them (03-ui.md §5.8). */
function ByPath() {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const [path, setPath] = useState('');
  const [typed, setTyped] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [language, setLanguage] = useState<string>('auto');
  const [layout, setLayout] = useState<string>('default');
  const [skipped, setSkipped] = useState<GenerateResponse['skipped']>([]);
  const languages = useLanguages();
  const settings = useLanguageSettings();
  const listing = useQuery({
    queryKey: keys.filesystem(path),
    queryFn: ({ signal }) => api.get<FilesystemListing>('/filesystem', path ? { path } : {}, signal),
  });
  const generate = useMutation({
    mutationFn: (body: GenerateRequest) => api.post<GenerateResponse>('/generate', body),
    onSuccess: (result) => {
      setSkipped(result.skipped);
      if (result.jobs.length) setSelected([]);
      announceGenerate(result);
    },
  });
  // Cost and time of the selection before anything runs (spec lesson 10); a POST, so not cached.
  const estimate = useMutation({
    mutationFn: (body: { videoPaths: string[]; language: string | null }) => api.post<EstimateResponse>('/estimate', body),
  });
  const { mutate: estimateNow, reset: resetEstimate } = estimate;
  useEffect(() => {
    if (selected.length) estimateNow({ videoPaths: selected, language: language === 'auto' ? null : language });
    else resetEstimate();
  }, [selected, language, estimateNow, resetEstimate]);
  const go = (next: string) => {
    setPath(next);
    setTyped(next);
  };
  const nameOf = (code: string) => languages.data?.find((l) => l.code === code)?.name ?? code;
  const toggle = (file: string) => setSelected((current) => (current.includes(file) ? current.filter((f) => f !== file) : [...current, file]));
  const entries = listing.data?.entries ?? [];

  return (
    <Stack gap="md">
      <Paper withBorder p="sm" radius="md">
        <Stack gap="sm">
          <Group gap="xs" wrap="nowrap">
            <TextInput
              flex={1}
              miw={0}
              ff="monospace"
              aria-label={t('recommendations:add.path')}
              placeholder={t('recommendations:add.roots')}
              value={typed}
              onChange={(event) => setTyped(event.currentTarget.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault();
                  go(typed.trim());
                }
              }}
            />
            <Button variant="default" leftSection={<IconArrowUp size={16} />} disabled={!path} onClick={() => go(listing.data?.parent ?? '')}>
              {t('recommendations:add.up')}
            </Button>
          </Group>
          {listing.isPending && (
            <Stack gap={4} data-loading>
              {Array.from({ length: 6 }, (_, i) => (
                <Skeleton key={i} h={36} />
              ))}
            </Stack>
          )}
          {listing.isError && <ErrorState error={listing.error} onRetry={() => void listing.refetch()} section />}
          {listing.data && entries.length === 0 && (
            <Text size="sm" c="var(--parlarr-text-secondary)" py="sm">
              {t('recommendations:add.emptyFolder')}
            </Text>
          )}
          {entries.length > 0 && (
          <Box role="list" aria-label={t('recommendations:add.browser')} mah={mobile ? undefined : 420} style={{ overflowY: 'auto' }}>
            {entries.map((entry) =>
              entry.type === 'directory' ? (
                <div key={entry.path} role="listitem">
                  <button type="button" className={classes.entry} onClick={() => go(entry.path)}>
                    <IconFolder size={18} color="var(--parlarr-accent)" aria-hidden />
                    <Text span size="sm" className={classes.entryName}>
                      {entry.name}
                    </Text>
                  </button>
                </div>
              ) : (
                <Box key={entry.path} role="listitem" className={classes.entry}>
                  <Checkbox
                    checked={selected.includes(entry.path)}
                    onChange={() => toggle(entry.path)}
                    aria-label={t('recommendations:add.selectFile', { name: entry.name })}
                    label={
                      <Text span size="sm" className={classes.entryName}>
                        {entry.name}
                      </Text>
                    }
                    styles={{ body: { alignItems: 'center' }, labelWrapper: { minWidth: 0 } }}
                    style={{ flex: 1, minWidth: 0 }}
                  />
                  {entry.size != null && (
                    <Text size="xs" c="var(--parlarr-text-dimmed)" className={classes.nowrap}>
                      {formatBytes(entry.size)}
                    </Text>
                  )}
                </Box>
              ),
            )}
          </Box>
          )}
        </Stack>
      </Paper>
      <Group gap="md" align="flex-end" wrap="wrap">
        <Select
          w={mobile ? '100%' : 220}
          label={t('recommendations:add.language')}
          value={language}
          onChange={(value) => setLanguage(value ?? 'auto')}
          allowDeselect={false}
          data={[
            { value: 'auto', label: t('recommendations:add.automatic') },
            ...(settings.data?.learningLanguages ?? []).map((l) => ({ value: l.code, label: nameOf(l.code) })),
          ]}
        />
        <Select
          w={mobile ? '100%' : 180}
          label={t('recommendations:add.layout')}
          value={layout}
          onChange={(value) => setLayout(value ?? 'default')}
          allowDeselect={false}
          data={['default', ...LAYOUTS].map((value) => ({ value, label: t(`recommendations:rules.layout.${value}`) }))}
        />
        <Group gap="sm" ml={mobile ? undefined : 'auto'} wrap="wrap">
          <Stack gap={0} aria-live="polite">
            <Text size="sm">{t('recommendations:add.selected', { count: selected.length })}</Text>
            {selected.length > 0 && (
              <Text size="xs" c="var(--parlarr-text-secondary)">
                {estimate.data
                  ? estimate.data.totalCostUsd === null
                    ? t('recommendations:add.estimateUnknown', { time: formatDuration(estimate.data.totalSeconds * 1000) })
                    : t('recommendations:add.estimate', {
                        cost: formatUsd(estimate.data.totalCostUsd),
                        time: formatDuration(estimate.data.totalSeconds * 1000),
                      })
                  : estimate.isError
                    ? t('recommendations:add.estimateUnavailable')
                    : t('common:states.estimating')}
              </Text>
            )}
          </Stack>
          {selected.length > 0 && (
            <Button variant="subtle" color="gray" onClick={() => setSelected([])}>
              {t('recommendations:add.clear')}
            </Button>
          )}
          <Button
            disabled={selected.length === 0}
            loading={generate.isPending}
            onClick={() =>
              generate.mutate({
                videoPaths: selected,
                regenerate: false,
                language: language === 'auto' ? null : language,
                layout: layout === 'default' ? null : (layout as LayoutMode),
              })
            }
          >
            {t('recommendations:add.generate')}
          </Button>
        </Group>
      </Group>
      {generate.error && (
        <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('danger')} role="alert">
          {generate.error.message}
        </Alert>
      )}
      {skipped.length > 0 && (
        <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')} title={t('recommendations:add.skippedTitle')}>
          <Stack gap={2}>
            {skipped.map((item) => (
              <Text key={item.videoPath} size="sm" className={classes.crumbs}>
                {item.videoPath}: {item.reason}
              </Text>
            ))}
          </Stack>
        </Alert>
      )}
    </Stack>
  );
}

/** Add manually (03-ui.md §5.8): from the library by title, or by file path. */
export function AddPage() {
  const { t } = useTranslation();
  const [search, setSearch] = useSearchParams();
  const tab = search.get('tab') === 'path' ? 'path' : 'library';
  return (
    <Page pageId="recommendations-add" title={t('recommendations:titles.add')}>
      <Tabs
        value={tab}
        onChange={(value) =>
          setSearch(
            (current) => {
              const next = new URLSearchParams(current);
              if (value === 'path') next.set('tab', 'path');
              else next.delete('tab');
              return next;
            },
            { replace: true },
          )
        }
        keepMounted={false}
      >
        <Tabs.List mb="md">
          <Tabs.Tab value="library" leftSection={<IconSearch size={16} aria-hidden />}>
            {t('recommendations:add.tabs.library')}
          </Tabs.Tab>
          <Tabs.Tab value="path" leftSection={<IconFolder size={16} aria-hidden />}>
            {t('recommendations:add.tabs.path')}
          </Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="library">
          <LibrarySearch />
        </Tabs.Panel>
        <Tabs.Panel value="path">
          <ByPath />
        </Tabs.Panel>
      </Tabs>
    </Page>
  );
}
