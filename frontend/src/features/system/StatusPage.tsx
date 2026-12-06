import { Anchor, Collapse, Group, SimpleGrid, Stack, Text } from '@mantine/core';
import {
  IconAlertTriangle,
  IconCheck,
  IconHeartbeat,
  IconInfoCircle,
  IconLanguage,
  IconMicrophone,
  IconMovie,
  IconPower,
  IconScan,
} from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import { keys } from '../../api/keys';
import { ErrorState } from '../../components/ErrorState';
import { LoadingState } from '../../components/LoadingState';
import { Page } from '../../components/Page';
import { PageToolbar } from '../../components/PageToolbar';
import { StatusBadge } from '../../components/StatusBadge';
import { formatDateTime } from '../../lib/dates';
import { formatDuration } from '../../lib/format';
import { useUiSettings } from '../../lib/uiSettings';
import { useSystemStatus, type FfmpegInfo, type HealthCheck, type SystemStatus, type TesseractInfo } from './api';
import { Facts, SectionCard, ToneBadge, YesNo } from './parts';
import classes from './system.module.css';
import { useRestart } from './useRestart';

const SEVERITY: Record<HealthCheck['type'], number> = { error: 0, warning: 1, ok: 2 };

function HealthCard() {
  const { t } = useTranslation();
  const health = useQuery({
    queryKey: keys.systemHealth(),
    queryFn: ({ signal }) => api.get<HealthCheck[]>('/system/health', undefined, signal),
  });
  const entries = [...(health.data ?? [])].sort((a, b) => SEVERITY[a.type] - SEVERITY[b.type]);
  const issues = entries.filter((e) => e.type !== 'ok').length;
  const summary = issues ? (
    <ToneBadge tone={entries[0].type === 'error' ? 'danger' : 'warning'} icon={IconAlertTriangle}>
      {t('system:health.issues', { count: issues })}
    </ToneBadge>
  ) : (
    <ToneBadge tone="success" icon={IconCheck}>
      {t('system:health.allGood')}
    </ToneBadge>
  );
  return (
    <SectionCard title={t('system:health.title')} icon={IconHeartbeat} aside={health.data && summary} flush>
      {health.error ? (
        <div className={classes.cardBody}>
          <ErrorState error={health.error} onRetry={() => void health.refetch()} section />
        </div>
      ) : !health.data ? (
        <div className={classes.cardBody}>
          <LoadingState variant="table" />
        </div>
      ) : entries.length === 0 ? (
        <Text size="sm" className={classes.cardBody} c="var(--parlarr-text-secondary)">
          {t('system:health.empty')}
        </Text>
      ) : (
        <ul className={classes.healthList}>
          {entries.map((entry, index) => (
            <li key={`${entry.source}-${index}`} className={classes.healthItem}>
              <span>
                <StatusBadge domain="healthCheck" value={entry.type} />
              </span>
              <span className={classes.source}>{entry.source}</span>
              <span>{entry.message}</span>
            </li>
          ))}
        </ul>
      )}
    </SectionCard>
  );
}

function NameList({ names }: { names: string[] }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  if (names.length === 0) return <>{t('system:ffmpeg.none')}</>;
  return (
    <>
      <Anchor component="button" type="button" size="sm" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {open ? t('system:ffmpeg.hide') : t('system:ffmpeg.show', { count: names.length })}
      </Anchor>
      <Collapse expanded={open}>
        <Text className={classes.mono} mt={4}>
          {names.join(', ')}
        </Text>
      </Collapse>
    </>
  );
}

function FfmpegCard({ ffmpeg }: { ffmpeg: FfmpegInfo }) {
  const { t } = useTranslation();
  const available = ffmpeg.available ?? ffmpeg.version != null;
  const libass = ffmpeg.hasLibass ? (
    <ToneBadge tone="success" icon={IconCheck}>
      {t('system:ffmpeg.libassAvailable')}
    </ToneBadge>
  ) : (
    <ToneBadge tone="danger" icon={IconAlertTriangle}>
      {t('system:ffmpeg.libassMissing')}
    </ToneBadge>
  );
  return (
    <SectionCard title={t('system:ffmpeg.title')} icon={IconMovie} aside={libass}>
      {available ? (
        <Facts
          items={[
            [t('system:ffmpeg.version'), ffmpeg.version ?? t('system:unknown')],
            [t('system:ffmpeg.encoders'), <NameList key="e" names={ffmpeg.encoders} />],
            [t('system:ffmpeg.decoders'), <NameList key="d" names={ffmpeg.decoders} />],
            [t('system:ffmpeg.filters'), <NameList key="f" names={ffmpeg.filters} />],
          ]}
        />
      ) : (
        <Text size="sm">{t('system:ffmpeg.missing')}</Text>
      )}
    </SectionCard>
  );
}

