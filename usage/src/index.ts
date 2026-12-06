// Parlarr anonymous usage collector (issue #96; app side #97; docs/maintainers/usage.md).
//
// POST /v1/ping              one anonymous ping per installation and day (the ping contract)
// GET  /stats, /stats.json   statistics for the maintainer, HTTP Basic auth (USAGE_STATS_PASSWORD)
// cron                       deletes rows older than 13 months
//
// Nothing about the caller is logged or stored: no IP address, user agent or other header. The
// only request-derived value kept is the two-letter country Cloudflare puts in request.cf.
//
// The runtime treats every value export of this entry module as a handler, so only the default
// handler and the Durable Object class are exported (test/runtime.test.js catches a stray export).
import { DurableObject } from "cloudflare:workers";
import { renderPage } from "./page.ts";

export interface Env {
  USAGE: DurableObjectNamespace<UsageStore>;
  USAGE_STATS_PASSWORD?: string;
}

export interface Ping {
  day: string; // UTC date, YYYY-MM-DD
  installId: string;
  version: string;
  os: string;
  arch: string;
  docker: boolean;
  country: string;
}

export interface Count {
  key: string;
  count: number;
}

export interface Stats {
  today: string;
  // Distinct installations seen today (UTC) or on the last 1, 7 or 30 days before it.
  activeInstalls: { lastDay: number; last7Days: number; last30Days: number };
  // Installations active in the last 30 days, each counted once with its latest ping.
  breakdowns: { version: Count[]; platform: Count[]; docker: Count[]; country: Count[] };
  // The last 90 days, oldest first: installations seen that day, and how many were seen for the
  // first time (within the 13 months kept).
  daily: { day: string; active: number; new: number }[];
}

const MAX_BODY_BYTES = 1024;
const KEYS = ["arch", "docker", "installId", "os", "schema", "version"]; // sorted
const UUID_V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const VERSION = /^[0-9][0-9A-Za-z.+-]{0,31}$/;
const OS = new Set(["linux", "darwin", "windows"]);
const ARCH = new Set(["amd64", "arm64"]);
const COUNTRY = /^[A-Z][A-Z0-9]$/;
const NO_STORE = { "cache-control": "no-store" };
// A shorter USAGE_STATS_PASSWORD counts as unset: failed logins are not rate-limited per client
// (the Worker never looks at addresses), so only a long password resists guessing.
const MIN_PASSWORD_LENGTH = 20;

const SCHEMA = `
CREATE TABLE IF NOT EXISTS pings (
  day TEXT NOT NULL,
  install_id TEXT NOT NULL,
  version TEXT NOT NULL,
  os TEXT NOT NULL,
  arch TEXT NOT NULL,
  docker INTEGER NOT NULL,
  country TEXT NOT NULL,
  PRIMARY KEY (install_id, day)
);
CREATE INDEX IF NOT EXISTS pings_by_day ON pings (day, install_id);
`;

