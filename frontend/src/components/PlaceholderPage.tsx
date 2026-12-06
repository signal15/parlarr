import { IconHammer } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';
import { EmptyState } from './EmptyState';
import { Page } from './Page';

interface PlaceholderPageProps {
  pageId: string;
  /** i18n key of the page title (`nav:items.movies`). */
  titleKey: string;
  /** PR that builds the real page (03-ui.md §2); kept for reviewers, not shown. */
  owner: string;
}

/** Stand-in for a page a later PR builds; its owner replaces the route's element. */
export function PlaceholderPage({ pageId, titleKey, owner }: PlaceholderPageProps) {
  const { t } = useTranslation();
  return (
    <Page pageId={pageId} title={t(titleKey)}>
      <div data-owner={owner}>
        <EmptyState icon={IconHammer} title={t('common:placeholder.title')} description={t('common:placeholder.body')} />
      </div>
    </Page>
  );
}
