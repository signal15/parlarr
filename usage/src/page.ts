// The /stats page: one self-contained HTML document (no scripts, inline CSS), readable on a phone.
import type { Count, Stats } from "./index.ts";

export function renderPage(s: Stats): string {
  const a = s.activeInstalls;
  const newTotal = s.daily.reduce((sum, d) => sum + d.new, 0);
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Parlarr usage</title>
<style>
:root { color-scheme: light dark; --ink: #1d2433; --muted: #5b6475; --line: #d9dee7; --bar: #3d63c9; --bg: #fff; }
@media (prefers-color-scheme: dark) {
  :root { --ink: #e6e9ef; --muted: #a3abba; --line: #343b49; --bar: #7d9be8; --bg: #161a22; }
}
body { margin: 0 auto; max-width: 52rem; padding: 1rem; font: 16px/1.45 system-ui, sans-serif; color: var(--ink); background: var(--bg); }
h1 { font-size: 1.4rem; margin: 0 0 .25rem; }
h2 { font-size: 1.1rem; margin: 1.75rem 0 .5rem; }
p, caption, .note { color: var(--muted); }
.tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: .5rem; }
.tile { border: 1px solid var(--line); border-radius: .5rem; padding: .6rem .75rem; }
.tile b { display: block; font-size: 1.6rem; font-variant-numeric: tabular-nums; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr)); gap: 0 1.5rem; align-items: start; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
caption { text-align: left; padding: .25rem 0; }
th, td { text-align: left; padding: .3rem .25rem; border-bottom: 1px solid var(--line); }
td.n, th.n { text-align: right; width: 4.5rem; }
svg { width: 100%; height: 10rem; display: block; }
svg .bar { fill: var(--bar); }
svg .hit { fill: transparent; }
svg g:hover .bar { opacity: .7; }
.axis { display: flex; justify-content: space-between; color: var(--muted); font-size: .8rem; }
details { margin-top: .75rem; }
</style>
</head>
<body>
<h1>Parlarr usage</h1>
<p>Anonymous daily pings. Days are UTC; today is ${esc(s.today)}.</p>
<h2>Active installations</h2>
<div class="tiles">
<div class="tile">Last day<b>${a.lastDay}</b></div>
<div class="tile">Last 7 days<b>${a.last7Days}</b></div>
<div class="tile">Last 30 days<b>${a.last30Days}</b></div>
</div>
<p class="note">Distinct installations that pinged today or on the 1, 7 or 30 days before it.</p>
<h2>Installations per day, last 90 days</h2>
${chart(s.daily)}
<p class="note">${newTotal} new installations in these 90 days.</p>
<details>
<summary>Table: installations and new installations per day</summary>
<table>
<thead><tr><th>Day</th><th class="n">Installations</th><th class="n">New</th></tr></thead>
<tbody>
${s.daily
  .toReversed()
  .map((d) => `<tr><td>${esc(d.day)}</td><td class="n">${d.active}</td><td class="n">${d.new}</td></tr>`)
  .join("\n")}
</tbody>
</table>
</details>
<h2>Installations active in the last 30 days</h2>
<div class="grid">
${breakdown("Version", s.breakdowns.version)}
${breakdown("OS / arch", s.breakdowns.platform)}
${breakdown("Official Docker image", s.breakdowns.docker)}
${breakdown("Country", s.breakdowns.country)}
</div>
<p class="note">Each installation is counted once, with its latest ping. JSON: <a href="stats.json">stats.json</a>.</p>
</body>
</html>
`;
}

// Bars of installations per day; each column carries a native tooltip and a full-height hit area.
// The labels are HTML below the chart, so they keep their size when the chart scales down.
function chart(daily: Stats["daily"]): string {
  const width = 450;
  const plot = 160;
  const max = Math.max(1, ...daily.map((d) => d.active));
  const step = width / daily.length;
  const columns = daily
    .map((d, i) => {
      const h = Math.round((d.active / max) * plot);
      const x = (i * step).toFixed(2);
      return `<g><title>${esc(d.day)}: ${d.active} installations, ${d.new} new</title><rect class="hit" x="${x}" y="0" width="${step.toFixed(2)}" height="${plot}"/><rect class="bar" x="${x}" y="${plot - h}" width="${(step - 1).toFixed(2)}" height="${h}" rx="1"/></g>`;
    })
    .join("");
  const first = esc(daily[0]?.day ?? "");
  const last = esc(daily.at(-1)?.day ?? "");
  return `<svg viewBox="0 0 ${width} ${plot + 1}" preserveAspectRatio="none" role="img" aria-label="Installations per day from ${first} to ${last}; the peak is ${max}">
${columns}<line x1="0" y1="${plot + 0.5}" x2="${width}" y2="${plot + 0.5}" stroke="currentColor" stroke-opacity=".3"/>
</svg>
<div class="axis"><span>${first}</span><span>peak ${max}</span><span>${last}</span></div>`;
}

function breakdown(title: string, rows: Count[]): string {
  const total = rows.reduce((sum, r) => sum + r.count, 0);
  const body = rows.length
    ? rows
        .map(
          (r) =>
            `<tr><td>${esc(r.key)}</td><td class="n">${r.count}</td><td class="n">${Math.round((r.count / total) * 100)}%</td></tr>`,
        )
        .join("\n")
    : `<tr><td colspan="3">No data yet</td></tr>`;
  return `<table><caption>${esc(title)}</caption><tbody>\n${body}\n</tbody></table>`;
}

function esc(text: string): string {
  return text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}
