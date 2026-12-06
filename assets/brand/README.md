# Parlarr brand assets

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="png/parlarr-logo-dark@2x.png">
  <img alt="Parlarr" src="png/parlarr-logo-light@2x.png" width="502">
</picture>

## Concept

The mark is a fish whose body is a speech bubble. The lower lobe of the tail runs straight off the
flat belly into a sharp point, which is also the pointer of the bubble. A V-shaped mouth at the
snout shows that the fish is speaking (*parler*). Inside the body are Parlarr's three subtitle
lines:

1. three word pills in colours of the default subtitle palette (the source words),
2. a thinner row in the same colours (the word-for-word gloss), and
3. a shorter white bar (the natural translation).

The eye is a hole, so it always shows the background. The mark contains no letters, so it does not
depend on the product name. It is an original drawing. It does not use or imitate the Sonarr,
Radarr, Bazarr, Jellyfin or Plex logos, or any other artwork.

## Files

| File | What it is |
|------|------------|
| `parlarr-mark.svg` | Master. Full-colour square mark (512 × 512 grid). Use it from 48 px up. |
| `parlarr-mark-small.svg` | Master. 16 and 32 px variant: one pill row and the white bar, a larger eye, rows on the 1 px grid at 16 px. |
| `parlarr-mark-mono.svg` | Master. One-colour silhouette with the eye as a hole (mask-icon, Safari pinned tab, single-colour print). |
| `parlarr-badge.svg` | Generated. The mark on a rounded navy square with transparent corners, for app tiles that are shown as they are. |
| `parlarr-badge-square.svg` | Generated. Full-bleed navy square (no rounded corners) with a smaller fish inside the maskable safe zone, for tiles that the platform masks. |
| `parlarr-logo.svg` | Generated. Horizontal lockup with a light wordmark, for dark backgrounds (the default UI theme). |
| `parlarr-logo-light.svg` | Generated. The same lockup with a dark wordmark, for light backgrounds. |
| `png/parlarr-mark-{16,32}.png` | Rendered from `parlarr-mark-small.svg`. |
| `png/parlarr-mark-{48,64,128,180,192,256,512}.png` | Rendered from `parlarr-mark.svg`, transparent background. |
| `png/parlarr-icon-{192,512}.png` | Rendered from `parlarr-badge.svg`: PWA icons with purpose `any` (192, 512) and the Unraid template icon (512). |
| `png/parlarr-icon-180.png` | Rendered from `parlarr-badge-square.svg`: apple-touch-icon. |
| `png/parlarr-icon-maskable-{192,512}.png` | Rendered from `parlarr-badge-square.svg`: PWA icons with purpose `maskable`. |
| `png/parlarr-logo-dark.png`, `png/parlarr-logo-dark@2x.png` | Lockup for dark backgrounds, 128 and 256 px tall, transparent. |
| `png/parlarr-logo-light.png`, `png/parlarr-logo-light@2x.png` | Lockup for light backgrounds, 128 and 256 px tall, transparent. |
| `favicon.ico` | 16, 32 and 48 px PNG entries (16 and 32 from the small variant). |
| `build_logo.py` | Builds both badges and both lockups from `parlarr-mark.svg` and the font. |

Where each file goes:

| Use | File |
|-----|------|
| Browser tab | `favicon.ico`, plus `parlarr-mark-small.svg` as `<link rel="icon" type="image/svg+xml">` |
| iOS home screen | `png/parlarr-icon-180.png` (`apple-touch-icon`). It is full-bleed with no transparency: iOS fills transparent pixels with black and applies its own corner mask. |
| PWA manifest | `png/parlarr-icon-192.png` and `png/parlarr-icon-512.png` with `"purpose": "any"`; `png/parlarr-icon-maskable-192.png` and `png/parlarr-icon-maskable-512.png` with `"purpose": "maskable"` (separate entries; do not use `"any maskable"`) |
| Safari pinned tab | `parlarr-mark-mono.svg` as `mask-icon` with `color="#1E7FCB"` |
| App header | `parlarr-logo.svg` (dark theme), `parlarr-logo-light.svg` (light theme) |
| GitHub README | `<picture>` with `png/parlarr-logo-dark@2x.png` and `png/parlarr-logo-light@2x.png`, as at the top of this file |
| Unraid template `<Icon>` | `png/parlarr-icon-512.png` |

## Colours

| Role | Hex | Notes |
|------|-----|-------|
| Body ("ocean") | `#1E7FCB` | Contrast 4.3:1 on the dark UI `#14161A` and 4.0:1 on the light UI `#F6F7F9`, so one mark works on both themes. |
| Word 1 / gloss 1 | `#00B1F9` | Sky blue, default subtitle palette colour 3. |
| Word 2 / gloss 2 | `#D78205` | Amber, default subtitle palette colour 2. |
| Word 3 / gloss 3 | `#55FF00` | Lime, default subtitle palette colour 8. |
| Translation bar | `#FFFFFF` | The translation line is white in the subtitles too. |
| Wordmark on dark | `#F6F7F9` | |
| Wordmark on light | `#14161A` | |
| Badge background | `#141D3A` | Navy. The body has 3.9:1 contrast on it. |

