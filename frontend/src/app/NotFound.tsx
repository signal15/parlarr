import { Code, Text } from '@mantine/core';
import { IconMapOff } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { useLocation } from 'react-router';
import { EmptyState } from '../components/EmptyState';
import { Page } from '../components/Page';

/** 404 inside the shell with the requested path and a way back (03-ui.md §5.13). */
export function NotFound() {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  return (
    <Page pageId="not-found" title={t('shell:notFound.title')}>
      <EmptyState
        icon={IconMapOff}
        title={t('shell:notFound.heading')}
        description={t('shell:notFound.body')}
        action={{ label: t('shell:notFound.toMovies'), to: '/movies' }}
      >
        <Text size="sm" c="var(--parlarr-text-dimmed)">
          <Code>{pathname}</Code>
        </Text>
      </EmptyState>
    </Page>
  );
}
