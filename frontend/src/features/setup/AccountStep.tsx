import { Alert, PasswordInput, Stack, TextInput } from '@mantine/core';
import { IconAlertTriangle } from '@tabler/icons-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState, type ChangeEvent, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '../../api/client';
import { keys } from '../../api/keys';
import type { SetupCredentials } from '../../api/shell-types';
import { errorMessage, fieldErrors } from '../../lib/errors';
import { alertStyles } from '../../theme/tone';
import { StepHeader, WizardFooter, type StepProps } from './frame';
import { clearProgress } from './steps';

const MIN_PASSWORD = 8;
const MAX_USERNAME = 64;

type Field = 'username' | 'password' | 'confirm';

/**
 * First-run step `account` (03-ui.md §5.2): username and password that protect the web UI. The
 * response sets the session cookie; once setup/status reports the account, the wizard loads
 * initialize.json and moves on to the next step.
 */
export function AccountStep({ step }: StepProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [values, setValues] = useState({ username: '', password: '', confirm: '' });
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({});

  const submit = useMutation({
    mutationFn: (credentials: SetupCredentials) => api.post('/setup/credentials', credentials),
    onSuccess: async () => {
      // A new account starts a new wizard: progress left by an earlier unfinished run must not skip steps.
      clearProgress();
      queryClient.removeQueries({ queryKey: keys.initialize() });
      await queryClient.invalidateQueries({ queryKey: keys.setupStatus() });
    },
    onError: (error) => setErrors(fieldErrors(error)),
  });

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    const found: Partial<Record<Field, string>> = {};
    if (!values.username.trim()) found.username = t('auth:validation.usernameRequired');
    else if (values.username.length > MAX_USERNAME) found.username = t('auth:validation.usernameTooLong', { max: MAX_USERNAME });
    if (values.password.length < MIN_PASSWORD) found.password = t('auth:validation.passwordTooShort', { min: MIN_PASSWORD });
    if (values.confirm !== values.password) found.confirm = t('auth:validation.passwordMismatch');
    setErrors(found);
    if (Object.keys(found).length === 0) submit.mutate({ username: values.username.trim(), password: values.password });
  };

  const unmatched = submit.isError && Object.keys(fieldErrors(submit.error)).length === 0;
  const field = (name: Field) => ({
    value: values[name],
    error: errors[name],
    onChange: (e: ChangeEvent<HTMLInputElement>) => {
      const value = e.currentTarget.value;
      setValues((v) => ({ ...v, [name]: value }));
    },
  });

  return (
    <form onSubmit={onSubmit} noValidate>
      <StepHeader step={step} />
      <Stack gap="md" maw={420}>
        {unmatched && (
          <Alert variant="light" icon={<IconAlertTriangle size={18} />} role="alert" styles={alertStyles('danger')}>
            {/* A 403 names the reason (host name, 01-architecture.md §12): show the server's words. */}
            {submit.error instanceof ApiError && submit.error.status === 403 ? submit.error.message : errorMessage(submit.error, t)}
          </Alert>
        )}
        <TextInput label={t('auth:fields.username')} autoComplete="username" required data-autofocus autoFocus {...field('username')} />
        <PasswordInput
          label={t('auth:fields.newPassword')}
          description={t('auth:setup.passwordHelp', { min: MIN_PASSWORD })}
          autoComplete="new-password"
          visibilityToggleButtonProps={{ 'aria-label': t('auth:fields.togglePassword') }}
          required
          {...field('password')}
        />
        <PasswordInput
          label={t('auth:fields.confirmPassword')}
          autoComplete="new-password"
          visibilityToggleButtonProps={{ 'aria-label': t('auth:fields.togglePassword') }}
          required
          {...field('confirm')}
        />
      </Stack>
      <WizardFooter step={step} busy={submit.isPending} nextLabel={t('auth:setup.submit')} />
    </form>
  );
}