export class UsageStore extends DurableObject<Env> {
  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    ctx.storage.sql.exec(SCHEMA);
  }

  // At most one row per installation and UTC day; a second ping that day updates it.
  record(p: Ping): void {
    this.ctx.storage.sql.exec(
      `INSERT INTO pings (day, install_id, version, os, arch, docker, country)
       VALUES (?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT (install_id, day) DO UPDATE SET version = excluded.version, os = excluded.os,
         arch = excluded.arch, docker = excluded.docker, country = excluded.country`,
      p.day, p.installId, p.version, p.os, p.arch, p.docker ? 1 : 0, p.country,
    );
  }

  // Every query searches the day index for the last 31 or 90 days instead of scanning the table,
  // so a view reads about 240 rows per installation that pings daily (31 + 31 for the first two
  // queries, 90 days plus one first-seen lookup each for the series), whatever the retention.
  stats(today: string): Stats {
    const sql = this.ctx.storage.sql;
    const active = sql
      .exec<{ d1: number; d7: number; d30: number }>(
        `SELECT COUNT(DISTINCT CASE WHEN day >= ? THEN install_id END) AS d1,
                COUNT(DISTINCT CASE WHEN day >= ? THEN install_id END) AS d7,
                COUNT(DISTINCT install_id) AS d30
         FROM pings WHERE day >= ?`,
        shiftDay(today, -1), shiftDay(today, -7), shiftDay(today, -30),
      )
      .one();
    // SQLite takes the bare columns from the row that holds MAX(day): the latest ping. Without
    // INDEXED BY, SQLite walks the primary key for GROUP BY install_id and reads all 13 months.
    const latest = sql
      .exec<{ version: string; os: string; arch: string; docker: number; country: string }>(
        `SELECT version, os, arch, docker, country, MAX(day) AS day
         FROM pings INDEXED BY pings_by_day WHERE day >= ? GROUP BY install_id`,
        shiftDay(today, -30),
      )
      .toArray();
    const first = shiftDay(today, -89);
    const byDay = new Map(
      sql
        .exec<{ day: string; active: number; fresh: number }>(
          `SELECT day, COUNT(*) AS active,
                  SUM(NOT EXISTS (SELECT 1 FROM pings q
                                  WHERE q.install_id = p.install_id AND q.day < p.day)) AS fresh
           FROM pings p WHERE day >= ? GROUP BY day`,
          first,
        )
        .toArray()
        .map((r) => [r.day, r]),
    );
    const daily = Array.from({ length: 90 }, (_, i) => {
      const day = shiftDay(first, i);
      const row = byDay.get(day);
      return { day, active: row?.active ?? 0, new: row?.fresh ?? 0 };
    });
    return {
      today,
      activeInstalls: { lastDay: active.d1, last7Days: active.d7, last30Days: active.d30 },
      breakdowns: {
        version: tally(latest.map((r) => r.version)),
        platform: tally(latest.map((r) => `${r.os}/${r.arch}`)),
        docker: tally(latest.map((r) => (r.docker ? "yes" : "no"))),
        country: tally(latest.map((r) => r.country)),
      },
      daily,
    };
  }

  // Deletes the rows older than 13 months (the cron trigger runs this daily).
  prune(today: string): void {
    this.ctx.storage.sql.exec("DELETE FROM pings WHERE day < date(?, '-13 months')", today);
  }
}

export default {
  async fetch(request, env): Promise<Response> {
    const { pathname } = new URL(request.url);
    if (pathname === "/v1/ping") return ping(request, env);
    if (pathname === "/stats" || pathname === "/stats.json") {
      return stats(request, env, pathname === "/stats.json");
    }
    return empty(404);
  },

  async scheduled(controller, env): Promise<void> {
    await store(env).prune(utcDay(new Date(controller.scheduledTime)));
  },
} satisfies ExportedHandler<Env>;

async function ping(request: Request, env: Env): Promise<Response> {
  if (request.method !== "POST") return empty(405, { allow: "POST" });
  const text = await readCapped(request);
  if (text === null) return empty(413);
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    return empty(400);
  }
  const fields = parsePing(body);
  if (!fields) return empty(400);
  const cf = request.cf as { country?: unknown } | undefined;
  const country = typeof cf?.country === "string" && COUNTRY.test(cf.country) ? cf.country : "XX";
  await store(env).record({ ...fields, day: utcDay(new Date()), country });
  return empty(204);
}

async function stats(request: Request, env: Env, json: boolean): Promise<Response> {
  const password = env.USAGE_STATS_PASSWORD;
  if (!password || password.length < MIN_PASSWORD_LENGTH) return empty(404);
  if (request.method !== "GET") return empty(405, { allow: "GET" });
  if (!(await authorized(request.headers.get("authorization"), password))) {
    return new Response("Authentication required\n", {
      status: 401,
      headers: { "www-authenticate": 'Basic realm="Parlarr usage", charset="UTF-8"', ...NO_STORE },
    });
  }
  const result = await store(env).stats(utcDay(new Date()));
  if (json) return Response.json(result, { headers: NO_STORE });
  return new Response(renderPage(result), {
    headers: {
      "content-type": "text/html; charset=utf-8",
      "content-security-policy":
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
      "referrer-policy": "no-referrer",
      "x-content-type-options": "nosniff",
      ...NO_STORE,
    },
  });
}

