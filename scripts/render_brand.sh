#!/usr/bin/env bash
# Regenerate every PNG and ICO export in assets/brand/ from the SVG masters.
# Needs rsvg-convert (librsvg) and python3 (standard library only). The output is deterministic
# for a given librsvg version. If the mark or the product name changed, run
# assets/brand/build_logo.py first (see assets/brand/README.md).
set -euo pipefail
cd "$(dirname "$0")/../assets/brand"
command -v rsvg-convert >/dev/null || { echo "render_brand.sh: rsvg-convert (librsvg) not found" >&2; exit 1; }

# The masters must stay self-contained: no scripts, event handlers, links, external references,
# raster images, DOCTYPE or entity declarations. An event handler is any on* attribute name, at the
# start of a line or after a non-name character, with optional whitespace before the '='.
if grep -nEi '<script|<image|<foreignObject|<use|<!DOCTYPE|<!ENTITY|href|url\(|@import|(^|[^[:alnum:]_:-])on[a-z]+[[:space:]]*=' ./*.svg; then
  echo "render_brand.sh: disallowed content in the SVG masters (see above)" >&2
  exit 1
fi

mkdir -p png
png() { rsvg-convert --width "$1" --height "$2" --output "png/$3" "$4"; }

# 16 and 32 px come from the simplified small variant; larger sizes from the full mark.
for s in 16 32; do png "$s" "$s" "parlarr-mark-$s.png" parlarr-mark-small.svg; done
for s in 48 64 128 180 192 256 512; do png "$s" "$s" "parlarr-mark-$s.png" parlarr-mark.svg; done
# Rounded app tile (transparent corners): PWA "any" icons (192, 512) and the Unraid icon (512).
for s in 192 512; do png "$s" "$s" "parlarr-icon-$s.png" parlarr-badge.svg; done
# Full-bleed square tile, which the platform masks: apple-touch-icon (180), PWA "maskable" (192, 512).
png 180 180 parlarr-icon-180.png parlarr-badge-square.svg
for s in 192 512; do png "$s" "$s" "parlarr-icon-maskable-$s.png" parlarr-badge-square.svg; done
# Lockups: light wordmark for dark backgrounds, dark wordmark for light backgrounds; 1x is 128 px tall.
for bg in dark light; do
  src=parlarr-logo.svg
  [ "$bg" = light ] && src=parlarr-logo-light.svg
  rsvg-convert --height 128 --keep-aspect-ratio --output "png/parlarr-logo-$bg.png" "$src"
  rsvg-convert --height 256 --keep-aspect-ratio --output "png/parlarr-logo-$bg@2x.png" "$src"
done

# favicon.ico: PNG-compressed 16, 32 and 48 px entries (supported by every current browser).
"${PYTHON:-python3}" - png/parlarr-mark-16.png png/parlarr-mark-32.png png/parlarr-mark-48.png >favicon.ico <<'PY'
import struct
import sys

images = [open(path, "rb").read() for path in sys.argv[1:]]
header = struct.pack("<HHH", 0, 1, len(images))
offset = len(header) + 16 * len(images)
entries = b""
for data in images:
    width, height = struct.unpack(">II", data[16:24])  # PNG IHDR
    entries += struct.pack("<BBBBHHII", width % 256, height % 256, 0, 0, 1, 32, len(data), offset)
    offset += len(data)
sys.stdout.buffer.write(header + entries + b"".join(images))
PY
echo "render_brand.sh: exports written to assets/brand/png and assets/brand/favicon.ico"
