import { Badge } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import { toneStyle } from '../../theme/tone';
import type { Values } from './schema';
import type { CheckResult, ConnectionResource, RootFolderResource } from './types';

/**
 * Status badges of one Sonarr/Radarr root folder (issue #7). Parlarr's own check of the mapped
 * local path (`readable`, `writable`) decides; the app's own flag (`accessible`) is labelled as
 * that app's view.
 */
export function RootFolderBadges({ folder, connection }: { folder: RootFolderResource; connection: ConnectionResource }) {
  const { t } = useTranslation();
  const app = t(`connections:kinds.${connection.kind}.title`, { defaultValue: connection.kind });
  return (
    <>
      {!folder.readable ? (
        <Badge variant="light" radius="sm" style={toneStyle('danger')}>
          {t('connections:rootFolders.notAccessible')}
        </Badge>
      ) : (
        !folder.writable && (
          <Badge variant="light" radius="sm" style={toneStyle('warning')}>
            {t('connections:rootFolders.notWritable')}
          </Badge>
        )
      )}
      {!folder.accessible && (
        <Badge variant="light" radius="sm" style={toneStyle('warning')}>
          {t('connections:rootFolders.appNotAccessible', { app })}
        </Badge>
      )}
    </>
  );
}

/**
 * After the library roots were saved: `POST /settings/media_management/test` with the saved
 * section and a warning that stays until closed when Parlarr cannot find, read or write a root
 * inside its container. Saving has already succeeded; a failed check request shows nothing.
 */
export async function warnAboutRoots(saved: Values, t: TFunction): Promise<void> {
  const roots = Array.isArray(saved.libraryRoots) ? saved.libraryRoots : [];
  if (!roots.length) return;
  const result = await api.post<CheckResult>('/settings/media_management/test', saved).catch(() => null);
  if (result && !result.ok) {
    notifications.show({ color: 'yellow', title: t('connections:rootFolders.rootsWarning'), message: result.message, autoClose: false });
  }
}
