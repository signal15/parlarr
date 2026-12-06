import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

type Catalogue = Record<string, unknown>;

/** `./en/library.json` → `library`. */
export function namespaceOf(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1, -'.json'.length);
}

/**
 * Builds the i18next resources from glob results. Each feature adds its own `en/<namespace>.json`
 * (03-ui.md §1, §10), so there is no list of namespaces to edit.
 */
export function buildResources(modules: Record<string, { default: Catalogue }>) {
  const en = Object.fromEntries(Object.entries(modules).map(([path, mod]) => [namespaceOf(path), mod.default]));
  return { en };
}

export const resources = buildResources(
  import.meta.glob<{ default: Catalogue }>('./en/*.json', { eager: true }),
);
export const namespaces = Object.keys(resources.en);

void i18n.use(initReactI18next).init({
  resources,
  lng: 'en',
  fallbackLng: 'en',
  supportedLngs: ['en'],
  ns: namespaces,
  defaultNS: 'common',
  interpolation: { escapeValue: false }, // React escapes text itself
  returnNull: false,
  initAsync: false,
});

export default i18n;
