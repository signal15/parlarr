import { ActionIcon, Badge, Button, ColorInput, Group, Input, Menu, Stack, Text } from '@mantine/core';
import { IconAlertTriangle, IconArrowDown, IconArrowUp, IconChecks, IconChevronDown, IconPalette, IconPlus, IconTrash } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../../../api/client';
import type { components } from '../../../api/schema';
import { keys } from '../../../api/keys';
import { toneStyle } from '../../../theme/tone';
import type { WidgetProps } from '../extension';
import classes from '../settings.module.css';

type PalettePreset = components['schemas']['PalettePresetResource'];
export type CvdKind = 'protan' | 'deutan' | 'tritan';
type Lab = [number, number, number];

/*
 * The colour science of brief D13, ported from backend/parlarr/renderer/style.py so the warnings
 * follow every keystroke: CIEDE2000 in CIELAB (D65), colour-vision deficiency simulated with the
 * Machado et al. (2009) matrices at severity 1.0 in linear sRGB, and the WCAG 2.x contrast ratio.
 * The two thresholds are D13 criteria; tests/renderer/test_palette.py holds the default palette to
 * them or to stricter values.
 */
export const MIN_ADJACENT_DISTANCE = 25;
export const MIN_CONTRAST = 7;
const MIN_COLOURS = 2;
const MAX_COLOURS = 16;
const HEX = /^#[0-9A-Fa-f]{6}$/;

const rgb = (hex: string): [number, number, number] => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255) as [number, number, number];
const linear = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const gamma = (c: number) => {
  const v = Math.min(Math.max(c, 0), 1);
  return v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055;
};
const rad = (deg: number) => (deg * Math.PI) / 180;
const deg = (r: number) => (r * 180) / Math.PI;

export function srgbToLab(hex: string): Lab {
  const [r, g, b] = rgb(hex).map(linear);
  const x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047;
  const y = 0.2126729 * r + 0.7151522 * g + 0.072175 * b;
  const z = (0.0193339 * r + 0.119192 * g + 0.9503041 * b) / 1.08883;
  const f = (t: number) => (t > (6 / 29) ** 3 ? Math.cbrt(t) : t / (3 * (6 / 29) ** 2) + 4 / 29);
  return [116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))];
}

/** CIEDE2000 colour difference (Sharma, Wu and Dalal 2005), kL = kC = kH = 1. */
export function ciede2000([l1, a1, b1]: Lab, [l2, a2, b2]: Lab): number {
  const cBar = (Math.hypot(a1, b1) + Math.hypot(a2, b2)) / 2;
  const g = 0.5 * (1 - Math.sqrt(cBar ** 7 / (cBar ** 7 + 25 ** 7)));
  const a1p = a1 * (1 + g);
  const a2p = a2 * (1 + g);
  const c1p = Math.hypot(a1p, b1);
  const c2p = Math.hypot(a2p, b2);
  const mod = (h: number) => ((h % 360) + 360) % 360;
  const h1p = c1p ? mod(deg(Math.atan2(b1, a1p))) : 0;
  const h2p = c2p ? mod(deg(Math.atan2(b2, a2p))) : 0;
  const dLp = l2 - l1;
  const dCp = c2p - c1p;
  let dhp = 0;
  if (c1p * c2p !== 0) {
    if (Math.abs(h2p - h1p) <= 180) dhp = h2p - h1p;
    else dhp = h2p > h1p ? h2p - h1p - 360 : h2p - h1p + 360;
  }
  const dHp = 2 * Math.sqrt(c1p * c2p) * Math.sin(rad(dhp / 2));
  const lBar = (l1 + l2) / 2;
  const cBarP = (c1p + c2p) / 2;
  let hBar = h1p + h2p;
  if (c1p * c2p !== 0) {
    if (Math.abs(h1p - h2p) <= 180) hBar = (h1p + h2p) / 2;
    else hBar = h1p + h2p < 360 ? (h1p + h2p + 360) / 2 : (h1p + h2p - 360) / 2;
  }
  const t = 1 - 0.17 * Math.cos(rad(hBar - 30)) + 0.24 * Math.cos(rad(2 * hBar)) + 0.32 * Math.cos(rad(3 * hBar + 6)) - 0.2 * Math.cos(rad(4 * hBar - 63));
  const dTheta = 30 * Math.exp(-(((hBar - 275) / 25) ** 2));
  const rC = 2 * Math.sqrt(cBarP ** 7 / (cBarP ** 7 + 25 ** 7));
  const sL = 1 + (0.015 * (lBar - 50) ** 2) / Math.sqrt(20 + (lBar - 50) ** 2);
  const sC = 1 + 0.045 * cBarP;
  const sH = 1 + 0.015 * cBarP * t;
  const rT = -Math.sin(rad(2 * dTheta)) * rC;
  return Math.sqrt((dLp / sL) ** 2 + (dCp / sC) ** 2 + (dHp / sH) ** 2 + rT * (dCp / sC) * (dHp / sH));
}

