import { ActionIcon, CopyButton, Group, TextInput, Tooltip } from '@mantine/core';
import { IconCheck, IconCopy, IconEye, IconEyeOff } from '@tabler/icons-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

/** Icon button that copies `value` and confirms with a tooltip. */
export function CopyButtonIcon({ value }: { value: string }) {
  const { t } = useTranslation();
  return (
    <CopyButton value={value} timeout={2000}>
      {({ copied, copy }) => (
        <Tooltip label={t(copied ? 'common:actions.copied' : 'common:actions.copy')} withArrow>
          <ActionIcon
            variant="subtle"
            color={copied ? 'teal' : 'gray'}
            size="sm"
            onClick={copy}
            aria-label={t(copied ? 'common:actions.copied' : 'common:actions.copy')}
          >
            {copied ? <IconCheck size={14} /> : <IconCopy size={14} />}
          </ActionIcon>
        </Tooltip>
      )}
    </CopyButton>
  );
}

interface CopyFieldProps {
  label: string;
  value: string;
  /** Masked until revealed (API keys). */
  secret?: boolean;
  /** Masks only part of the value until revealed (e.g. the `apikey=` of a URL); implies `secret`. */
  mask?: (value: string) => string;
  description?: string;
}

/** Read-only value with copy and, for secrets, reveal (API key, webhook URLs). */
export function CopyField({ label, value, secret: secretProp, mask, description }: CopyFieldProps) {
  const { t } = useTranslation();
  const [revealed, setRevealed] = useState(false);
  const secret = secretProp || !!mask;
  const masked = secret && !revealed;
  return (
    <TextInput
      label={label}
      description={description}
      value={masked ? (mask ? mask(value) : '•'.repeat(Math.min(value.length, 32))) : value}
      readOnly
      ff="monospace"
      rightSectionWidth={secret ? 64 : 36}
      rightSection={
        <Group gap={2} wrap="nowrap">
          {secret && (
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
          )}
          <CopyButtonIcon value={value} />
        </Group>
      }
    />
  );
}
