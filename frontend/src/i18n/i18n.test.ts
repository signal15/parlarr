import { describe, expect, it } from 'vitest';
import { NAV } from '../app/nav';
import { statusStyles } from '../theme/status';
import i18n, { buildResources, namespaceOf, namespaces } from './index';

describe('i18n loader', () => {
  it('derives the namespace from the file name', () => {
    expect(namespaceOf('./en/library.json')).toBe('library');
    expect(namespaceOf('/src/i18n/en/common.json')).toBe('common');
  });

  it('builds resources from glob results without a namespace list', () => {
    const resources = buildResources({
      './en/common.json': { default: { a: 'A' } },
      './en/activity.json': { default: { b: 'B' } },
    });
    expect(resources).toEqual({ en: { common: { a: 'A' }, activity: { b: 'B' } } });
  });

  it('loads every catalogue under en/ and resolves namespaced keys', () => {
    expect(namespaces).toEqual(expect.arrayContaining(['common', 'shell', 'nav', 'auth', 'errors', 'enums']));
    expect(i18n.t('common:actions.save')).toBe('Save');
    expect(i18n.t('shell:banners.disconnectedRetry', { count: 2 })).toBe('Connection lost. Reconnecting in 2 seconds…');
  });

  it('has a label for every sidebar group and item', () => {
    for (const group of NAV) {
      expect(i18n.exists(`nav:groups.${group.id}`), group.id).toBe(true);
      for (const item of group.items) expect(i18n.exists(`nav:items.${item.key}`), item.key).toBe(true);
    }
  });

  it('has a message for every API error code of 01-architecture.md §10', () => {
    const codes = [
      'bad_request', 'unauthorized', 'forbidden', 'setup_required', 'path_not_allowed', 'not_found', 'conflict',
      'payload_too_large', 'validation_error', 'blocked_destination', 'rate_limited', 'internal_error', 'upstream_error', 'unavailable',
    ];
    for (const code of codes) expect(i18n.exists(`errors:${code}`), code).toBe(true);
  });

  it('has a label for every status value', () => {
    for (const [domain, values] of Object.entries(statusStyles)) {
      for (const value of Object.keys(values)) expect(i18n.exists(`enums:${domain}.${value}`), `${domain}.${value}`).toBe(true);
    }
  });
});