const CVD: Record<CvdKind, number[][]> = {
  protan: [
    [0.152286, 1.052583, -0.204868],
    [0.114503, 0.786281, 0.099216],
    [-0.003882, -0.048116, 1.051998],
  ],
  deutan: [
    [0.367322, 0.860646, -0.227968],
    [0.280085, 0.672501, 0.047413],
    [-0.01182, 0.04294, 0.968881],
  ],
  tritan: [
    [1.255528, -0.076749, -0.178779],
    [-0.078411, 0.930809, 0.147602],
    [0.004733, 0.691367, 0.3039],
  ],
};

export function simulateCvd(hex: string, kind: CvdKind): string {
  const lin = rgb(hex).map(linear);
  return `#${CVD[kind].map((row) => Math.round(gamma(row.reduce((sum, m, i) => sum + m * lin[i], 0)) * 255).toString(16).padStart(2, '0')).join('').toUpperCase()}`;
}

export function colourDistance(a: string, b: string, kind?: CvdKind): number {
  const see = (c: string) => (kind ? simulateCvd(c, kind) : c);
  return ciede2000(srgbToLab(see(a)), srgbToLab(see(b)));
}

export function contrastRatio(a: string, b: string): number {
  const lum = (c: string) => {
    const [r, g, bl] = rgb(c).map(linear);
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

export type PaletteWarning =
  | { type: 'close'; first: number; second: number; vision: 'normal' | CvdKind; distance: number }
  | { type: 'contrast'; index: number; ratio: number };

/**
 * Neighbours (cyclic: the palette repeats along a line) closer than MIN_ADJACENT_DISTANCE in normal
 * vision or under any simulated deficiency (the worst one per pair), and colours with less than
 * MIN_CONTRAST against the outline. Indices are 0-based; invalid colours are skipped.
 */
export function paletteWarnings(colors: string[], outline: string): PaletteWarning[] {
  const warnings: PaletteWarning[] = [];
  const pairs = colors.length === 2 ? 1 : colors.length;
  for (let i = 0; i < pairs; i++) {
    const j = (i + 1) % colors.length;
    if (!HEX.test(colors[i]) || !HEX.test(colors[j])) continue;
    const worst = (['normal', 'protan', 'deutan', 'tritan'] as const)
      .map((vision) => ({ vision, distance: colourDistance(colors[i], colors[j], vision === 'normal' ? undefined : vision) }))
      .reduce((a, b) => (b.distance < a.distance ? b : a));
    if (worst.distance < MIN_ADJACENT_DISTANCE) warnings.push({ type: 'close', first: i, second: j, ...worst });
  }
  if (HEX.test(outline)) {
    colors.forEach((color, index) => {
      if (!HEX.test(color)) return;
      const ratio = contrastRatio(color, outline);
      if (ratio < MIN_CONTRAST) warnings.push({ type: 'contrast', index, ratio });
    });
  }
  return warnings;
}

export const normalHex = (value: string) => (HEX.test(value) ? value.toUpperCase() : value);

/** `x-widget: palette`: word colours with presets, reordering and colour-blindness warnings. */
export default function PaletteWidget({ id, labelId, value, onChange, error, disabled, root }: WidgetProps) {
  const { t } = useTranslation();
  const colors = Array.isArray(value) ? value.map(String) : [];
  const outline = typeof root.outlineColor === 'string' ? root.outlineColor : '#000000';
  const presets = useQuery({
    queryKey: keys.palettes(),
    queryFn: ({ signal }) => api.get<PalettePreset[]>('/style/palettes', undefined, signal),
    staleTime: Infinity,
  });
  const warnings = paletteWarnings(colors, outline);
  const set = (next: string[]) => onChange(next);
  const move = (from: number, to: number) => {
    const next = [...colors];
    [next[from], next[to]] = [next[to], next[from]];
    set(next);
  };
  const active = presets.data?.find((p) => p.colors.length === colors.length && p.colors.every((c, i) => c.toUpperCase() === colors[i]?.toUpperCase()));

  return (
    <div role="group" aria-labelledby={labelId} className={classes.long}>
      <Group gap="xs" mb="xs" wrap="wrap">
        <Menu position="bottom-start" withinPortal>
          <Menu.Target>
            <Button variant="default" size="xs" leftSection={<IconPalette size={14} />} rightSection={<IconChevronDown size={14} />} disabled={disabled} id={id}>
              {active ? t('style:palette.presetActive', { name: active.name }) : t('style:palette.presets')}
            </Button>
          </Menu.Target>
          <Menu.Dropdown maw="calc(100vw - 24px)">
            {presets.isPending && <Menu.Item disabled>{t('common:states.loading')}</Menu.Item>}
            {presets.isError && <Menu.Item disabled>{t('style:palette.presetsFailed')}</Menu.Item>}
            {presets.data?.map((preset) => (
              <Menu.Item key={preset.id} onClick={() => set([...preset.colors])} leftSection={<Swatches colors={preset.colors} />}>
                <Group gap={6} wrap="wrap">
                  <span>{preset.name}</span>
                  {preset.colorblindSafe && (
                    <Badge size="xs" radius="sm" variant="light" style={toneStyle('success')}>
                      {t('style:palette.colorblindSafe')}
                    </Badge>
                  )}
                </Group>
              </Menu.Item>
            ))}
          </Menu.Dropdown>
        </Menu>
        <Swatches colors={colors} large />
      </Group>
      <Stack gap={4}>
        {colors.map((color, i) => (
          <Group key={i} gap={6} wrap="nowrap" data-testid="palette-row">
            <Text size="sm" w={20} ta="right" c="var(--parlarr-text-secondary)" aria-hidden>
              {i + 1}
            </Text>
            <ColorInput
              w={150}
              size="sm"
              ff="monospace"
              format="hex"
              value={color}
              aria-label={t('style:palette.colour', { number: i + 1 })}
              onChange={(next) => set(colors.map((c, j) => (j === i ? normalHex(next) : c)))}
              disabled={disabled}
              withEyeDropper={false}
              popoverProps={{ withinPortal: true }}
            />
            <ActionIcon variant="subtle" color="gray" size={36} aria-label={t('style:palette.moveUp', { number: i + 1 })} onClick={() => move(i, i - 1)} disabled={disabled || i === 0}>
              <IconArrowUp size={16} />
            </ActionIcon>
            <ActionIcon variant="subtle" color="gray" size={36} aria-label={t('style:palette.moveDown', { number: i + 1 })} onClick={() => move(i, i + 1)} disabled={disabled || i === colors.length - 1}>
              <IconArrowDown size={16} />
            </ActionIcon>
            <ActionIcon
              variant="subtle"
              color="gray"
              size={36}
              aria-label={t('style:palette.remove', { number: i + 1 })}
              onClick={() => set(colors.filter((_, j) => j !== i))}
              disabled={disabled || colors.length <= MIN_COLOURS}
            >
              <IconTrash size={16} />
            </ActionIcon>
          </Group>
        ))}
      </Stack>
      {error && <Input.Error mt={6}>{error}</Input.Error>}
      <Button
        mt="xs"
        variant="default"
        size="xs"
        leftSection={<IconPlus size={14} />}
        onClick={() => set([...colors, colors[0] ?? '#FFFFFF'])}
        disabled={disabled || colors.length >= MAX_COLOURS}
      >
        {t('style:palette.add')}
      </Button>
      <div role="status" aria-live="polite" className={classes.help} data-testid="palette-check">
        {warnings.length === 0 ? (
          <Group gap={6} wrap="nowrap" c="var(--parlarr-success)" mt={6}>
            <IconChecks size={16} aria-hidden />
            <Text size="xs" c="var(--parlarr-text-secondary)">
              {t('style:palette.allDistinct')}
            </Text>
          </Group>
        ) : (
          <Stack gap={2} mt={6}>
            {warnings.map((w) => (
              <Group key={w.type === 'close' ? `c${w.first}` : `o${w.index}`} gap={6} wrap="nowrap" align="flex-start" data-testid="palette-warning">
                <IconAlertTriangle size={16} color="var(--parlarr-warning)" aria-hidden style={{ flex: 'none', marginTop: 1 }} />
                <Text size="xs" c="var(--parlarr-text)">
                  {w.type === 'close'
                    ? t(`style:palette.close.${w.vision}`, { first: w.first + 1, second: w.second + 1, distance: w.distance.toFixed(0) })
                    : t('style:palette.contrast', { number: w.index + 1, ratio: w.ratio.toFixed(1), minimum: MIN_CONTRAST })}
                </Text>
              </Group>
            ))}
          </Stack>
        )}
      </div>
    </div>
  );
}

/** A strip of colour chips (aria-hidden: the inputs carry the values). */
function Swatches({ colors, large = false }: { colors: readonly string[]; large?: boolean }) {
  return (
    <span aria-hidden style={{ display: 'inline-flex', borderRadius: 3, overflow: 'hidden', border: '1px solid var(--parlarr-border)', flexWrap: 'wrap' }}>
      {colors.map((color, i) => (
        <span key={i} style={{ width: large ? 18 : 10, height: large ? 18 : 14, background: HEX.test(color) ? color : 'transparent' }} />
      ))}
    </span>
  );
}
