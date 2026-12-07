import { Center, Image, Loader, Stack } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';
import { createContext, useContext } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate } from 'react-router';
import mark from '../../../assets/brand/parlarr-mark.svg';
import { api, ApiError, loadSession, setAuthMethod } from '../api/client';
import { keys } from '../api/keys';
import { toAuthMethod, toTheme, type InitializeResponse, type SetupStatus } from '../api/shell-types';
import { ErrorState } from '../components/ErrorState';
import { useApplyTheme } from '../lib/uiSettings';
import { Shell } from './Shell';

const SessionContext = createContext<InitializeResponse | null>(null);

/** initialize.json of the signed-in session (null outside the shell: login, setup). */
export function useSession(): InitializeResponse | null {
  return useContext(SessionContext);
}

export function useInstanceName(): string {
  const { t } = useTranslation();
  return useContext(SessionContext)?.instanceName ?? t('shell:appName');
}

/** Public setup status (`GET /api/v1/setup/status`), shared by the guard, login and setup. */
export function useSetupStatus() {
  return useQuery({
    queryKey: keys.setupStatus(),
    queryFn: async ({ signal }) => {
      const status = await api.get<SetupStatus>('/setup/status', undefined, signal);
      setAuthMethod(toAuthMethod(status.authMethod));
      return status;
    },
  });
}

/** Centred brand mark with a loader while the app boots (no layout flash). */
export function Splash() {
  const { t } = useTranslation();
  return (
    <Center h="100dvh" data-loading>
      <Stack align="center" gap="lg">
        <Image src={mark} w={72} h={72} alt="" />
        <Loader size="sm" role="status" aria-label={t('common:states.loading')} />
      </Stack>
    </Center>
  );
}

/**
 * Boot sequence of 03-ui.md §3.5 for every page inside the shell: setup status (setup first), then
 * initialize.json (401 → login, done by the client), then the shell with the session in context.
 * The server's theme wins over the one remembered in localStorage.
 */
export function Boot() {
  const setup = useSetupStatus();
  const ready = setup.data !== undefined && !setup.data.setupRequired && setup.data.wizardCompleted;
  const session = useQuery({ queryKey: keys.initialize(), queryFn: loadSession, enabled: ready, staleTime: Infinity, retry: false });
  useApplyTheme(toTheme(session.data?.theme));

  if (setup.isError) return <BootError error={setup.error} onRetry={() => void setup.refetch()} />;
  if (setup.data?.setupRequired) return <Navigate to="/setup/account" replace />;
  if (setup.data && !setup.data.wizardCompleted) return <Navigate to="/setup" replace />;
  // A 401 has already sent the browser to the login page: keep the splash until it leaves.
  if (session.isError && !(session.error instanceof ApiError && session.error.status === 401)) {
    return <BootError error={session.error} onRetry={() => void session.refetch()} />;
  }
  if (!session.data) return <Splash />;
  return (
    <SessionContext.Provider value={session.data}>
      <Shell />
    </SessionContext.Provider>
  );
}

function BootError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <Center h="100dvh" p="md">
      <Stack maw={480} w="100%" align="center" gap="lg">
        <Image src={mark} w={56} h={56} alt="" />
        <ErrorState error={error} onRetry={onRetry} />
      </Stack>
    </Center>
  );
}
