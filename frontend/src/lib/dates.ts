import type { UiSettings } from '../api/shell-types';

/**
 * Dates per the `ui` settings section (03-ui.md §4.2) with Intl only: the six short and two long
 * patterns of 01-architecture.md §6.2, 12/24 h time and relative dates under 7 days.
 */
const LOCALE = 'en-US';
const WEEK_MS = 7 * 24 * 3600 * 1000;

type DateInput = string | number | Date;
export type DateSettings = Pick<UiSettings, 'shortDateFormat' | 'longDateFormat' | 'timeFormat' | 'showRelativeDates'>;

const toDate = (value: DateInput) => (value instanceof Date ? value : new Date(value));

function part(date: Date, options: Intl.DateTimeFormatOptions, type: Intl.DateTimeFormatPartTypes): string {
  return new Intl.DateTimeFormat(LOCALE, options).formatToParts(date).find((p) => p.type === type)?.value ?? '';
}

const TOKENS: Record<string, (d: Date) => string> = {
  YYYY: (d) => part(d, { year: 'numeric' }, 'year'),
  MMMM: (d) => part(d, { month: 'long' }, 'month'),
  MMM: (d) => part(d, { month: 'short' }, 'month'),
  MM: (d) => part(d, { month: '2-digit' }, 'month'),
  DD: (d) => part(d, { day: '2-digit' }, 'day'),
  D: (d) => part(d, { day: 'numeric' }, 'day'),
  dddd: (d) => part(d, { weekday: 'long' }, 'weekday'),
};

/** Formats with a pattern such as `MMM D YYYY` or `dddd, D MMMM YYYY`. */
export function formatPattern(value: DateInput, pattern: string): string {
  const date = toDate(value);
  return pattern.replace(/YYYY|MMMM|MMM|MM|DD|dddd|D/g, (token) => TOKENS[token](date));
}

export function formatTime(value: DateInput, timeFormat: UiSettings['timeFormat']): string {
  return new Intl.DateTimeFormat(LOCALE, {
    hour: timeFormat === '12h' ? 'numeric' : '2-digit',
    minute: '2-digit',
    hourCycle: timeFormat === '12h' ? 'h12' : 'h23',
  }).format(toDate(value));
}

/** "3 hours ago" / "in 5 minutes". */
export function formatRelative(value: DateInput, now: number = Date.now()): string {
  const diff = (toDate(value).getTime() - now) / 1000;
  const rtf = new Intl.RelativeTimeFormat(LOCALE, { numeric: 'auto' });
  const abs = Math.abs(diff);
  if (abs < 60) return rtf.format(Math.round(diff), 'second');
  if (abs < 3600) return rtf.format(Math.round(diff / 60), 'minute');
  if (abs < 86400) return rtf.format(Math.round(diff / 3600), 'hour');
  return rtf.format(Math.round(diff / 86400), 'day');
}

/** Short date + time, e.g. `Jan 15 2026 12:00`. */
export function formatDateTime(value: DateInput, ui: DateSettings): string {
  return `${formatPattern(value, ui.shortDateFormat)} ${formatTime(value, ui.timeFormat)}`;
}

/** Long date + time for tooltips, e.g. `Thursday, January 15 2026 12:00`. */
export function formatLongDateTime(value: DateInput, ui: DateSettings): string {
  return `${formatPattern(value, ui.longDateFormat)} ${formatTime(value, ui.timeFormat)}`;
}

/** What a timestamp shows: relative when enabled and under 7 days old, the absolute value as title. */
export function displayDate(value: DateInput, ui: DateSettings, now: number = Date.now()): { text: string; title: string } {
  const title = formatLongDateTime(value, ui);
  const recent = Math.abs(toDate(value).getTime() - now) < WEEK_MS;
  return { text: ui.showRelativeDates && recent ? formatRelative(value, now) : formatDateTime(value, ui), title };
}
