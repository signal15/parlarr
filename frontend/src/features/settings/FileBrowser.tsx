import { Alert, Button, Group, Modal, ScrollArea, Skeleton, Stack, Text, TextInput, UnstyledButton } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconArrowUp, IconFolder, IconInfoCircle, IconMovie } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import { ErrorState } from '../../components/ErrorState';
import { alertStyles } from '../../theme/tone';
import classes from './settings.module.css';
import type { FilesystemListing } from './types';

interface FileBrowserProps {
  opened: boolean;
  onClose: () => void;
  onSelect: (path: string) => void;
  /** Folder to open first; empty = the filesystem and library roots. */
  initialPath?: string;
  /** Pick a video file inside the library roots (browsing starts there) instead of a folder. */
  videos?: boolean;
}

/**
 * Folder picker over `GET /filesystem` (directories only). The route arrives with PR-10; until
 * then it answers 404 and the picker says so, while the path field next to Browse stays usable.
 */
export function FileBrowser({ opened, onClose, onSelect, initialPath, videos = false }: FileBrowserProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  return (
    <Modal opened={opened} onClose={onClose} title={t(videos ? 'settings:fileBrowser.videoTitle' : 'settings:fileBrowser.title')} size="lg" fullScreen={mobile} radius="lg" closeButtonProps={{ 'aria-label': t('common:actions.close') }}>
      <Browser
        initialPath={initialPath}
        videos={videos}
        onCancel={onClose}
        onSelect={(path) => {
          onSelect(path);
          onClose();
        }}
      />
    </Modal>
  );
}

function Browser({ initialPath, videos, onCancel, onSelect }: { initialPath?: string; videos: boolean; onCancel: () => void; onSelect: (path: string) => void }) {
  const { t } = useTranslation();
  const [path, setPath] = useState(initialPath ?? '');
  const [typed, setTyped] = useState(initialPath ?? '');
  // The video picker never leaves the library roots (`libraryOnly`, issue #133); the folder picker
  // starts at `/` so library roots can be chosen anywhere.
  const listing = useQuery({
    queryKey: videos ? [...keys.filesystem(path), 'library'] : keys.filesystem(path),
    queryFn: ({ signal }) => api.get<FilesystemListing>('/filesystem', { path: path || undefined, libraryOnly: videos || undefined }, signal),
  });
  const go = (next: string) => {
    setPath(next);
    setTyped(next);
  };
  const unavailable = listing.error instanceof ApiError && listing.error.status === 404 && !path;
  // A path outside the library roots is a limit, not a fault: retrying it can never succeed.
  const refused = videos && listing.error instanceof ApiError && listing.error.code === 'path_not_allowed';
  const directories = (listing.data?.entries ?? []).filter((entry) => entry.type === 'directory');
  const files = videos ? (listing.data?.entries ?? []).filter((entry) => entry.type === 'video') : [];
  // A video is picked from the list or typed in full; the open folder itself is never a video.
  const choice = videos ? (typed.trim() !== path ? typed.trim() : '') : typed.trim() || path;

  return (
    <Stack gap="sm">
      <Group gap="xs" wrap="nowrap">
        <TextInput
          flex={1}
          miw={0}
          ff="monospace"
          aria-label={t(videos ? 'settings:fileBrowser.videoPath' : 'settings:fileBrowser.path')}
          placeholder={t(videos ? 'settings:fileBrowser.libraryRoots' : 'settings:fileBrowser.roots')}
          value={typed}
          onChange={(event) => setTyped(event.currentTarget.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault();
              go(typed.trim());
            }
          }}
        />
        <Button
          variant="default"
          leftSection={<IconArrowUp size={16} />}
          disabled={!path}
          onClick={() => go(listing.data?.parent ?? '')}
        >
          {t('settings:fileBrowser.up')}
        </Button>
      </Group>
      <ScrollArea.Autosize mah={360} type="auto">
        {listing.isPending && (
          <Stack gap={4} data-loading>
            {Array.from({ length: 6 }, (_, i) => (
              <Skeleton key={i} h={32} />
            ))}
          </Stack>
        )}
        {unavailable && (
          <Alert variant="light" icon={<IconInfoCircle size={18} />} styles={alertStyles('info')}>
            {t('settings:fileBrowser.unavailable')}
          </Alert>
        )}
        {refused && (
          <Alert variant="light" icon={<IconInfoCircle size={18} />} styles={alertStyles('info')}>
            <Stack gap="xs" align="flex-start">
              <Text size="sm">{t('errors:path_not_allowed')}</Text>
              <Button variant="default" size="xs" onClick={() => go('')}>
                {t('settings:fileBrowser.showRoots')}
              </Button>
            </Stack>
          </Alert>
        )}
        {listing.isError && !unavailable && !refused && <ErrorState error={listing.error} onRetry={() => void listing.refetch()} section />}
        {listing.data && directories.length + files.length === 0 && (
          <Text size="sm" c="var(--parlarr-text-secondary)" py="sm">
            {t(!videos ? 'settings:fileBrowser.empty' : path ? 'settings:fileBrowser.videoEmpty' : 'settings:fileBrowser.noRoots')}
          </Text>
        )}
        {directories.map((entry) => (
          <UnstyledButton
            key={entry.path}
            onClick={() => go(entry.path)}
            className={classes.entry}
          >
            <IconFolder size={18} color="var(--parlarr-accent)" aria-hidden />
            <Text size="sm" truncate>
              {entry.name}
            </Text>
          </UnstyledButton>
        ))}
        {files.map((entry) => (
          <UnstyledButton key={entry.path} onClick={() => onSelect(entry.path)} className={classes.entry}>
            <IconMovie size={18} color="var(--parlarr-text-secondary)" aria-hidden />
            <Text size="sm" truncate>
              {entry.name}
            </Text>
          </UnstyledButton>
        ))}
      </ScrollArea.Autosize>
      <Group justify="flex-end" gap="sm">
        <Button variant="default" onClick={onCancel}>
          {t('common:actions.cancel')}
        </Button>
        <Button onClick={() => onSelect(choice)} disabled={!choice}>
          {t(videos ? 'settings:fileBrowser.videoSelect' : 'settings:fileBrowser.select')}
        </Button>
      </Group>
    </Stack>
  );
}
