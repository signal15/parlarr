import { AppShell } from '@mantine/core';
import { useDisclosure, useMediaQuery } from '@mantine/hooks';
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Outlet, useLocation } from 'react-router';
import { useLiveUpdates } from '../api/ws';
import { JobDrawer } from '../components/JobDrawer';
import { useApplyTheme, useUiSettings, useUiSettingsLoaded } from '../lib/uiSettings';
import { Banners } from './banners';
import { useSession } from './guards';
import { Header } from './Header';
import { Sidebar } from './Sidebar';
import classes from './shell.module.css';

/** Keeps the colour scheme in step with `ui.theme` when the section changes (another tab, PR-14). */
function useServerTheme() {
  useUiSettings(true);
  useApplyTheme(useUiSettingsLoaded()?.theme);
}

/** *arr layout (03-ui.md §3.1): 56 px header, 216 px sidebar (a drawer below `sm`), banners, page. */
export function Shell() {
  const { t } = useTranslation();
  const [navOpened, nav] = useDisclosure(false);
  const { pathname } = useLocation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const session = useSession();
  const live = useLiveUpdates();
  const showUserMenu = session?.authMethod === 'forms';
  useServerTheme();

  const closeNav = nav.close;
  useEffect(() => closeNav(), [pathname, closeNav]);

  return (
    <>
      <a
        href="#main-content"
        className="parlarr-skip-link"
        onClick={(e) => {
          // <base href> would turn the fragment into a navigation to the URL base.
          e.preventDefault();
          document.getElementById('main-content')?.focus();
        }}
      >
        {t('shell:skipToContent')}
      </a>
      <AppShell
        header={{ height: 56 }}
        navbar={{ width: 216, breakpoint: 'sm', collapsed: { mobile: !navOpened } }}
        padding={0}
      >
        <AppShell.Header className={classes.appHeader}>
          <Header navOpened={navOpened} onToggleNav={nav.toggle} live={live} showUserMenu={showUserMenu} />
        </AppShell.Header>
        <AppShell.Navbar className={classes.appNavbar}>
          <Sidebar showLogout={showUserMenu && !!mobile} />
        </AppShell.Navbar>
        <AppShell.Main id="main-content" tabIndex={-1} style={{ outline: 'none' }}>
          <Banners live={live} />
          <Outlet />
        </AppShell.Main>
      </AppShell>
      <JobDrawer />
    </>
  );
}
