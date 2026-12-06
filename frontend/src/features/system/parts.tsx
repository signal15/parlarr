import { Badge } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconCheck, IconX, type Icon } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { toneStyle } from '../../theme/tone';
import type { ToneToken } from '../../theme/tokens';
import classes from './system.module.css';

interface SectionCardProps {
  title: string;
  icon: Icon;
  /** Right side of the header (a badge or a small action). */
  aside?: ReactNode;
  children: ReactNode;
  /** Body without padding (lists that draw their own rows). */
  flush?: boolean;
}

/** A titled card; the title is an `h2` under the page's `h1`. */
export function SectionCard({ title, icon: Icon, aside, children, flush }: SectionCardProps) {
  return (
    <section className={classes.card} aria-label={title}>
      <header className={classes.cardHeader}>
        <h2 className={classes.cardTitle}>
          <Icon size={18} stroke={1.6} aria-hidden />
          {title}
        </h2>
        {aside}
      </header>
      {flush ? children : <div className={classes.cardBody}>{children}</div>}
    </section>
  );
}

/** Label/value pairs as a definition list (stacks on narrow screens). */
export function Facts({ items }: { items: [label: string, value: ReactNode][] }) {
  return (
    <dl className={classes.facts}>
      {items.map(([label, value]) => (
        <div key={label} style={{ display: 'contents' }}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A small badge with an icon and text, never colour alone (03-ui.md §4.3). */
export function ToneBadge({ tone, icon: Icon, children }: { tone: ToneToken; icon: Icon; children: ReactNode }) {
  return (
    <Badge
      size="sm"
      radius="sm"
      variant="light"
      tt="none"
      fw={500}
      px={6}
      style={{ ...toneStyle(tone), height: 'auto', minHeight: 18, whiteSpace: 'normal' }}
      leftSection={<Icon size={12} stroke={2} aria-hidden />}
    >
      {children}
    </Badge>
  );
}

/** Yes/no as a success or neutral badge. */
export function YesNo({ value, yes, no }: { value: boolean; yes: string; no: string }) {
  return value ? (
    <ToneBadge tone="success" icon={IconCheck}>
      {yes}
    </ToneBadge>
  ) : (
    <ToneBadge tone="neutral" icon={IconX}>
      {no}
    </ToneBadge>
  );
}

/** Size of a row action icon: a 40 px touch target below sm (03-ui.md §12), 32 px otherwise. */
export function useRowActionSize(): number {
  return useMediaQuery('(max-width: 48em)') ? 40 : 32;
}