// The ping contract: exactly these six keys, schema 1, a UUIDv4, a short version string, os and
// arch mapped to the allowed values or "other", and a boolean docker flag.
function parsePing(body: unknown): Omit<Ping, "day" | "country"> | null {
  if (typeof body !== "object" || body === null || Array.isArray(body)) return null;
  const b = body as Record<string, unknown>;
  if (Object.keys(b).sort().join() !== KEYS.join()) return null;
  const { schema, installId, version, os, arch, docker } = b;
  if (schema !== 1 || typeof docker !== "boolean") return null;
  if (typeof installId !== "string" || !UUID_V4.test(installId.toLowerCase())) return null;
  if (typeof version !== "string" || !VERSION.test(version)) return null;
  if (typeof os !== "string" || typeof arch !== "string") return null;
  return {
    installId: installId.toLowerCase(),
    version,
    os: OS.has(os) ? os : "other",
    arch: ARCH.has(arch) ? arch : "other",
    docker,
  };
}

// Reads at most MAX_BODY_BYTES (null when the body is larger), checking the declared length
// first and counting the bytes actually received, so a chunked body cannot exceed the cap either.
async function readCapped(request: Request): Promise<string | null> {
  if (Number(request.headers.get("content-length") ?? 0) > MAX_BODY_BYTES) return null;
  if (!request.body) return "";
  const reader = request.body.getReader();
  const bytes = new Uint8Array(MAX_BODY_BYTES);
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    if (size + value.byteLength > MAX_BODY_BYTES) {
      await reader.cancel();
      return null;
    }
    bytes.set(value, size);
    size += value.byteLength;
  }
  // Invalid UTF-8 becomes U+FFFD, which no valid ping contains.
  return new TextDecoder().decode(bytes.subarray(0, size));
}

// HTTP Basic: any user name; the password is compared in constant time (SHA-256 digests of equal
// length, compared without an early exit).
async function authorized(header: string | null, password: string): Promise<boolean> {
  const match = /^Basic +([A-Za-z0-9+/]+={0,2}) *$/i.exec(header ?? "");
  if (!match) return false;
  let credentials: string;
  try {
    credentials = new TextDecoder().decode(Uint8Array.from(atob(match[1]), (c) => c.charCodeAt(0)));
  } catch {
    return false;
  }
  const colon = credentials.indexOf(":");
  if (colon < 0) return false;
  const [given, expected] = await Promise.all([
    sha256(credentials.slice(colon + 1)),
    sha256(password),
  ]);
  let diff = 0;
  for (let i = 0; i < given.length; i++) diff |= given[i] ^ expected[i];
  return diff === 0;
}

async function sha256(text: string): Promise<Uint8Array> {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
}

function store(env: Env): DurableObjectStub<UsageStore> {
  return env.USAGE.get(env.USAGE.idFromName("usage"));
}

function empty(status: number, headers: Record<string, string> = {}): Response {
  return new Response(null, { status, headers });
}

function utcDay(date: Date): string {
  return date.toISOString().slice(0, 10);
}

function shiftDay(day: string, days: number): string {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + days);
  return utcDay(date);
}

// Most frequent first, then by key.
function tally(keys: string[]): Count[] {
  const counts = new Map<string, number>();
  for (const key of keys) counts.set(key, (counts.get(key) ?? 0) + 1);
  return [...counts]
    .map(([key, count]) => ({ key, count }))
    .sort((a, b) => b.count - a.count || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
}
