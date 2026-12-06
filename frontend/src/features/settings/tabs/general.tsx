import { ActionIcon, Button, Group, PasswordInput, Skeleton, Stack, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconEye, IconEyeOff, IconKey, IconRefresh } from '@tabler/icons-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError, refreshSession } from '../../../api/client';
import { keys } from '../../../api/keys';
import { useSession } from '../../../app/guards';
import { ConfirmModal } from '../../../components/ConfirmModal';
import { CopyButtonIcon } from '../../../components/CopyField';
import { ErrorState } from '../../../components/ErrorState';
import { errorMessage, fieldErrors } from '../../../lib/errors';
import { useSystemStatus } from '../queries';
import { FieldRow } from '../SchemaForm';
import classes from '../settings.module.css';
import type { ApiKeyResponse, CredentialsUpdate } from '../types';

/** General tab, above the `general` and `jobs` sections: Host (read-only) and Security (03-ui.md §5.11). */
export function Before() {
  return (
    <>
      <HostBlock />
      <SecurityBlock />
    </>
  );
}

/** Port, URL base, config dir and database come from environment variables (D9): read-only. */
function HostBlock() {
  const { t } = useTranslation();
  const status = useSystemStatus();
  const data = status.data;
  return (
    <fieldset className={`${classes.group} ${classes.section}`}>
      <legend>{t('settings:host.title')}</legend>
      {status.isPending && (
        <Stack gap="xs" data-loading>
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} h={20} maw={480} />
          ))}
        </Stack>
      )}
      {status.isError && <ErrorState error={status.error} onRetry={() => void status.refetch()} section />}
      {data && (
        <dl className={classes.readOnly}>
          <dt>{t('settings:host.port')}</dt>
          <dd>{data.port}</dd>
          <dt>{t('settings:host.urlBase')}</dt>
          <dd>{data.urlBase || t('settings:host.urlBaseNone')}</dd>
          <dt>{t('settings:host.configDir')}</dt>
          <dd>{data.configDir}</dd>
          <dt>{t('settings:host.database')}</dt>
          <dd>{t('settings:host.databaseValue', { type: t(`settings:host.databaseTypes.${data.databaseType}`), version: data.databaseVersion })}</dd>
        </dl>
      )}
      <div className={classes.help}>{t('settings:host.envNote')}</div>
    </fieldset>
  );
}

/** API key (show, copy, regenerate) and the username/password change (D10). */
function SecurityBlock() {
  const { t } = useTranslation();
  const session = useSession();
  const queryClient = useQueryClient();
  const [revealed, setRevealed] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const apiKey = session?.apiKey ?? '';

  const regenerate = useMutation({
    mutationFn: () => api.post<ApiKeyResponse>('/auth/apikey/regenerate'),
    // The old key stops working at once: reload initialize.json so every request (and the
    // WebSocket, which the server closes with 4401 and which reconnects by itself) uses the new one.
    onSuccess: async () => {
      queryClient.setQueryData(keys.initialize(), await refreshSession());
      setConfirming(false);
      setRevealed(true);
      notifications.show({ color: 'teal', message: t('settings:security.regenerated') });
    },
    onError: (error) => {
      setConfirming(false);
      notifications.show({ color: 'red', message: errorMessage(error, t) });
    },
  });

  return (
    <fieldset className={`${classes.group} ${classes.section}`}>
      <legend>{t('settings:security.title')}</legend>
      <FieldRow id="settings-api-key" label={t('settings:security.apiKey')} help={t('settings:security.apiKeyHelp')}>
        <Group gap="xs" wrap="wrap" className={classes.long}>
          <TextInput
            id="settings-api-key"
            flex={1}
            miw={220}
            readOnly
            ff="monospace"
            value={revealed ? apiKey : '•'.repeat(Math.min(apiKey.length, 32))}
            rightSectionWidth={64}
            rightSection={
              <Group gap={2} wrap="nowrap">
                <ActionIcon
                  variant="subtle"
                  color="gray"
                  size="sm"
                  onClick={() => setRevealed((r) => !r)}
                  aria-label={t(revealed ? 'common:actions.hide' : 'common:actions.show')}
                  aria-pressed={revealed}
                >
                  {revealed ? <IconEyeOff size={14} /> : <IconEye size={14} />}
                </ActionIcon>
                <CopyButtonIcon value={apiKey} />
              </Group>
            }
          />
          <Button variant="default" leftSection={<IconRefresh size={16} />} onClick={() => setConfirming(true)}>
            {t('settings:security.regenerate')}
          </Button>
        </Group>
      </FieldRow>
      <CredentialsForm />
      <ConfirmModal
        opened={confirming}
        title={t('settings:security.regenerateTitle')}
        message={t('settings:security.regenerateMessage')}
        confirmLabel={t('settings:security.regenerate')}
        danger
        loading={regenerate.isPending}
        onConfirm={() => regenerate.mutate()}
        onClose={() => setConfirming(false)}
      />
    </fieldset>
  );
}

