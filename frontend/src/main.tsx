import '@mantine/core/styles.css';
import '@mantine/notifications/styles.css';
import './theme/global.css';
import { MantineProvider } from '@mantine/core';
import { Notifications } from '@mantine/notifications';
import { QueryClientProvider } from '@tanstack/react-query';
import { StrictMode, useMemo } from 'react';
import { createRoot } from 'react-dom/client';
import { I18nextProvider } from 'react-i18next';
import { RouterProvider } from 'react-router';
import { createQueryClient } from './api/queryClient';
import { createRouter } from './app/router';
import i18n from './i18n';
import { useUiSettingsLoaded } from './lib/uiSettings';
import { colorSchemeManager, cssVariablesResolver, theme } from './theme/theme';

const queryClient = createQueryClient();
const router = createRouter();

function App() {
  const colorImpaired = useUiSettingsLoaded()?.colorImpairedMode ?? false;
  const resolver = useMemo(() => cssVariablesResolver(colorImpaired), [colorImpaired]);
  return (
    <MantineProvider
      theme={theme}
      colorSchemeManager={colorSchemeManager}
      defaultColorScheme="dark"
      cssVariablesResolver={resolver}
    >
      <Notifications position="bottom-right" autoClose={4000} />
      <RouterProvider router={router} />
    </MantineProvider>
  );
}

createRoot(document.getElementById('root') as HTMLElement).render(
  <StrictMode>
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    </I18nextProvider>
  </StrictMode>,
);
