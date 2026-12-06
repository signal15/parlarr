/**
 * Generated artwork for mocked titles (D18: never real posters): a gradient derived from the title
 * plus the invented title as text, as SVG data URLs.
 */
function hue(title: string): number {
  let h = 0x811c9dc5;
  for (const ch of title) h = Math.imul(h ^ (ch.codePointAt(0) ?? 0), 0x01000193);
  return (h >>> 0) % 360;
}

const escape = (text: string) => text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function svg(title: string, width: number, height: number, fontSize: number): string {
  const h = hue(title);
  const body =
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">` +
    `<defs><linearGradient id="g" x1="0" y1="0" x2="0.4" y2="1">` +
    `<stop offset="0" stop-color="hsl(${h} 45% 38%)"/><stop offset="1" stop-color="hsl(${(h + 50) % 360} 55% 14%)"/>` +
    `</linearGradient></defs><rect width="100%" height="100%" fill="url(#g)"/>` +
    `<text x="8%" y="88%" fill="#fff" font-family="sans-serif" font-weight="700" font-size="${fontSize}">${escape(title)}</text></svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(body)}`;
}

/** 2:3 poster. */
export function posterDataUrl(title: string, width = 200): string {
  return svg(title, width, Math.round(width * 1.5), Math.round(width / 11));
}

/** 16:9 fanart. */
export function fanartDataUrl(title: string, width = 1280): string {
  return svg(title, width, Math.round((width * 9) / 16), Math.round(width / 24));
}
