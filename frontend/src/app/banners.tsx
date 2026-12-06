import { Alert, CloseButton, Group, Stack, Text } from '@mantine/core';
import { IconAlertTriangle, IconInfoCircle, IconPlugConnectedX, IconPower } from '@tabler/icons-react';
import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import type { LiveState } from '../api/ws';
import type { StatusToken } from '../theme/tokens';

export interface Banner {
  id: string;
  tone: StatusToken;
  message: ReactNode;
  /** Buttons or links shown after the message. */
  actions?: ReactNode;
  /** Shows a close button; the banner's owner decides when it comes back. */
  dismissible?: boolean;
}

let banners: Banner[] = [];
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((listener) => listener());

/** Global banner stack under the header (03-ui.md §3.6). Later PRs add banners through this. */
export const bannerStore = {
  show(banner: Banner) {
    banners = [...banners.filter((b) => b.id !== banner.id), banner];
    emit();
  },
  hide(id: string) {
    banners = banners.filter((b) => b.id !== id);
    emit();
  },
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  get: () => banners,
};

export function useBanner() {
  return { show: bannerStore.show, hide: bannerStore.hide };
}

const DISCONNECTED_AFTER_MS = 5_000;

/** Current time, ticking every second while `active`. */
export function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [active]);
  return now;
}

const ICONS: Record<StatusToken, typeof IconInfoCircle> = {
  info: IconInfoCircle,
  neutral: IconInfoCircle,
  success: IconInfoCircle,
  warning: IconAlertTriangle,
  danger: IconAlertTriangle,
};

function BannerView({ banner, onClose }: { banner: Banner & { icon?: typeof IconInfoCircle }; onClose?: () => void }) {
  const { t } = useTranslation();
  const Icon = banner.icon ?? ICONS[banner.tone];
  return (
    <Alert
      radius={0}
      variant="light"
      py="xs"
      icon={<Icon size={18} />}
      role={banner.tone === 'danger' ? 'alert' : 'status'}
      styles={{
        root: {
          background: `color-mix(in srgb, var(--parlarr-${banner.tone}) 15%, var(--parlarr-bg-surface))`,
          borderBottom: '1px solid var(--parlarr-border)',
        },
        icon: { color: `var(--parlarr-${banner.tone})` },
      }}
    >
      <Group justify="space-between" gap="sm" wrap="wrap">
        <Text size="sm" c="var(--parlarr-text)">
          {banner.message}
        </Text>
        <Group gap="xs">
          {banner.actions}
          {onClose && <CloseButton size="sm" aria-label={t('common:actions.dismiss')} onClick={onClose} />}
        </Group>
      </Group>
    </Alert>
  );
}

/** Built-in connection banners (Disconnected, Restarting, Shut down) plus the store's banners. */
export function Banners({ live }: { live: LiveState }) {
  const { t } = useTranslation();
  const stored = useSyncExternalStore(bannerStore.subscribe, bannerStore.get);
  const { status, shutdown } = live;
  const now = useNow(status.closedAt !== null && !shutdown);
  const builtIn: (Banner & { icon?: typeof IconInfoCircle })[] = [];

  if (shutdown) {
    builtIn.push({
      id: 'shutdown',
      tone: shutdown.restart ? 'info' : 'danger',
      icon: IconPower,
      message: t(shutdown.restart ? 'shell:banners.restarting' : 'shell:banners.shutDown'),
    });
  } else if (status.closedAt !== null && now - status.closedAt > DISCONNECTED_AFTER_MS) {
    const seconds = status.retryAt ? Math.max(0, Math.ceil((status.retryAt - now) / 1000)) : 0;
    builtIn.push({
      id: 'disconnected',
      tone: 'warning',
      icon: IconPlugConnectedX,
      message:
        status.state === 'closed' && seconds > 0
          ? t('shell:banners.disconnectedRetry', { count: seconds })
          : t('shell:banners.disconnected'),
    });
  }

  if (builtIn.length === 0 && stored.length === 0) return null;
  return (
    <Stack gap={0} data-testid="banners">
      {builtIn.map((banner) => (
        <BannerView key={banner.id} banner={banner} />
      ))}
      {stored.map((banner) => (
        <BannerView key={banner.id} banner={banner} onClose={banner.dismissible ? () => bannerStore.hide(banner.id) : undefined} />
      ))}
    </Stack>
  );
}
