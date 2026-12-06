import { Alert, Anchor, Code, Group, SimpleGrid, Stack, Text } from '@mantine/core';
import { IconAlertTriangle, IconArrowUpCircle, IconCircleCheck, IconExternalLink, IconInfoCircle, IconPackage, IconPackageOff, IconRefresh, IconTag } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Trans, useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { api } from '../../api/client';
import { keys } from '../../api/keys';
import { ErrorState } from '../../components/ErrorState';
import { LoadingState } from '../../components/LoadingState';
import { Page } from '../../components/Page';
import { PageToolbar } from '../../components/PageToolbar';
import { RelativeTime } from '../../components/RelativeTime';
import { alertStyles } from '../../theme/tone';
import { useRunTask, type UpdateInfo } from './api';
import { Facts, SectionCard, ToneBadge } from './parts';
import classes from './system.module.css';

/** The general section is untyped in the API (`dict`); this page reads one field of it. */
interface GeneralSettings {
  updateCheck?: boolean;
}

function External({ href, children }: { href: string; children: string }) {
  return (
    <Anchor href={href} target="_blank" rel="noreferrer noopener" size="sm">
      <Group gap={4} wrap="nowrap" component="span">
        {children}
        <IconExternalLink size={14} aria-hidden />
      </Group>
    </Anchor>
  );
}

function UpdateCards({ info }: { info: UpdateInfo }) {
  const { t } = useTranslation();
  // A successful check without a latest version found no published release.
  const status = !info.checkedAt ? (
    <ToneBadge tone="neutral" icon={IconInfoCircle}>
      {t('system:updates.notChecked')}
    </ToneBadge>
  ) : !info.latestVersion ? (
    <ToneBadge tone="neutral" icon={IconPackageOff}>
      {t('system:updates.noReleases')}
    </ToneBadge>
  ) : info.updateAvailable ? (
    <ToneBadge tone="accent" icon={IconArrowUpCircle}>
      {t('system:updates.available')}
    </ToneBadge>
  ) : (
    <ToneBadge tone="success" icon={IconCircleCheck}>
      {t('system:updates.upToDate')}
    </ToneBadge>
  );
  return (
    <SimpleGrid cols={{ base: 1, md: 2 }} spacing="lg">
      <SectionCard title={t('system:updates.versions')} icon={IconTag} aside={status}>
        <Group gap="xl" mb="md" wrap="wrap">
          <div>
            <Text size="xs" c="var(--parlarr-text-secondary)">
              {t('system:updates.current')}
            </Text>
            <div className={classes.version}>{info.currentVersion}</div>
          </div>
          <div>
            <Text size="xs" c="var(--parlarr-text-secondary)">
              {t('system:updates.latest')}
            </Text>
            <div className={classes.version}>{info.latestVersion ?? '—'}</div>
          </div>
        </Group>
        <Facts
          items={[
            [t('system:updates.published'), info.publishedAt ? <RelativeTime key="p" value={info.publishedAt} /> : '—'],
            [t('system:updates.lastChecked'), info.checkedAt ? <RelativeTime key="c" value={info.checkedAt} /> : t('system:updates.never')],
            [
              t('system:updates.links'),
              info.releaseUrl || info.changelogUrl ? (
                <Group key="l" gap="md" wrap="wrap">
                  {/* Without a known release the link is the releases page, every changelog. */}
                  {info.releaseUrl && <External href={info.releaseUrl}>{info.latestVersion ? t('system:updates.releaseNotes') : t('system:updates.allReleases')}</External>}
                  {info.changelogUrl && <External href={info.changelogUrl}>{t('system:updates.changelog')}</External>}
                </Group>
              ) : (
                '—'
              ),
            ],
          ]}
        />
      </SectionCard>
      <SectionCard title={t('system:updates.howTitle')} icon={IconPackage}>
        <Text size="sm">
          <Trans i18nKey="system:updates.howBody" components={{ cmd: <Code /> }} />
        </Text>
      </SectionCard>
    </SimpleGrid>
  );
}

/** System → Updates (03-ui.md §5.12): versions, release links and "Check now". */
export function UpdatesPage() {
  const { t } = useTranslation();
  const updates = useQuery({
    queryKey: keys.systemUpdates(),
    queryFn: ({ signal }) => api.get<UpdateInfo>('/system/updates', undefined, signal),
  });
  const general = useQuery({
    queryKey: keys.settings('general'),
    queryFn: ({ signal }) => api.get<GeneralSettings>('/settings/general', undefined, signal),
  });
  const run = useRunTask();
  const disabled = general.data?.updateCheck === false;
  const toolbar = (
    <PageToolbar
      actions={[
        {
          key: 'check',
          label: t('system:updates.checkNow'),
          icon: IconRefresh,
          onClick: () => run.mutate('update_check'),
          loading: run.isPending,
          disabled,
        },
      ]}
      refreshing={updates.isFetching && !updates.isPending}
    />
  );
  return (
    <Page pageId="system-updates" title={t('nav:items.updates')} toolbar={toolbar}>
      <Stack gap="md">
        {disabled && (
          <Alert variant="light" icon={<IconInfoCircle size={18} />} title={t('system:updates.disabledTitle')} styles={alertStyles('info')}>
            <Text size="sm">
              <Trans i18nKey="system:updates.disabledBody" components={{ settings: <Anchor component={Link} to="/settings/general" size="sm" c="inherit" underline="always" fw={600} /> }} />
            </Text>
          </Alert>
        )}
        {updates.data?.lastError && (
          <Alert variant="light" icon={<IconAlertTriangle size={18} />} title={t('system:updates.failedTitle')} styles={alertStyles('danger')} data-testid="update-check-failed">
            <Text size="sm">
              {updates.data.lastAttemptAt ? (
                <Trans i18nKey="system:updates.failedBody" values={{ message: updates.data.lastError }} components={{ time: <RelativeTime value={updates.data.lastAttemptAt} /> }} />
              ) : (
                updates.data.lastError
              )}
            </Text>
          </Alert>
        )}
        {updates.error ? (
          <ErrorState error={updates.error} onRetry={() => void updates.refetch()} />
        ) : updates.data ? (
          <UpdateCards info={updates.data} />
        ) : (
          <LoadingState variant="detail" />
        )}
      </Stack>
    </Page>
  );
}
