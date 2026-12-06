import { ActionIcon, Alert, Anchor, Button, Collapse, Group, Loader, SegmentedControl, Select, Skeleton, Slider, Stack, Text, Tooltip, UnstyledButton } from '@mantine/core';
import { useDebouncedValue, useMediaQuery } from '@mantine/hooks';
import { IconAlertTriangle, IconChevronDown, IconExternalLink, IconFolderOpen, IconInfoCircle, IconX } from '@tabler/icons-react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useCallback, useState, type ImgHTMLAttributes } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { api, ApiError, request } from '../../../api/client';
import type { components } from '../../../api/schema';
import { keys } from '../../../api/keys';
import { ErrorState } from '../../../components/ErrorState';
import { alertStyles } from '../../../theme/tone';
import type { TabExtensionProps } from '../extension';
import { FileBrowser } from '../FileBrowser';
import { languageLabel, useLanguages } from '../queries';
import styles from './output_style.module.css';

type PreviewRequest = components['schemas']['PreviewRequest'];
type Layout = PreviewRequest['layout'];
interface Preview {
  blob: Blob;
  durationMs: number | null;
}

/** Debounce of 03-ui.md §7.6: one preview request per pause in editing. */
export const PREVIEW_DEBOUNCE_MS = 600;
const DEFAULT_LANGUAGE = 'fr';
const UNKNOWN_DURATION_S = 3 * 3600;

/** `POST /style/preview` → PNG and the video's duration. Errors become `ApiError`. */
export async function fetchPreview(body: PreviewRequest, signal?: AbortSignal): Promise<Preview> {
  const res = await request<Response>('POST', '/style/preview', { body, signal, raw: true });
  const duration = res.headers.get('X-Video-Duration-Ms');
  return { blob: await res.blob(), durationMs: duration ? Number(duration) : null };
}

/** Shows a PNG blob through an object URL that is revoked when the blob changes or unmounts. */
function BlobImage({ blob, ...props }: { blob: Blob } & ImgHTMLAttributes<HTMLImageElement> & { 'data-testid'?: string }) {
  const attach = useCallback(
    (img: HTMLImageElement | null) => {
      if (!img) return;
      const url = URL.createObjectURL(blob);
      img.src = url;
      return () => URL.revokeObjectURL(url);
    },
    [blob],
  );
  return <img ref={attach} {...props} />;
}

