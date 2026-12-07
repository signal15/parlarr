import { ActionIcon, Group, TextInput, Tooltip } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconCheck, IconCopy, IconEye, IconEyeOff } from '@tabler/icons-react';
import { useEffect, useRef, useState, type MouseEvent } from 'react';
import { useTranslation } from 'react-i18next';

/**
 * Copies `value` and returns whether it worked. Browsers provide `navigator.clipboard` only in
 * secure contexts (HTTPS, loopback), so it is missing when the app is opened over plain HTTP from
 * another computer. Then, or when `writeText` rejects, copy the selection of a temporary textarea
 * with `execCommand('copy')`, which needs no secure context, and give the focus back to `button`.
 */
async function copyText(value: string, button: HTMLElement): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    // No clipboard API (TypeError) or writeText was refused: fall back below.
  }
  const area = document.createElement('textarea');
  area.value = value;
  area.readOnly = true; // no on-screen keyboard on touch screens
  // Fixed so focusing it does not scroll the page; 12pt so iOS does not zoom in.
  area.style.cssText = 'position:fixed;top:0;left:0;opacity:0;font-size:12pt';
  document.body.append(area);
  area.focus();
  area.select();
  area.setSelectionRange(0, value.length); // iOS ignores select() on read-only fields
  let copied = false;
  try {
    copied = document.execCommand('copy');
  } catch {
    // Treated like a false return: the caller reports the failure.
  }
  area.remove();
  button.focus();
  return copied;
}

/** Icon button that copies `value` and confirms with a tooltip; a failure shows a notification. */
export function CopyButtonIcon({ value }: { value: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const timer = useRef<number>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const copy = async (event: MouseEvent<HTMLButtonElement>) => {
    const ok = await copyText(value, event.currentTarget);
    window.clearTimeout(timer.current);
    setCopied(ok);
    if (ok) timer.current = window.setTimeout(() => setCopied(false), 2000);
    else notifications.show({ color: 'red', message: t('common:actions.copyFailed') });
  };
  const label = t(copied ? 'common:actions.copied' : 'common:actions.copy');
  return (
    <Tooltip label={label} withArrow>
      <ActionIcon variant="subtle" color={copied ? 'teal' : 'gray'} size="sm" onClick={copy} aria-label={label}>
        {copied ? <IconCheck size={14} /> : <IconCopy size={14} />}
      </ActionIcon>
    </Tooltip>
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
