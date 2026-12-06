import {
  ActionIcon,
  Box,
  Burger,
  Group,
  Image,
  Menu,
  Text,
  Tooltip,
  useComputedColorScheme,
  useMantineColorScheme,
} from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconLogout, IconMoon, IconRefresh, IconSearch, IconSun, IconUserCircle } from '@tabler/icons-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import logoDark from '../../../assets/brand/parlarr-logo.svg';
import logoLight from '../../../assets/brand/parlarr-logo-light.svg';
import markSmall from '../../../assets/brand/parlarr-mark-small.svg';
import { api, getUrlBase } from '../api/client';
import { keys } from '../api/keys';
import type { UiSettings } from '../api/shell-types';
import type { LiveState } from '../api/ws';
import { searchLibrary } from '../features/library/data';
import { errorMessage } from '../lib/errors';
import { useUiSettingsLoaded } from '../lib/uiSettings';
import { useNow } from './banners';
import { useSession } from './guards';
import { TopSearch } from './Search';
import classes from './shell.module.css';

const RED_AFTER_MS = 30_000;

/** Dark ↔ light: applies at once, remembered in localStorage and saved as `ui.theme` (03-ui.md §3.3). */
export function ThemeToggle() {
  const { t } = useTranslation();
  const { setColorScheme } = useMantineColorScheme();
  const scheme = useComputedColorScheme('dark');
  const ui = useUiSettingsLoaded();
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: (next: UiSettings) => api.put<UiSettings>('/settings/ui', next),
    onSuccess: (saved) => queryClient.setQueryData(keys.settings('ui'), saved),
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error, t) }),
  });
  const next = scheme === 'dark' ? 'light' : 'dark';
  const label = t(next === 'light' ? 'shell:theme.toLight' : 'shell:theme.toDark');
  return (
    <Tooltip label={label}>
      <ActionIcon
        variant="subtle"
        color="gray"
        size={40}
        aria-label={label}
        onClick={() => {
          setColorScheme(next);
          // The section is saved whole (03-ui.md §7.5), so only once the server copy is known.
          if (ui) save.mutate({ ...ui, theme: next });
        }}
      >
        {next === 'light' ? <IconSun size={20} stroke={1.6} /> : <IconMoon size={20} stroke={1.6} />}
      </ActionIcon>
    </Tooltip>
  );
}

/** Shown only while disconnected: amber "Reconnecting…", red after 30 s. */
function SocketDot({ live }: { live: LiveState }) {
  const { t } = useTranslation();
  const closedAt = live.status.closedAt;
  const now = useNow(closedAt !== null);
  if (closedAt === null) return null;
  const long = now - closedAt > RED_AFTER_MS;
  const label = t(long ? 'shell:socket.lost' : 'shell:socket.reconnecting');
  return (
    <Tooltip label={label}>
      <Box className={classes.socketDot} role="status" aria-label={label} data-tone={long ? 'danger' : 'warning'} tabIndex={0} />
    </Tooltip>
  );
}

function SyncIndicator({ syncing }: { syncing: boolean }) {
  const { t } = useTranslation();
  if (!syncing) return null;
  return (
    <Tooltip label={t('shell:sync.running')}>
      <Box role="status" aria-label={t('shell:sync.running')} tabIndex={0} className={classes.syncIcon}>
        <IconRefresh size={18} />
      </Box>
    </Tooltip>
  );
}

function UserMenu() {
  const { t } = useTranslation();
  return (
    <Menu position="bottom-end">
      <Menu.Target>
        <ActionIcon variant="subtle" color="gray" size={40} aria-label={t('shell:user.menu')}>
          <IconUserCircle size={22} stroke={1.6} />
        </ActionIcon>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Item component="a" href={`${getUrlBase()}/logout`} leftSection={<IconLogout size={16} />}>
          {t('shell:user.logout')}
        </Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}

interface HeaderProps {
  navOpened: boolean;
  onToggleNav: () => void;
  live: LiveState;
  /** Whether a forms session exists (Logout is pointless with Basic auth). */
  showUserMenu: boolean;
}

export function Header({ navOpened, onToggleNav, live, showUserMenu }: HeaderProps) {
  const { t } = useTranslation();
  const session = useSession();
  const scheme = useComputedColorScheme('dark');
  const [searchOpen, setSearchOpen] = useState(false);
  const instanceName = session?.instanceName ?? t('shell:appName');
  const defaultName = instanceName === t('shell:appName');

  return (
    <Group h="100%" px="md" gap="md" wrap="nowrap" className={classes.header}>
      <Group gap="sm" wrap="nowrap" className={classes.brandArea}>
        <Burger
          opened={navOpened}
          onClick={onToggleNav}
          hiddenFrom="sm"
          size="sm"
          aria-label={t(navOpened ? 'shell:nav.close' : 'shell:nav.open')}
        />
        <Link to="/" className={classes.brand} aria-label={t('shell:home', { name: instanceName })}>
          {defaultName ? (
            <>
              <Image src={markSmall} w={32} h={32} alt="" hiddenFrom="sm" />
              <Image src={scheme === 'dark' ? logoDark : logoLight} h={32} w="auto" alt="" visibleFrom="sm" />
            </>
          ) : (
            <>
              <Image src={markSmall} w={32} h={32} alt="" />
              <Text fw={600} size="lg" visibleFrom="sm" truncate>
                {instanceName}
              </Text>
            </>
          )}
        </Link>
      </Group>

      <Box className={classes.searchArea} visibleFrom="sm">
        <TopSearch search={searchLibrary} />
      </Box>
      {searchOpen && (
        <Box className={classes.searchOverlay} hiddenFrom="sm">
          <TopSearch search={searchLibrary} autoFocus onDone={() => setSearchOpen(false)} />
        </Box>
      )}

      <Group gap={4} wrap="nowrap" ml="auto">
        <SyncIndicator syncing={live.syncing} />
        <SocketDot live={live} />
        <ActionIcon
          variant="subtle"
          color="gray"
          size={40}
          hiddenFrom="sm"
          aria-label={t('shell:search.open')}
          onClick={() => setSearchOpen(true)}
        >
          <IconSearch size={20} stroke={1.6} />
        </ActionIcon>
        <ThemeToggle />
        {showUserMenu && (
          <Box visibleFrom="sm">
            <UserMenu />
          </Box>
        )}
      </Group>
    </Group>
  );
}
