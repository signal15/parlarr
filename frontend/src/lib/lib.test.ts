import { describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { ApiError } from '../api/client';
import { DEFAULT_UI_SETTINGS } from '../api/shell-types';
import { displayDate, formatDateTime, formatPattern, formatRelative, formatTime } from './dates';
import { errorMessage, fieldErrors } from './errors';
import { formatBytes, formatDuration, formatEta, formatPercent, formatUsd } from './format';
import { readStored, writeStored } from './storage';

const NOW = Date.parse('2026-01-15T12:00:00Z');
const DATE = '2026-01-08T09:05:00Z'; // a Thursday, 7 days + 3 h earlier

describe('format', () => {
  it('formats money: 2 decimals from $1, up to 4 significant digits below', () => {
    expect(formatUsd(12.5)).toBe('$12.50');
    expect(formatUsd(1)).toBe('$1.00');
    expect(formatUsd(0.5)).toBe('$0.50');
    expect(formatUsd(0.012345)).toBe('$0.01235');
    expect(formatUsd(0.00042)).toBe('$0.00042');
    expect(formatUsd(0)).toBe('$0.00');
  });

  it('formats durations and ETAs', () => {
    expect(formatDuration(850)).toBe('850 ms');
    expect(formatDuration(42_000)).toBe('42s');
    expect(formatDuration(245_000)).toBe('4m 05s');
    expect(formatDuration(4_320_000)).toBe('1h 12m');
    expect(formatEta(245)).toBe('~4m 05s');
    expect(formatEta(null)).toBeNull();
  });

  it('formats bytes in binary units and percentages', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1536)).toBe('1.5 KiB');
    expect(formatBytes(3 * 1024 ** 3)).toBe('3 GiB');
    expect(formatPercent(0.42)).toBe('42%');
  });
});

describe('dates', () => {
  it('implements the six short and two long patterns', () => {
    expect(formatPattern(DATE, 'MMM D YYYY')).toBe('Jan 8 2026');
    expect(formatPattern(DATE, 'DD MMM YYYY')).toBe('08 Jan 2026');
    expect(formatPattern(DATE, 'MM/D/YYYY')).toBe('01/8/2026');
    expect(formatPattern(DATE, 'MM/DD/YYYY')).toBe('01/08/2026');
    expect(formatPattern(DATE, 'DD/MM/YYYY')).toBe('08/01/2026');
    expect(formatPattern(DATE, 'YYYY-MM-DD')).toBe('2026-01-08');
    expect(formatPattern(DATE, 'dddd, MMMM D YYYY')).toBe('Thursday, January 8 2026');
    expect(formatPattern(DATE, 'dddd, D MMMM YYYY')).toBe('Thursday, 8 January 2026');
  });

  it('formats 12 h and 24 h time', () => {
    expect(formatTime('2026-01-08T15:05:00Z', '24h')).toBe('15:05');
    expect(formatTime('2026-01-08T15:05:00Z', '12h')).toBe('3:05 PM');
  });

  it('shows relative dates under 7 days when enabled, absolute otherwise', () => {
    const ui = DEFAULT_UI_SETTINGS;
    expect(formatRelative(NOW - 3 * 3600_000, NOW)).toBe('3 hours ago');
    expect(formatRelative(NOW + 5 * 60_000, NOW)).toBe('in 5 minutes');
    expect(formatRelative(NOW - 10_000, NOW)).toBe('10 seconds ago');
    expect(formatRelative(NOW - 2 * 86400_000, NOW)).toBe('2 days ago');
    expect(displayDate(NOW - 3 * 3600_000, ui, NOW)).toEqual({ text: '3 hours ago', title: 'Thursday, January 15 2026 09:00' });
    expect(displayDate(DATE, ui, NOW).text).toBe('Jan 8 2026 09:05');
    expect(displayDate(NOW - 3 * 3600_000, { ...ui, showRelativeDates: false }, NOW).text).toBe('Jan 15 2026 09:00');
    expect(formatDateTime(DATE, { ...ui, shortDateFormat: 'YYYY-MM-DD', timeFormat: '12h' })).toBe('2026-01-08 9:05 AM');
  });
});

describe('errors', () => {
  const t = i18n.t.bind(i18n);

  it('prefers the catalogue message for known codes and falls back to the API message', () => {
    expect(errorMessage(new ApiError(404, 'not_found', 'Movie 3 not found', null, 'r'), t)).toBe('Not found.');
    expect(errorMessage(new ApiError(418, 'teapot', 'I am a teapot', null, null), t)).toBe('I am a teapot');
    expect(errorMessage(new Error('boom'), t)).toBe('boom');
    expect(errorMessage('plain', t)).toBe('plain');
  });

  it('maps 422 details to camelCase field paths', () => {
    const error = new ApiError(
      422,
      'validation_error',
      'Invalid',
      [
        { loc: ['body', 'remote', 'baseUrl'], msg: 'Invalid URL', type: 'url' },
        { loc: ['body', 'password'], msg: 'Too short', type: 'min' },
        { loc: ['body', 'password'], msg: 'Second message', type: 'x' },
      ],
      'r',
    );
    expect(fieldErrors(error)).toEqual({ 'remote.baseUrl': 'Invalid URL', password: 'Too short' });
    expect(fieldErrors(new ApiError(500, 'internal_error', 'x', null, null))).toEqual({});
  });
});

describe('storage', () => {
  it('round-trips JSON and falls back on missing or corrupt values', () => {
    writeStored('k', ['a']);
    expect(readStored('k', [])).toEqual(['a']);
    expect(readStored('missing', 7)).toBe(7);
    localStorage.setItem('bad', '{');
    expect(readStored('bad', 'fallback')).toBe('fallback');
  });
});