The three pill colours come from the default subtitle palette, listed under `palette` in
[the configuration reference](../../docs/reference/configuration.md). They were chosen by measuring
all 336 ordered triples of its eight colours, in normal vision and under protanopia,
deuteranopia and tritanopia (Machado 2009 simulation at full severity, with the colour functions of
`parlarr.renderer.style`). For each triple, three worst cases were taken over the four kinds of
vision: the smallest CIEDE2000 distance between pills 1 and 2, 2 and 3, and 1 and 3; the smallest
CIEDE2000 distance between a pill and the body, the badge navy or the white translation bar; and
the smallest WCAG contrast between a pill and the same three colours. Each worst case was divided
by the best value that any triple reaches, and the smallest of the three quotients ranks the
triple. The best three:

| Rank | Pills 1 / 2 / 3 | Pill to pill (ΔE00) | Pill to body, navy or bar (ΔE00) | Pill to body, navy or bar (contrast) |
|------|-----------------|---------------------|----------------------------------|--------------------------------------|
| 1 | Sky blue / Amber / Lime | 15.7 (tritan, Sky blue and Lime) | 14.6 (protan, Sky blue on the body) | 1.09:1 (protan, Amber on the body) |
| 2 | Sky blue / Vermilion / Lime | 14.9 (deutan, Vermilion and Lime) | 14.6 (protan, Sky blue on the body) | 1.06:1 (protan, Vermilion on the body) |
| 3 | Sky blue / Green / Lime | 13.1 (tritan, Sky blue and Green) | 13.5 (tritan, Green on the body) | 1.26:1 (tritan, Green on the body) |

The numbers do not depend on the order of the pills, because all three pairs are measured. Amber
goes in the middle: the row alternates cool, warm, cool, and the closest pair (Sky blue and Lime)
is kept apart, so neighbouring pills are at least 16.0 apart (Amber and Lime under
deuteranopia). Sky blue, the colour closest to the body, gets the widest pill. In normal vision
the pills are at least 51.7 apart, at least 16.7 from the body, 54.9 from the navy and 31.3 from
the bar.

The default palette keeps its colours at about the same lightness so that each one reads inside a
black outline, so most of them have a contrast of only about 1.4:1 on the body, and no triple
does better than 1.26:1 in the worst case. The pills therefore stand out from the body by hue and
saturation rather than lightness. They also differ in width and sit in a fixed row above the white
bar, so the mark does not rely on colour alone. Hot pink was rejected because it almost
disappears into the body under protanopia (distance 1.6); Periwinkle and Violet reach only 7.9
there.

All fills are flat: no gradients, shadows or filters.

## Clear space and minimum size

- **Clear space:** keep at least *x* free on every side, where *x* is the eye diameter (80 units on
  the 512 grid, which is 1/6.4 of the mark's canvas and about 23 % of the lockup's height). Measure from
  the artwork, not from the edge of the file.
- **Mark:** at least 16 px on screen or 6 mm in print. From 16 to 47 px use the small variant
  (`parlarr-mark-small.svg` or the 16 and 32 px PNGs); from 48 px up use the full mark.
- **Lockup:** at least 32 px tall on screen or 10 mm in print. Below that, use the mark alone.

## Do and don't

Do:

- Use the files in this folder as they are.
- Use `parlarr-logo.svg` on dark backgrounds and `parlarr-logo-light.svg` on light backgrounds.
- Use the small variant at favicon sizes, the badges for square tiles and the mono mark where only
  one colour is possible.
- Place the full-colour mark on plain backgrounds that are clearly lighter or darker than `#1E7FCB`.

Don't:

- Recolour the body or the pills, or swap the order of the pill colours. The mono mark is the only
  file meant to be recoloured (one colour for the whole mark).
- Fill the eye. It is a hole.
- Add gradients, outlines, shadows or glows.
- Stretch, skew, rotate or mirror the mark. The fish faces right.
- Re-set the wordmark in another font or as live text, change its spacing, or move it to the left
  of the fish.
- Put the mark on mid-blue backgrounds or busy images, where the body loses its edge.

## Wordmark font

The wordmark is "Parlarr" in **Geist Bold**, converted to outlined paths, so no font is needed to
display the logo.

- Font: Geist, version 1.9.2, by the Geist Project Authors (Vercel).
- Source: <https://github.com/vercel/geist-font>, release asset
  <https://github.com/vercel/geist-font/releases/download/v1.9.2/geist-font-v1.9.2.zip>
  (SHA-256 `15f066d58dcb99fb10014a49913009fdaf41e464cfb8851a44b44e593c95d3d8`), file
  `geist-font/Geist/ttf/Geist-Bold.ttf`.
- Licence: SIL Open Font License 1.1 (<https://openfontlicense.org>). The OFL lets you use the font
  to make artwork such as a logo; the outlined logo is not a copy of the font software. The font
  file itself is not stored in this repository.

## Licence

The Parlarr logo and every file in this folder are licensed under **AGPL-3.0-or-later**, the same
licence as the rest of the repository.

## How to regenerate

Every PNG and the ICO are rendered from the SVG masters with `rsvg-convert` (librsvg). The output
is deterministic for a given librsvg version:

```sh
scripts/render_brand.sh
```

The script also refuses to run if any SVG master contains a script, an event handler, a link, an
external reference, an embedded raster image, or a DOCTYPE or entity declaration.

The badges and the lockups are generated from `parlarr-mark.svg`. After you change the mark, or to
rename the product, rebuild them first. `build_logo.py` downloads the pinned Geist release and
checks its SHA-256, or you can pass a local copy with `--font`:

```sh
uv run --no-project --with fonttools==4.69.1 python assets/brand/build_logo.py --name Parlarr
scripts/render_brand.sh
```

The mark contains no text, so a rename changes only the wordmark. The `<title>` of the three
hand-made masters also contains the name.