function StatusCards({ status }: { status: SystemStatus }) {
  const { t } = useTranslation();
  const ui = useUiSettings();
  const tesseract = status.tesseract as unknown as TesseractInfo;
  const leaves = status.transcriptionLeavesLocalNetwork;
  return (
    <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="lg">
      <SectionCard title={t('system:about.title')} icon={IconInfoCircle}>
        <Facts
          items={[
            [t('system:about.version'), `${status.appName} ${status.version}`],
            [t('system:about.python'), status.pythonVersion],
            [t('system:about.platform'), status.platform],
            [t('system:about.docker'), t(status.isDocker ? 'system:yes' : 'system:no')],
            [
              t('system:about.started'),
              t('system:about.startedValue', {
                time: formatDateTime(status.startTime, ui),
                uptime: formatDuration(status.uptimeSeconds * 1000),
              }),
            ],
            [t('system:about.urlBase'), status.urlBase || t('system:about.noUrlBase')],
            [t('system:about.port'), String(status.port)],
            [t('system:about.configDir'), <span key="c" className={classes.mono}>{status.configDir}</span>],
            [
              t('system:about.database'),
              t('system:about.databaseValue', { type: t(`system:about.databaseType.${status.databaseType}`), version: status.databaseVersion }),
            ],
            [t('system:about.migration'), <span key="m" className={classes.mono}>{status.migrationRevision}</span>],
          ]}
        />
        <Text size="xs" mt="sm" c="var(--parlarr-text-secondary)">
          {t('system:about.copyright')}
        </Text>
      </SectionCard>
      <FfmpegCard ffmpeg={status.ffmpeg as unknown as FfmpegInfo} />
      <SectionCard
        title={t('system:tesseract.title')}
        icon={IconScan}
        aside={<YesNo value={tesseract.available} yes={t('system:tesseract.available')} no={t('system:tesseract.missing')} />}
      >
        <Facts
          items={[
            [t('system:tesseract.version'), tesseract.version ?? t('system:unknown')],
            [
              t('system:tesseract.languages'),
              tesseract.languages.length ? (
                <Group key="l" gap={4}>
                  <IconLanguage size={14} aria-hidden />
                  <span className={classes.mono}>{tesseract.languages.join(', ')}</span>
                </Group>
              ) : (
                t('system:tesseract.noLanguages')
              ),
            ],
          ]}
        />
      </SectionCard>
      <SectionCard title={t('system:transcription.title')} icon={IconMicrophone}>
        <Facts
          items={[
            [
              t('system:transcription.localWhisper'),
              <YesNo
                key="w"
                value={status.localWhisperAvailable}
                yes={t('system:transcription.installed')}
                no={t('system:transcription.notInstalled')}
              />,
            ],
            [
              t('system:transcription.leavesNetwork'),
              leaves == null ? t('system:unknown') : t(leaves ? 'system:transcription.leavesYes' : 'system:transcription.leavesNo'),
            ],
          ]}
        />
      </SectionCard>
    </SimpleGrid>
  );
}

/** System → Status (03-ui.md §5.12): health, versions, ffmpeg/libass, tesseract, transcription. */
export function StatusPage() {
  const { t } = useTranslation();
  const status = useSystemStatus();
  const restart = useRestart();
  const toolbar = (
    <PageToolbar
      actions={[{ key: 'restart', label: t('system:restart.action'), icon: IconPower, onClick: restart.open, loading: restart.pending }]}
      refreshing={status.isFetching && !status.isPending}
    />
  );
  return (
    <Page pageId="system-status" title={t('nav:items.status')} toolbar={toolbar}>
      {restart.modal}
      <Stack gap="lg">
        <HealthCard />
        {status.error ? (
          <ErrorState error={status.error} onRetry={() => void status.refetch()} />
        ) : status.data ? (
          <StatusCards status={status.data} />
        ) : (
          <LoadingState variant="detail" />
        )}
      </Stack>
    </Page>
  );
}
