import { TINT_PERCENT, type ToneToken } from './tokens';

const tint = (tone: ToneToken) => `color-mix(in srgb, var(--parlarr-${tone}) ${TINT_PERCENT.badge}%, var(--parlarr-bg-surface))`;

/** Light badge look: text and icon in the tone, background at 15 % over the surface (03-ui.md §9.2). */
export function toneStyle(tone: ToneToken) {
  return { color: `var(--parlarr-${tone})`, background: tint(tone) };
}

/** Mantine `Alert` styles for a tone, built from the same tokens (contrast-tested pairs). */
export function alertStyles(tone: ToneToken) {
  return {
    root: { background: tint(tone), border: `1px solid color-mix(in srgb, var(--parlarr-${tone}) 40%, transparent)` },
    title: { color: `var(--parlarr-${tone})` },
    icon: { color: `var(--parlarr-${tone})` },
    message: { color: 'var(--parlarr-text)' },
  };
}
