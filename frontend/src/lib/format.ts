/**
 * Number formatting (03-ui.md §4.2) through Intl, so units follow the UI language. Components call
 * these; they never concatenate numbers into translated sentences.
 */
const LOCALE = 'en-US';

function unit(value: number, name: string, options: Intl.NumberFormatOptions = {}): string {
  return new Intl.NumberFormat(LOCALE, { style: 'unit', unit: name, unitDisplay: 'narrow', ...options }).format(value);
}

const join = (parts: string[]) => new Intl.ListFormat(LOCALE, { type: 'unit', style: 'narrow' }).format(parts);

/** USD: 2 decimals at $1 or more, up to 4 significant digits below ($0.00042). */
export function formatUsd(value: number): string {
  const small = value > 0 && value < 1;
  const maximumFractionDigits = small ? Math.max(2, 3 - Math.floor(Math.log10(value))) : 2;
  return new Intl.NumberFormat(LOCALE, {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits,
  }).format(value);
}

/** `850 ms`, `42s`, `4m 05s`, `1h 12m`. */
export function formatDuration(ms: number): string {
  if (ms < 1000) return unit(Math.round(ms), 'millisecond', { unitDisplay: 'short' });
  const total = Math.round(ms / 1000);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return join([unit(h, 'hour'), unit(m, 'minute')]);
  if (m > 0) return join([unit(m, 'minute'), unit(s, 'second', { minimumIntegerDigits: 2 })]);
  return unit(s, 'second');
}

/** ETA prefixed with "~"; null while the server is still estimating. */
export function formatEta(seconds: number | null): string | null {
  return seconds == null ? null : `~${formatDuration(seconds * 1000)}`;
}

const BYTE_UNITS = ['B', 'KiB', 'MiB', 'GiB', 'TiB'] as const;

/** Binary units: `512 B`, `1.5 MiB`. */
export function formatBytes(bytes: number): string {
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < BYTE_UNITS.length - 1) {
    value /= 1024;
    i += 1;
  }
  const number = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: i === 0 ? 0 : 1 }).format(value);
  return `${number} ${BYTE_UNITS[i]}`;
}

/** 0.42 → `42%`. */
export function formatPercent(fraction: number): string {
  return new Intl.NumberFormat(LOCALE, { style: 'percent', maximumFractionDigits: 0 }).format(fraction);
}
