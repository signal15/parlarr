import {
  createTheme,
  localStorageColorSchemeManager,
  rem,
  type CSSVariablesResolver,
  type MantineColorsTuple,
} from '@mantine/core';
import i18n from '../i18n';
import {
  accent,
  accentScale,
  colorImpairedStatus,
  filled,
  status,
  surfaces,
  TINT_PERCENT,
  type Scheme,
} from './tokens';

const SYSTEM_FONT =
  '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans", "Helvetica Neue", Arial, sans-serif';

const d = surfaces.dark;
// Mantine's own dark greys, aligned with the surface tokens so built-in components match.
const darkTuple: MantineColorsTuple = [
  d.text,
  d['text-secondary'],
  d['text-dimmed'],
  d['border-input'],
  d.border,
  d['bg-hover'],
  d['bg-raised'],
  d['bg-surface'],
  d['bg-sidebar'],
  d['bg-header'],
];

export const theme = createTheme({
  primaryColor: 'parlarr',
  primaryShade: { dark: 6, light: 7 },
  colors: { parlarr: [...accentScale], dark: darkTuple },
  fontFamily: SYSTEM_FONT,
  fontFamilyMonospace: 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace',
  fontSizes: { xs: rem(11), sm: rem(13), md: rem(14), lg: rem(16), xl: rem(20) },
  lineHeights: { xs: '1.45', sm: '1.45', md: '1.45', lg: '1.45', xl: '1.45' },
  headings: {
    fontWeight: '600',
    sizes: {
      h1: { fontSize: rem(22), lineHeight: '1.3' },
      h2: { fontSize: rem(18), lineHeight: '1.35' },
      h3: { fontSize: rem(15), lineHeight: '1.4' },
      h4: { fontSize: rem(13), lineHeight: '1.4' },
    },
  },
  spacing: { xs: rem(4), sm: rem(8), md: rem(12), lg: rem(16), xl: rem(24) },
  radius: { xs: rem(2), sm: rem(3), md: rem(4), lg: rem(6), xl: rem(8) },
  defaultRadius: 'sm',
  focusRing: 'auto',
  respectReducedMotion: true,
  cursorType: 'pointer',
  components: {
    // notifications.show(): a named close button, and a description that keeps text contrast
    // under a title (Mantine dims it below 4.5:1 in the light scheme).
    Notification: {
      defaultProps: { closeButtonProps: { 'aria-label': i18n.t('common:actions.close') } },
      styles: { description: { color: 'var(--parlarr-text-secondary)' } },
    },
  },
});

function schemeVariables(scheme: Scheme, colorImpaired: boolean): Record<string, string> {
  const s = surfaces[scheme];
  const st = { ...status[scheme], ...(colorImpaired ? colorImpairedStatus[scheme] : {}) };
  const vars: Record<string, string> = {};
  for (const [name, value] of Object.entries({ ...s, ...accent[scheme], ...st })) {
    vars[`--parlarr-${name}`] = value;
  }
  for (const [name, value] of Object.entries(filled[scheme])) vars[`--parlarr-${name}-filled`] = value;
  vars['--parlarr-bg-selected'] =
    `color-mix(in srgb, var(--parlarr-accent) ${TINT_PERCENT.selected[scheme]}%, var(--parlarr-bg-surface))`;
  const shadow = scheme === 'dark' ? '0 4px 16px rgba(0, 0, 0, 0.45)' : '0 4px 12px rgba(16, 24, 40, 0.12)';
  return {
    ...vars,
    '--parlarr-shadow-overlay': shadow,
    '--mantine-shadow-sm': scheme === 'dark' ? 'none' : '0 1px 2px rgba(16, 24, 40, 0.08)',
    '--mantine-shadow-md': shadow,
    '--mantine-color-body': s['bg-body'],
    '--mantine-color-text': s.text,
    '--mantine-color-dimmed': s['text-dimmed'],
    '--mantine-color-placeholder': s['text-dimmed'],
    '--mantine-color-anchor': accent[scheme].accent,
    '--mantine-color-default': s['bg-raised'],
    '--mantine-color-default-hover': s['bg-hover'],
    '--mantine-color-default-color': s.text,
    '--mantine-color-default-border': s['border-input'],
    '--mantine-color-error': st.danger,
  };
}

/** CSS variables per colour scheme; `colorImpaired` swaps the success/warning/danger hues. */
export function cssVariablesResolver(colorImpaired: boolean): CSSVariablesResolver {
  return () => ({
    variables: {
      '--parlarr-header-height': rem(56),
      '--parlarr-sidebar-width': rem(216),
      '--parlarr-toolbar-height': rem(48),
      '--parlarr-row-height': rem(36),
    },
    dark: schemeVariables('dark', colorImpaired),
    light: schemeVariables('light', colorImpaired),
  });
}

/** Same key on login and setup pages, so they render in the right theme before any API call. */
export const colorSchemeManager = localStorageColorSchemeManager({ key: 'parlarr-color-scheme' });
