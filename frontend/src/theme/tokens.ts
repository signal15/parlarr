/**
 * Colour tokens (03-ui.md §9). Components use the `--parlarr-*` CSS variables that theme.ts
 * derives from these values, never raw hex. contrast.test.ts checks every documented pair.
 */
export type Scheme = 'dark' | 'light';

/**
 * Accent scale built around the brand body colour #1E7FCB (assets/brand/README.md, index 5),
 * which replaces the provisional teal scale as 03-ui.md §9.2 asks.
 */
export const accentScale = [
  '#e9f3fc',
  '#cae3f7',
  '#9dccf1',
  '#71b5ea',
  '#56a7e6',
  '#1e7fcb',
  '#1a6cad',
  '#165f97',
  '#124b78',
  '#0c3554',
] as const;

export const surfaceTokens = [
  'bg-body',
  'bg-header',
  'bg-sidebar',
  'bg-surface',
  'bg-raised',
  'bg-hover',
  'border',
  'border-input',
  'text',
  'text-secondary',
  'text-dimmed',
] as const;
export type SurfaceToken = (typeof surfaceTokens)[number];

export const statusTokens = ['success', 'warning', 'danger', 'info', 'neutral'] as const;
export type StatusToken = (typeof statusTokens)[number];
/** Status colour or the accent: what a badge or progress bar can be painted with. */
export type ToneToken = StatusToken | 'accent';

export const surfaces: Record<Scheme, Record<SurfaceToken, string>> = {
  dark: {
    'bg-body': '#17191c',
    'bg-header': '#111315',
    'bg-sidebar': '#1b1e22',
    'bg-surface': '#202328',
    'bg-raised': '#292d33',
    'bg-hover': '#30353c',
    border: '#3a4049',
    'border-input': '#78808b',
    text: '#e8eaed',
    'text-secondary': '#b3b9c2',
    'text-dimmed': '#9ba2ac',
  },
  light: {
    'bg-body': '#f2f4f6',
    'bg-header': '#ffffff',
    'bg-sidebar': '#f8f9fa',
    'bg-surface': '#ffffff',
    'bg-raised': '#ffffff',
    'bg-hover': '#eef1f4',
    border: '#d3d8de',
    'border-input': '#7d8691',
    text: '#1b1f24',
    'text-secondary': '#454d57',
    'text-dimmed': '#5f6873',
  },
};

export const accent: Record<Scheme, { accent: string; 'accent-filled': string }> = {
  dark: { accent: accentScale[4], 'accent-filled': accentScale[6] },
  light: { accent: accentScale[7], 'accent-filled': accentScale[7] },
};

export const status: Record<Scheme, Record<StatusToken, string>> = {
  dark: {
    success: '#5cc98a',
    warning: '#e8b04a',
    danger: '#f5807a',
    info: '#6aa8f0',
    neutral: '#a0a7b1',
  },
  light: {
    success: '#22723f',
    warning: '#8a5a00',
    danger: '#b42318',
    info: '#1f5fbf',
    neutral: '#59616b',
  },
};

/** Background colours for white text (buttons). Identical in both schemes except danger. */
export const filled: Record<Scheme, Record<'danger' | 'success' | 'warning', string>> = {
  dark: { danger: '#c0392b', success: '#22723f', warning: '#8a5a00' },
  light: { danger: '#b42318', success: '#22723f', warning: '#8a5a00' },
};

/** `ui.colorImpairedMode`: no state depends on telling red from green. */
export const colorImpairedStatus: Record<Scheme, Pick<Record<StatusToken, string>, 'success' | 'warning' | 'danger'>> = {
  dark: { success: '#56b4e9', warning: '#f0e442', danger: '#ff7a45' },
  light: { success: '#1e64a8', warning: '#6f5e00', danger: '#a93607' },
};

/** Badge and selection tints: a token at this share over the surface (03-ui.md §9.2). */
export const TINT_PERCENT = { badge: 15, selected: { dark: 16, light: 12 } } as const;