const EMPTY = { currentPassword: '', username: '', newPassword: '' };

function CredentialsForm() {
  const { t } = useTranslation();
  const [form, setForm] = useState(EMPTY);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const update = (key: keyof typeof EMPTY, value: string) => {
    setForm((current) => ({ ...current, [key]: value }));
    setErrors((current) => ({ ...current, [key]: '' }));
  };
  const change = useMutation({
    mutationFn: (body: CredentialsUpdate) => api.put<unknown>('/auth/credentials', body),
    onSuccess: () => {
      setForm(EMPTY);
      notifications.show({ color: 'teal', message: t('settings:security.credentialsSaved') });
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 403) setErrors({ currentPassword: t('settings:security.wrongPassword') });
      else if (Object.keys(fieldErrors(error)).length) setErrors(fieldErrors(error));
      else notifications.show({ color: 'red', message: errorMessage(error, t) });
    },
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const found: Record<string, string> = {};
    if (!form.currentPassword) found.currentPassword = t('settings:validation.required');
    if (!form.username.trim()) found.username = t('settings:validation.required');
    if (form.newPassword && form.newPassword.length < 8) found.newPassword = t('settings:validation.minLength', { count: 8 });
    setErrors(found);
    if (Object.keys(found).length) return;
    change.mutate({ currentPassword: form.currentPassword, username: form.username.trim(), newPassword: form.newPassword || null });
  };
  const order = { inputWrapperOrder: ['input', 'error', 'description'] as ('input' | 'error' | 'description')[] };
  return (
    <form onSubmit={submit} noValidate aria-label={t('settings:security.credentials')}>
      <FieldRow id="settings-credentials-username" label={t('settings:security.username')} required>
        <TextInput
          {...order}
          id="settings-credentials-username"
          className={classes.medium}
          autoComplete="username"
          value={form.username}
          onChange={(event) => update('username', event.currentTarget.value)}
          description={t('settings:security.usernameHelp')}
          error={errors.username || undefined}
        />
      </FieldRow>
      <FieldRow id="settings-credentials-new" label={t('settings:security.newPassword')}>
        <PasswordInput
          {...order}
          id="settings-credentials-new"
          className={classes.medium}
          autoComplete="new-password"
          visibilityToggleButtonProps={{ 'aria-label': t('auth:fields.togglePassword') }}
          value={form.newPassword}
          onChange={(event) => update('newPassword', event.currentTarget.value)}
          description={t('settings:security.newPasswordHelp')}
          error={errors.newPassword || undefined}
        />
      </FieldRow>
      <FieldRow id="settings-credentials-current" label={t('settings:security.currentPassword')} required>
        <PasswordInput
          {...order}
          id="settings-credentials-current"
          className={classes.medium}
          autoComplete="current-password"
          visibilityToggleButtonProps={{ 'aria-label': t('auth:fields.togglePassword') }}
          value={form.currentPassword}
          onChange={(event) => update('currentPassword', event.currentTarget.value)}
          description={t('settings:security.currentPasswordHelp')}
          error={errors.currentPassword || undefined}
        />
      </FieldRow>
      <div className={classes.row}>
        <div />
        <div>
          <Button type="submit" variant="default" leftSection={<IconKey size={16} />} loading={change.isPending}>
            {t('settings:security.changeCredentials')}
          </Button>
        </div>
      </div>
    </form>
  );
}