/** The full 1920 px frame in a new tab; its object URL is released after a minute. */
function openFullSize(blob: Blob) {
  const url = URL.createObjectURL(blob);
  window.open(url, '_blank', 'noopener');
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

const clock = (seconds: number) => {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  const mm = String(m).padStart(h ? 2 : 1, '0');
  return `${h ? `${h}:` : ''}${mm}:${String(s).padStart(2, '0')}`;
};

/**
 * Live preview of Settings → Output & Style (03-ui.md §7.6): a sticky right column from `lg` up
 * (output_style.module.css), a collapsible panel above the form below that. Every edit of the
 * unsaved form, debounced, renders a frame on the server with ffmpeg and libass.
 */
export function Before({ values }: TabExtensionProps) {
  const { t } = useTranslation();
  const wide = useMediaQuery('(min-width: 75em)');
  const [open, setOpen] = useState(true);
  const style = values.output_style;
  const savedLayout = style?.layout === 'column' ? 'column' : 'inline';
  const [layout, setLayout] = useState<Layout | null>(null);
  const [language, setLanguage] = useState<string | null>(null);
  const [source, setSource] = useState<'neutral' | 'video'>('neutral');
  const [videoPath, setVideoPath] = useState<string | null>(null);
  const [positionS, setPositionS] = useState(60);
  const [browsing, setBrowsing] = useState(false);

  const languagesSection = useQuery({
    queryKey: keys.settings('languages'),
    queryFn: ({ signal }) => api.get<Record<string, unknown>>('/settings/languages', undefined, signal),
  });
  const allLanguages = useLanguages();
  const learningRows = languagesSection.data?.learningLanguages;
  const learning = Array.isArray(learningRows) ? (learningRows as { code?: unknown }[]).map((l) => String(l.code ?? '')).filter(Boolean) : [];
  const codes = learning.length ? learning : (allLanguages.data ?? []).map((l) => l.code);
  const languageOptions = codes.map((code) => {
    const found = allLanguages.data?.find((l) => l.code === code);
    return { value: code, label: found ? languageLabel(found) : code };
  });
  const chosenLanguage = language ?? learning[0] ?? DEFAULT_LANGUAGE;
  const chosenLayout = layout ?? savedLayout;
  const video = source === 'video' ? videoPath : null;

  const body: PreviewRequest | null = style
    ? { style: style as PreviewRequest['style'], layout: chosenLayout, language: chosenLanguage, videoPath: video, positionMs: video ? Math.round(positionS * 1000) : 0 }
    : null;
  const [debounced] = useDebouncedValue(body ? JSON.stringify(body) : null, PREVIEW_DEBOUNCE_MS);
  const visible = open || !!wide;
  const preview = useQuery({
    queryKey: ['style', 'preview', debounced],
    queryFn: ({ signal }) => fetchPreview(JSON.parse(debounced ?? '{}') as PreviewRequest, signal),
    enabled: !!debounced && visible && (source === 'neutral' || !!videoPath),
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: Infinity,
    gcTime: 30_000,
  });

  // The last frame that rendered stays on screen while a new one loads or the style is invalid.
  const [lastGood, setLastGood] = useState<Preview | null>(null);
  if (preview.data && !preview.isPlaceholderData && preview.data !== lastGood) setLastGood(preview.data);
  const shown = preview.data ?? lastGood;
  const blob = shown?.blob;
  const durationMs = video ? (shown?.durationMs ?? null) : null;

  const error = preview.error instanceof ApiError ? preview.error : null;
  const libassMissing = error?.code === 'libass_unavailable' || error?.code === 'fonts_unavailable';
  const invalid = error?.code === 'validation_error';
  const busy = preview.isFetching || (body !== null && JSON.stringify(body) !== debounced);
  const maxS = durationMs ? Math.max(1, Math.floor(durationMs / 1000)) : UNKNOWN_DURATION_S;

  // No output_style section (or not loaded yet): nothing to preview.
  if (!style) return null;

  let frame;
  if (libassMissing) {
    frame = (
      <Alert variant="light" icon={<IconAlertTriangle size={18} />} styles={alertStyles('warning')} title={t('style:preview.unavailableTitle')} data-testid="preview-unavailable">
        <Text size="sm">{t(error?.code === 'fonts_unavailable' ? 'style:preview.noFonts' : 'style:preview.noLibass')}</Text>
        <Anchor component={Link} to="/system/status" size="sm" fw={500} underline="always" c="var(--parlarr-text)">
          {t('style:preview.systemStatus')}
        </Anchor>
      </Alert>
    );
  } else if (preview.isError && !invalid) {
    frame = <ErrorState error={preview.error} onRetry={() => void preview.refetch()} section />;
  } else if (source === 'video' && !videoPath) {
    frame = (
      <UnstyledButton className={styles.placeholder} onClick={() => setBrowsing(true)}>
        <IconFolderOpen size={22} aria-hidden />
        <Text size="sm">{t('style:preview.pickVideo')}</Text>
      </UnstyledButton>
    );
  } else if (!blob) {
    frame = <Skeleton className={styles.frame} radius="sm" data-loading aria-label={t('common:states.loading')} />;
  } else {
    frame = (
      <div className={styles.frame}>
        <BlobImage blob={blob} alt={t('style:preview.alt')} className={styles.image} data-testid="preview-image" />
        {busy && (
          <div className={styles.overlay} role="status" aria-label={t('style:preview.updating')}>
            <Loader size="sm" />
          </div>
        )}
      </div>
    );
  }

  return (
    <section className={styles.panel} aria-labelledby="style-preview-title" data-testid="style-preview">
      <Group justify="space-between" wrap="nowrap" gap="xs" mb={visible ? 'sm' : 0}>
        <Text component="h2" id="style-preview-title" className={styles.title}>
          {t('style:preview.title')}
        </Text>
        <Group gap={4} wrap="nowrap">
          {blob && visible && (
            <Tooltip label={t('style:preview.fullSize')}>
              <ActionIcon onClick={() => openFullSize(blob)} variant="subtle" color="gray" aria-label={t('style:preview.fullSize')}>
                <IconExternalLink size={16} />
              </ActionIcon>
            </Tooltip>
          )}
          {!wide && (
            <ActionIcon
              variant="subtle"
              color="gray"
              onClick={() => setOpen((o) => !o)}
              aria-expanded={open}
              aria-controls="style-preview-body"
              aria-label={t(open ? 'style:preview.collapse' : 'style:preview.expand')}
            >
              <IconChevronDown size={18} style={{ transform: open ? 'rotate(180deg)' : undefined, transition: 'transform 150ms' }} />
            </ActionIcon>
          )}
        </Group>
      </Group>
      <Collapse expanded={visible} id="style-preview-body">
        <Stack gap="sm">
          {frame}
          {invalid && (
            <Text size="xs" c="var(--parlarr-warning)" role="status">
              {t('style:preview.invalid')}
            </Text>
          )}
          <div className={styles.controls}>
            <Text size="sm" fw={500} aria-hidden>
              {t('style:preview.layout')}
            </Text>
            <SegmentedControl
              size="xs"
              fullWidth
              aria-label={t('style:preview.layoutName')}
              value={chosenLayout}
              onChange={(v) => setLayout(v as Layout)}
              data={[
                { value: 'inline', label: t('settings:output_style.layout.options.inline') },
                { value: 'column', label: t('settings:output_style.layout.options.column') },
              ]}
            />
            <Text size="sm" fw={500} component="label" htmlFor="preview-language">
              {t('style:preview.language')}
            </Text>
            <Select
              id="preview-language"
              aria-label={t('style:preview.languageName')}
              size="xs"
              searchable
              data={languageOptions.length ? languageOptions : [{ value: chosenLanguage, label: chosenLanguage }]}
              value={chosenLanguage}
              onChange={(v) => v && setLanguage(v)}
              allowDeselect={false}
              comboboxProps={{ withinPortal: true }}
            />
            <Text size="sm" fw={500} aria-hidden>
              {t('style:preview.source')}
            </Text>
            <SegmentedControl
              size="xs"
              fullWidth
              aria-label={t('style:preview.sourceName')}
              value={source}
              onChange={(v) => {
                const next = v as 'neutral' | 'video';
                setSource(next);
                if (next === 'video' && !videoPath) setBrowsing(true);
              }}
              data={[
                { value: 'neutral', label: t('style:preview.neutral') },
                { value: 'video', label: t('style:preview.video') },
              ]}
            />
            {source === 'video' && (
              <>
                <Text size="sm" fw={500}>
                  {t('style:preview.file')}
                </Text>
                <Group gap={6} wrap="nowrap" miw={0}>
                  <Text size="xs" ff="monospace" truncate flex={1} miw={0} title={videoPath ?? undefined} data-testid="preview-video">
                    {videoPath ? videoPath.slice(videoPath.lastIndexOf('/') + 1) : t('style:preview.noVideo')}
                  </Text>
                  <Button size="compact-xs" variant="default" leftSection={<IconFolderOpen size={14} />} onClick={() => setBrowsing(true)}>
                    {t('style:preview.browse')}
                  </Button>
                  {videoPath && (
                    <ActionIcon
                      size="sm"
                      variant="subtle"
                      color="gray"
                      aria-label={t('style:preview.clearVideo')}
                      onClick={() => {
                        setVideoPath(null);
                        setSource('neutral');
                      }}
                    >
                      <IconX size={14} />
                    </ActionIcon>
                  )}
                </Group>
                <Text size="sm" fw={500} aria-hidden>
                  {t('style:preview.position')}
                </Text>
                <Group gap="sm" wrap="nowrap">
                  <Slider
                    flex={1}
                    min={0}
                    max={maxS}
                    step={1}
                    value={Math.min(positionS, maxS)}
                    onChange={setPositionS}
                    label={clock}
                    disabled={!videoPath}
                    thumbLabel={t('style:preview.positionName')}
                  />
                  <Text size="xs" ff="monospace" w={56} ta="right" data-testid="preview-position">
                    {clock(Math.min(positionS, maxS))}
                  </Text>
                </Group>
              </>
            )}
          </div>
          <Group gap={6} wrap="nowrap" align="flex-start">
            <IconInfoCircle size={14} color="var(--parlarr-text-dimmed)" aria-hidden style={{ flex: 'none', marginTop: 2 }} />
            <Text size="xs" c="var(--parlarr-text-secondary)">
              {t('style:preview.note')}
            </Text>
          </Group>
          <Group gap={6} wrap="nowrap" align="flex-start">
            <IconInfoCircle size={14} color="var(--parlarr-text-dimmed)" aria-hidden style={{ flex: 'none', marginTop: 2 }} />
            <Text size="xs" c="var(--parlarr-text-secondary)" data-testid="style-out-of-date-note">
              {t('style:preview.outOfDateNote')}
            </Text>
          </Group>
        </Stack>
      </Collapse>
      <FileBrowser
        opened={browsing}
        videos
        initialPath={videoPath ? videoPath.slice(0, videoPath.lastIndexOf('/')) : undefined}
        onClose={() => setBrowsing(false)}
        onSelect={(path) => {
          setVideoPath(path);
          setSource('video');
        }}
      />
    </section>
  );
}
