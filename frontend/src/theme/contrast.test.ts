import { describe, expect, it } from 'vitest';
import {
  accent,
  colorImpairedStatus,
  filled,
  status,
  statusTokens,
  surfaces,
  TINT_PERCENT,
  type Scheme,
} from './tokens';

// WCAG 2.x relative luminance and contrast ratio.
function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/** `pct` % of `fg` over `bg` in sRGB, as CSS color-mix(in srgb, ...) computes it. */
function mix(fg: string, bg: string, pct: number): string {
  const ch = (hex: string, i: number) => parseInt(hex.slice(i, i + 2), 16);
  const out = [1, 3, 5].map((i) => Math.round((ch(fg, i) * pct + ch(bg, i) * (100 - pct)) / 100));
  return `#${out.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

const WHITE = '#ffffff';
const schemes: Scheme[] = ['dark', 'light'];

describe.each(schemes)('%s theme contrast', (scheme) => {
  const s = surfaces[scheme];
  const allSurfaces = ['bg-body', 'bg-header', 'bg-sidebar', 'bg-surface', 'bg-raised', 'bg-hover'] as const;
  const panels = [s['bg-surface'], s['bg-raised'], s['bg-hover']];

  it.each(['text', 'text-secondary', 'text-dimmed'] as const)('%s is at least 4.5:1 on every surface', (token) => {
    for (const bg of allSurfaces) expect(contrast(s[token], s[bg]), `${token} on ${bg}`).toBeGreaterThanOrEqual(4.5);
  });

  it('border-input is at least 3:1 on surface, raised and body', () => {
    for (const bg of [s['bg-surface'], s['bg-raised'], s['bg-body']]) {
      expect(contrast(s['border-input'], bg)).toBeGreaterThanOrEqual(3);
    }
  });

  // The 2 px focus ring sits 2 px outside the control, on whatever surface holds it (WCAG 1.4.11
  // and 2.4.7; global.css restores it on Mantine inputs, #134).
  it('the accent focus ring is at least 3:1 on every surface', () => {
    for (const bg of allSurfaces) expect(contrast(accent[scheme].accent, s[bg]), `ring on ${bg}`).toBeGreaterThanOrEqual(3);
  });

  it('accent text is at least 4.5:1 on surface, raised and hover', () => {
    for (const bg of panels) expect(contrast(accent[scheme].accent, bg)).toBeGreaterThanOrEqual(4.5);
  });

  it('text is at least 4.5:1 on the selected (tinted) background', () => {
    const selected = mix(accent[scheme].accent, s['bg-surface'], TINT_PERCENT.selected[scheme]);
    expect(contrast(s.text, selected)).toBeGreaterThanOrEqual(4.5);
  });

  it('white text is at least 4.5:1 on every filled background', () => {
    for (const bg of [accent[scheme]['accent-filled'], ...Object.values(filled[scheme])]) {
      expect(contrast(WHITE, bg), bg).toBeGreaterThanOrEqual(4.5);
    }
  });

  const checkStatus = (palette: Record<string, string>) => {
    for (const [name, colour] of Object.entries(palette)) {
      for (const bg of panels) expect(contrast(colour, bg), `${name} on ${bg}`).toBeGreaterThanOrEqual(4.5);
      const tint = mix(colour, s['bg-surface'], TINT_PERCENT.badge);
      expect(contrast(colour, tint), `${name} on its badge tint`).toBeGreaterThanOrEqual(4.5);
      // Alerts and banners put body and help text on the same tint.
      for (const text of [s.text, s['text-secondary']]) {
        expect(contrast(text, tint), `${text} on the ${name} tint`).toBeGreaterThanOrEqual(4.5);
      }
    }
  };

  it.each(statusTokens)('status %s passes on panels and on its badge tint', (token) => {
    checkStatus({ [token]: status[scheme][token] });
  });

  it('accent passes on its badge tint', () => checkStatus({ accent: accent[scheme].accent }));

  it('colour-impaired status colours pass the same checks', () => checkStatus(colorImpairedStatus[scheme]));
});

describe('contrast()', () => {
  it('matches the WCAG reference values', () => {
    expect(contrast('#000000', WHITE)).toBeCloseTo(21, 5);
    expect(contrast(WHITE, WHITE)).toBe(1);
  });
});
