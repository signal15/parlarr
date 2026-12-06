import { ActionIcon, Badge, Box, Group, Stack, Text, Tooltip } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconBookmark, IconBookmarkOff, IconPencil, IconStarFilled } from '@tabler/icons-react';
import { Fragment, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { CopyButtonIcon } from '../../components/CopyField';
import { LanguageBadge } from '../../components/LanguageBadge';
import { PosterImage } from '../../components/PosterImage';
import { formatDuration } from '../../lib/format';
import { TitleBadges } from '../library/Badges';
import { coverSrc, flagsOf, generatedCount, isMovie, type TitleResource } from '../library/data';
import classes from './title.module.css';

interface TitleHeaderProps {
  title: TitleResource;
  names: Map<string, string>;
  runtimeMs?: number | null;
  onEditLanguage: () => void;
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/**
 * Header band of title detail (03-ui.md §5.4, §5.5): fanart under a 70 % surface overlay, poster,
 * facts, the language row with the override editor, and the flag badges.
 */
export function TitleHeader({ title, names, runtimeMs, onEditLanguage }: TitleHeaderProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const fanart = coverSrc(title.fanartUrl);
  const movie = isMovie(title) ? title : null;
  const series = isMovie(title) ? null : title;
  const generated = generatedCount(title);
  const languageName = (code: string | null) => (code ? (names.get(code) ?? code) : t('title:header.unknownLanguage'));
  return (
    <Box className={classes.band} style={fanart ? { backgroundImage: `url("${fanart}")` } : undefined} data-fanart={fanart ? true : undefined}>
      <div className={classes.bandInner}>
        <PosterImage title={title.title} src={coverSrc(title.posterUrl)} width={mobile ? 100 : 150} />
        <Stack gap={8} className={classes.bandText}>
          <Group gap="xs" wrap="wrap" align="center" data-testid="title-meta">
            {/* Meta items joined with " · ", like the genres line below. */}
            {[
              title.year != null && (
                <Text size="lg" c="var(--parlarr-text-secondary)">
                  {title.year}
                </Text>
              ),
              <Tooltip label={t(title.monitored ? 'title:header.monitored' : 'title:header.unmonitored')}>
                <span role="img" aria-label={t(title.monitored ? 'title:header.monitored' : 'title:header.unmonitored')} className={classes.inlineIcon}>
                  {title.monitored ? <IconBookmark size={18} /> : <IconBookmarkOff size={18} />}
                </span>
              </Tooltip>,
              title.rating != null && (
                <Group gap={4} wrap="nowrap" component="span">
                  <IconStarFilled size={14} aria-hidden style={{ color: 'var(--parlarr-warning)' }} />
                  <Text size="sm">{t('title:header.rating', { rating: title.rating.toFixed(1) })}</Text>
                </Group>
              ),
              !!runtimeMs && <Text size="sm">{formatDuration(runtimeMs)}</Text>,
              movie?.studio && <Text size="sm">{movie.studio}</Text>,
              series?.network && <Text size="sm">{series.network}</Text>,
            ]
              .filter(Boolean)
              .map((node, i) => (
                <Fragment key={i}>
                  {i > 0 && (
                    <Text span size="sm" c="var(--parlarr-text-secondary)" aria-hidden>
                      ·
                    </Text>
                  )}
                  {node}
                </Fragment>
              ))}
          </Group>
          {title.genres.length > 0 && (
            <Text size="sm" c="var(--parlarr-text-secondary)">
              {title.genres.join(' · ')}
            </Text>
          )}
          <dl className={classes.facts}>
            <Fact label={t('title:header.language')}>
              <Group gap="xs" wrap="wrap">
                <span>{t('title:header.original', { language: languageName(title.originalLanguage) })}</span>
                {title.effectiveLanguage && (
                  <Group gap={4} wrap="nowrap">
                    <LanguageBadge code={title.effectiveLanguage} name={t('title:header.learning', { language: languageName(title.effectiveLanguage) })} />
                    {title.languageOverride && (
                      <Badge size="xs" variant="outline" tt="none" style={{ color: 'var(--parlarr-accent)', borderColor: 'var(--parlarr-accent)' }}>
                        {t('title:header.override')}
                      </Badge>
                    )}
                  </Group>
                )}
                <Tooltip label={t('title:actions.editLanguage')}>
                  <ActionIcon variant="subtle" color="gray" size={28} onClick={onEditLanguage} aria-label={t('title:actions.editLanguage')}>
                    <IconPencil size={16} />
                  </ActionIcon>
                </Tooltip>
              </Group>
            </Fact>
            {series && (
              <Fact label={t('title:header.episodes')}>
                {t('library:seasons', { count: series.seasonCount })} ·{' '}
                {generated === null
                  ? t('library:episodes', { count: series.episodeFileCount })
                  : t('library:episodesGenerated', { generated, count: series.episodeFileCount })}
              </Fact>
            )}
            {title.qualityProfile && <Fact label={t('title:header.qualityProfile')}>{title.qualityProfile}</Fact>}
            {title.tags.length > 0 && (
              <Fact label={t('title:header.tags')}>
                <Group gap={4}>
                  {title.tags.map((tag) => (
                    <Badge key={tag} size="sm" variant="default" tt="none">
                      {tag}
                    </Badge>
                  ))}
                </Group>
              </Fact>
            )}
            <Fact label={t('title:header.path')}>
              <Group gap={4} wrap="nowrap" align="flex-start">
                <Text span className={classes.mono}>
                  {title.path}
                </Text>
                <CopyButtonIcon value={title.path} />
              </Group>
            </Fact>
          </dl>
          <TitleBadges flags={flagsOf(title)} />
        </Stack>
      </div>
    </Box>
  );
}
