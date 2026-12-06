import { Alert, Button, Checkbox, PasswordInput, Stack, TextInput } from '@mantine/core';
import { IconAlertTriangle } from '@tabler/icons-react';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, useSearchParams } from 'react-router';
import { getUrlBase } from '../../api/client';
import { Splash, useSetupStatus } from '../../app/guards';
import { CenteredCard } from '../../components/CenteredCard';
import { alertStyles } from '../../theme/tone';

/**
 * A same-origin path under the URL base only (SEC-08). Dropped: schemes, `//host`, backslashes,
 * control characters and spaces (browsers strip tabs and newlines, so `/\t/evil.example` would
 * become `//evil.example`), and paths that resolve outside the URL base.
 */
export function safeReturnUrl(value: string | null): string {
  if (!value || !value.startsWith('/') || value.startsWith('//') || value.includes('\\')) return '';
  if ([...value].some((c) => c <= ' ' || c === '\x7f')) return '';
  const url = new URL(value, window.location.origin);
  const base = getUrlBase();
  if (url.origin !== window.location.origin) return '';
  if (base && url.pathname !== base && !url.pathname.startsWith(`${base}/`)) return '';
  return value;
}

/**
 * Forms login (03-ui.md §5.1): a native form posting to `{urlBase}/login`, which answers with a 303,
 * so it works without JavaScript state. `?error=1` and `?error=rate_limited` show an alert.
 */
export function LoginPage() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const setup = useSetupStatus();
  const username = useRef<HTMLInputElement>(null);
  const alert = useRef<HTMLDivElement>(null);
  const error = params.get('error');
  const returnUrl = safeReturnUrl(params.get('returnUrl'));

  useEffect(() => {
    if (!setup.data) return;
    if (error) alert.current?.focus();
    else username.current?.focus();
  }, [setup.data, error]);

  if (setup.data?.setupRequired) return <Navigate to="/setup/account" replace />;
  if (setup.isPending) return <Splash />;

  return (
    <CenteredCard pageId="login" title={t('shell:appName')} documentTitle={t('auth:login.documentTitle')} width={360}>
      <form method="post" action={`${getUrlBase()}/login`}>
        <Stack gap="md">
          {error && (
            <Alert
              ref={alert}
              tabIndex={-1}
              variant="light"
              icon={<IconAlertTriangle size={18} />}
              role="alert"
              styles={alertStyles('danger')}
            >
              {t(error === 'rate_limited' ? 'auth:login.rateLimited' : 'auth:login.failed')}
            </Alert>
          )}
          <TextInput ref={username} name="username" label={t('auth:fields.username')} autoComplete="username" required />
          <PasswordInput
            name="password"
            label={t('auth:fields.password')}
            autoComplete="current-password"
            required
            visibilityToggleButtonProps={{ 'aria-label': t('auth:fields.togglePassword') }}
          />
          <Checkbox name="rememberMe" value="true" label={t('auth:login.rememberMe')} />
          {returnUrl && <input type="hidden" name="returnUrl" value={returnUrl} />}
          <Button type="submit" fullWidth mt="xs">
            {t('auth:login.submit')}
          </Button>
        </Stack>
      </form>
    </CenteredCard>
  );
}
