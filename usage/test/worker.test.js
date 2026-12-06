// Tests of the usage collector through its HTTP and cron entry points (node --test, no extra
// dependencies). The Durable Object's SQL storage is played by node:sqlite, which runs the same
// SQLite statements; `cloudflare:workers` resolves to a minimal DurableObject base class.
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { DatabaseSync } from "node:sqlite";
import { beforeEach, describe, test } from "node:test";

registerHooks({
  resolve(specifier, context, next) {
    if (specifier !== "cloudflare:workers") return next(specifier, context);
    const source = "export class DurableObject { constructor(ctx, env) { this.ctx = ctx; this.env = env; } }";
    return { url: `data:text/javascript,${encodeURIComponent(source)}`, shortCircuit: true };
  },
});
const { default: worker, UsageStore } = await import("../src/index.ts");
const MAX_BODY_BYTES = 1024;

const PASSWORD = "correct horse battery staple";
const ID = "0f8fad5b-d9cb-469f-a165-70867728950e";
const ID2 = "7c9e6679-7425-40de-944b-e07fc1f90ae7";
const GOOD = { schema: 1, installId: ID, version: "0.1.0", os: "linux", arch: "amd64", docker: true };

// SqlStorage stand-in: exec(query, ...bindings) returning a cursor with toArray() and one().
// Every SELECT is recorded with its bindings so tests can check its query plan.
let selects;
function sqlStorage(db) {
  return {
    exec(query, ...bindings) {
      if (/^\s*SELECT/i.test(query)) selects.push({ query, bindings });
      const multiple = query.trim().replace(/;$/, "").includes(";");
      const rows = multiple ? (db.exec(query), []) : db.prepare(query).all(...bindings);
      return {
        toArray: () => rows,
        one() {
          assert.equal(rows.length, 1, "one() needs exactly one row");
          return rows[0];
        },
      };
    },
  };
}

let db;
let env;

function setup(password) {
  db = new DatabaseSync(":memory:");
  selects = [];
  env = { USAGE_STATS_PASSWORD: password };
  const store = new UsageStore({ storage: { sql: sqlStorage(db) } }, env);
  env.USAGE = { idFromName: (name) => name, get: () => store };
}

function at(t, iso) {
  t.mock.timers.enable({ apis: ["Date"], now: new Date(iso) });
}

function ping(body, { country = "DE", headers = {} } = {}) {
  const request = new Request("https://usage.parlarr.app/v1/ping", {
    method: "POST",
    headers: { "content-type": "application/json", ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
  Object.defineProperty(request, "cf", { value: country === null ? undefined : { country } });
  return worker.fetch(request, env);
}

function rows() {
  return db.prepare("SELECT * FROM pings ORDER BY install_id, day").all().map((r) => ({ ...r }));
}

function basic(user, password) {
  return `Basic ${Buffer.from(`${user}:${password}`, "utf8").toString("base64")}`;
}

function get(path, authorization, method = "GET") {
  const headers = authorization ? { authorization } : {};
  return worker.fetch(new Request(`https://usage.parlarr.app${path}`, { method, headers }), env);
}

beforeEach(() => setup(PASSWORD));

describe("POST /v1/ping", () => {
  test("a valid ping is stored with the UTC day and the Cloudflare country", async (t) => {
    at(t, "2026-12-03T23:59:30Z");
    const res = await ping({ ...GOOD, installId: ID.toUpperCase() });
    assert.equal(res.status, 204);
    assert.equal(await res.text(), "");
    assert.deepEqual(rows(), [
      { day: "2026-12-03", install_id: ID, version: "0.1.0", os: "linux", arch: "amd64", docker: 1, country: "DE" },
    ]);
  });

  test("unknown os and arch values are stored as other", async () => {
    assert.equal((await ping({ ...GOOD, os: "freebsd", arch: "riscv64", docker: false })).status, 204);
    assert.deepEqual([rows()[0].os, rows()[0].arch, rows()[0].docker], ["other", "other", 0]);
  });

  test("every allowed os and arch value is kept", async () => {
    for (const [i, [os, arch]] of [["darwin", "arm64"], ["windows", "amd64"], ["other", "other"]].entries()) {
      const installId = `${i}0000000-0000-4000-8000-000000000000`;
      assert.equal((await ping({ ...GOOD, installId, os, arch })).status, 204);
    }
    assert.deepEqual(rows().map((r) => `${r.os}/${r.arch}`), ["darwin/arm64", "windows/amd64", "other/other"]);
  });

  test("a missing or malformed country is stored as XX", async () => {
    await ping(GOOD, { country: null });
    await ping({ ...GOOD, installId: ID2 }, { country: "<script>" });
    assert.deepEqual(rows().map((r) => r.country), ["XX", "XX"]);
  });

  const bad = {
    "not JSON": "{schema: 1}",
    "empty body": "",
    "JSON null": "null",
    "an array": JSON.stringify([GOOD]),
    "a missing key": JSON.stringify({ ...GOOD, docker: undefined }),
    "an extra key": JSON.stringify({ ...GOOD, hostname: "media-server" }),
    "schema 2": JSON.stringify({ ...GOOD, schema: 2 }),
    "schema as a string": JSON.stringify({ ...GOOD, schema: "1" }),
    "a UUIDv1 install ID": JSON.stringify({ ...GOOD, installId: "c232ab00-9414-11ec-b3c8-9f6bdeced846" }),
    "a non-UUID install ID": JSON.stringify({ ...GOOD, installId: "my-server" }),
    "a numeric install ID": JSON.stringify({ ...GOOD, installId: 42 }),
    "an empty version": JSON.stringify({ ...GOOD, version: "" }),
    "a version over 32 characters": JSON.stringify({ ...GOOD, version: `1.${"0".repeat(31)}` }),
    "a version with markup": JSON.stringify({ ...GOOD, version: "1.0<b>" }),
    "a version that does not start with a digit": JSON.stringify({ ...GOOD, version: "v1.0.0" }),
    "a numeric os": JSON.stringify({ ...GOOD, os: 1 }),
    "a null arch": JSON.stringify({ ...GOOD, arch: null }),
    "docker as a string": JSON.stringify({ ...GOOD, docker: "true" }),
    "docker as a number": JSON.stringify({ ...GOOD, docker: 1 }),
  };
  for (const [name, body] of Object.entries(bad)) {
    test(`400 for ${name}, and nothing is stored`, async () => {
      assert.equal((await ping(body)).status, 400);
      assert.deepEqual(rows(), []);
    });
  }

  test("a body of exactly 1 KiB is accepted", async () => {
    const json = JSON.stringify(GOOD);
    const body = json + " ".repeat(MAX_BODY_BYTES - json.length);
    assert.equal(new TextEncoder().encode(body).length, 1024);
    assert.equal((await ping(body)).status, 204);
  });

  test("413 when the body is larger than 1 KiB", async () => {
    const json = JSON.stringify(GOOD);
    assert.equal((await ping(json + " ".repeat(MAX_BODY_BYTES + 1 - json.length))).status, 413);
    assert.deepEqual(rows(), []);
  });

  test("413 from the declared length, before the body is read", async () => {
    const res = await ping(JSON.stringify(GOOD), { headers: { "content-length": "4096" } });
    assert.equal(res.status, 413);
  });

  test("413 for a chunked body without a length that grows past 1 KiB", async () => {
    let sent = 0;
    const body = new ReadableStream({
      pull(controller) {
        sent += 256;
        controller.enqueue(new TextEncoder().encode(" ".repeat(256)));
        if (sent > 64 * 1024) controller.close();
      },
    });
    const request = new Request("https://usage.parlarr.app/v1/ping", { method: "POST", body, duplex: "half" });
    assert.equal(request.headers.get("content-length"), null);
    assert.equal((await worker.fetch(request, env)).status, 413);
    assert.ok(sent < 4096, `read ${sent} bytes; reading must stop after the cap`);
  });

  test("405 with Allow: POST for other methods", async () => {
    for (const method of ["GET", "PUT", "DELETE"]) {
      const res = await get("/v1/ping", null, method);
      assert.equal(res.status, 405);
      assert.equal(res.headers.get("allow"), "POST");
    }
  });

  test("never stores IP addresses, user agents or other request headers", async () => {
    const headers = {
      "cf-connecting-ip": "203.0.113.7",
      "x-forwarded-for": "203.0.113.7",
      "x-real-ip": "203.0.113.7",
      "user-agent": "Parlarr/0.1.0 (secret-host)",
      referer: "https://secret-host.example/",
    };
    assert.equal((await ping(GOOD, { headers })).status, 204);
    const columns = db.prepare("SELECT name FROM pragma_table_info('pings') ORDER BY cid").all().map((c) => c.name);
    assert.deepEqual(columns, ["day", "install_id", "version", "os", "arch", "docker", "country"]);
    const stored = JSON.stringify(rows());
    for (const value of ["203.0.113", "secret-host", "Parlarr/"]) assert.ok(!stored.includes(value), value);
  });

  test("other paths answer 404", async () => {
    for (const path of ["/", "/v1", "/v1/ping/", "/v2/ping", "/stats/"]) {
      assert.equal((await get(path)).status, 404, path);
    }
  });
});

describe("one row per installation per UTC day", () => {
  test("a second ping on the same day updates the row instead of adding one", async (t) => {
    at(t, "2026-12-03T00:00:01Z");
    await ping(GOOD, { country: "DE" });
    t.mock.timers.setTime(Date.parse("2026-12-03T23:59:59Z"));
    await ping({ ...GOOD, version: "0.2.0", docker: false }, { country: "AT" });
    assert.deepEqual(rows(), [
      { day: "2026-12-03", install_id: ID, version: "0.2.0", os: "linux", arch: "amd64", docker: 0, country: "AT" },
    ]);
  });

  test("the next UTC day and another installation each get their own row", async (t) => {
    at(t, "2026-12-03T23:59:59Z");
    await ping(GOOD);
    await ping({ ...GOOD, installId: ID2 });
    t.mock.timers.setTime(Date.parse("2026-12-04T00:00:00Z"));
    await ping(GOOD);
    assert.deepEqual(rows().map((r) => `${r.install_id.slice(0, 4)} ${r.day}`), [
      "0f8f 2026-12-03",
      "0f8f 2026-12-04",
      "7c9e 2026-12-03",
    ]);
  });
});

function insert(installId, day, version = "0.1.0", os = "linux", arch = "amd64", docker = 1, country = "DE") {
  db.prepare("INSERT INTO pings VALUES (?, ?, ?, ?, ?, ?, ?)").run(day, installId, version, os, arch, docker, country);
}

describe("retention", () => {
  test("the cron trigger deletes rows older than 13 months and keeps the rest", async () => {
    for (const day of ["2025-06-01", "2025-11-02", "2025-11-03", "2026-06-01", "2026-12-03"]) insert(ID, day);
    await worker.scheduled({ scheduledTime: Date.parse("2026-12-03T03:17:00Z"), cron: "17 3 * * *" }, env, {});
    assert.deepEqual(rows().map((r) => r.day), ["2025-11-03", "2026-06-01", "2026-12-03"]);
  });
});

describe("statistics", () => {
  const A = "aaaaaaaa-0000-4000-8000-000000000000";
  const B = "bbbbbbbb-0000-4000-8000-000000000000";
  const C = "cccccccc-0000-4000-8000-000000000000";
  const D = "dddddddd-0000-4000-8000-000000000000";
  const E = "eeeeeeee-0000-4000-8000-000000000000";
  const F = "ffffffff-0000-4000-8000-000000000000";

  // Today is 2026-12-03. The 90-day series starts on 2026-09-05.
  function fixture() {
    insert(A, "2026-12-03", "0.2.0", "linux", "amd64", 1, "DE");
    insert(A, "2026-12-01", "0.1.0", "linux", "amd64", 1, "DE");
    insert(A, "2026-09-01", "0.1.0", "linux", "amd64", 1, "DE"); // first seen before the series
    insert(B, "2026-12-02", "0.1.0", "darwin", "arm64", 0, "US");
    insert(C, "2026-11-28", "0.1.0", "windows", "amd64", 0, "FR");
    insert(C, "2026-11-20", "0.1.0", "windows", "amd64", 0, "FR");
    insert(D, "2026-11-10", "0.1.0", "linux", "arm64", 1, "DE");
    insert(F, "2026-10-15", "0.1.0", "other", "other", 0, "XX");
    insert(E, "2025-06-01", "0.0.9", "linux", "amd64", 1, "GB"); // outside every window
  }

  test("GET /stats.json returns the numbers of the fixture", async (t) => {
    at(t, "2026-12-03T12:00:00Z");
    fixture();
    const res = await get("/stats.json", basic("maintainer", PASSWORD));
    assert.equal(res.status, 200);
    assert.equal(res.headers.get("cache-control"), "no-store");
    const s = await res.json();
    assert.equal(s.today, "2026-12-03");
    assert.deepEqual(s.activeInstalls, { lastDay: 2, last7Days: 3, last30Days: 4 });
    assert.deepEqual(s.breakdowns, {
      version: [{ key: "0.1.0", count: 3 }, { key: "0.2.0", count: 1 }],
      platform: [
        { key: "darwin/arm64", count: 1 },
        { key: "linux/amd64", count: 1 },
        { key: "linux/arm64", count: 1 },
        { key: "windows/amd64", count: 1 },
      ],
      docker: [{ key: "no", count: 2 }, { key: "yes", count: 2 }],
      country: [{ key: "DE", count: 2 }, { key: "FR", count: 1 }, { key: "US", count: 1 }],
    });
    assert.equal(s.daily.length, 90);
    assert.equal(s.daily[0].day, "2026-09-05");
    assert.equal(s.daily[89].day, "2026-12-03");
    const nonZero = s.daily.filter((d) => d.active || d.new).map((d) => `${d.day} ${d.active} ${d.new}`);
    assert.deepEqual(nonZero, [
      "2026-10-15 1 1",
      "2026-11-10 1 1",
      "2026-11-20 1 1",
      "2026-11-28 1 0",
      "2026-12-01 1 0",
      "2026-12-02 1 1",
      "2026-12-03 1 0",
    ]);
  });

  // A scan would read all 13 months of rows on every view and use up the free plan's daily
  // row-read allowance; each query must search the day index instead.
  test("every statistics query searches the day index instead of scanning the table", async (t) => {
    at(t, "2026-12-03T12:00:00Z");
    fixture();
    assert.equal((await get("/stats.json", basic("maintainer", PASSWORD))).status, 200);
    assert.equal(selects.length, 3);
    for (const { query, bindings } of selects) {
      const plan = db.prepare(`EXPLAIN QUERY PLAN ${query}`).all(...bindings).map((r) => r.detail);
      const message = `${query}\n${plan.join("\n")}`;
      assert.ok(plan.some((d) => d.includes("pings_by_day")), message);
      assert.ok(!plan.some((d) => d.startsWith("SCAN ")), message);
    }
  });

  test("statistics of an empty store are zeros", async (t) => {
    at(t, "2026-12-03T12:00:00Z");
    const s = await (await get("/stats.json", basic("", PASSWORD))).json();
    assert.deepEqual(s.activeInstalls, { lastDay: 0, last7Days: 0, last30Days: 0 });
    assert.deepEqual(s.breakdowns, { version: [], platform: [], docker: [], country: [] });
    assert.ok(s.daily.every((d) => d.active === 0 && d.new === 0));
  });

  test("GET /stats renders the same numbers as an HTML page", async (t) => {
    at(t, "2026-12-03T12:00:00Z");
    fixture();
    const res = await get("/stats", basic("maintainer", PASSWORD));
    assert.equal(res.status, 200);
    assert.equal(res.headers.get("content-type"), "text/html; charset=utf-8");
    assert.match(res.headers.get("content-security-policy"), /default-src 'none'/);
    const html = await res.text();
    assert.match(html, /<meta name="viewport" content="width=device-width, initial-scale=1">/);
    assert.match(html, /Last day<b>2<\/b>/);
    assert.match(html, /Last 7 days<b>3<\/b>/);
    assert.match(html, /Last 30 days<b>4<\/b>/);
    assert.match(html, /4 new installations in these 90 days/);
    assert.match(html, /<td>windows\/amd64<\/td><td class="n">1<\/td><td class="n">25%<\/td>/);
    assert.match(html, /<title>2026-12-02: 1 installations, 1 new<\/title>/);
    assert.doesNotMatch(html, /<script/i);
  });

  test("stored text is escaped in the HTML page", async (t) => {
    at(t, "2026-12-03T12:00:00Z");
    insert(A, "2026-12-03", "<img src=x onerror=alert(1)>");
    const html = await (await get("/stats", basic("maintainer", PASSWORD))).text();
    assert.ok(!html.includes("<img"));
    assert.ok(html.includes("&#60;img src=x onerror=alert(1)&#62;"));
  });
});

describe("statistics authentication", () => {
  for (const path of ["/stats", "/stats.json"]) {
    test(`${path}: 401 with a Basic challenge when credentials are missing`, async () => {
      const res = await get(path);
      assert.equal(res.status, 401);
      assert.equal(res.headers.get("www-authenticate"), 'Basic realm="Parlarr usage", charset="UTF-8"');
      assert.equal(res.headers.get("cache-control"), "no-store");
    });

    test(`${path}: 401 for a wrong password`, async () => {
      for (const password of ["wrong", `${PASSWORD} `, PASSWORD.slice(1), ""]) {
        assert.equal((await get(path, basic("maintainer", password))).status, 401, password);
      }
    });

    test(`${path}: 401 for malformed credentials`, async () => {
      const malformed = [
        `Bearer ${PASSWORD}`,
        "Basic",
        "Basic !!!not-base64!!!",
        `Basic ${Buffer.from(PASSWORD).toString("base64")}`, // no user:password separator
      ];
      for (const header of malformed) assert.equal((await get(path, header)).status, 401, header);
    });

    test(`${path}: a password in the URL is never accepted`, async () => {
      const query = `?password=${encodeURIComponent(PASSWORD)}&apikey=${encodeURIComponent(PASSWORD)}`;
      assert.equal((await get(`${path}${query}`)).status, 401);
    });

    test(`${path}: 200 for the right password with any user name`, async () => {
      for (const user of ["maintainer", "", "anything"]) {
        assert.equal((await get(path, basic(user, PASSWORD))).status, 200, user);
      }
    });

    test(`${path}: 404 when USAGE_STATS_PASSWORD is unset, even with credentials`, async () => {
      for (const password of [undefined, ""]) {
        setup(password);
        assert.equal((await get(path)).status, 404);
        assert.equal((await get(path, basic("maintainer", ""))).status, 404);
        assert.equal((await get(path, basic("maintainer", PASSWORD))).status, 404);
      }
    });

    test(`${path}: a USAGE_STATS_PASSWORD shorter than 20 characters counts as unset`, async () => {
      for (const password of ["short", "x".repeat(19)]) {
        setup(password);
        assert.equal((await get(path)).status, 404, password);
        assert.equal((await get(path, basic("maintainer", password))).status, 404, password);
      }
      setup("x".repeat(20));
      assert.equal((await get(path, basic("maintainer", "x".repeat(20)))).status, 200);
    });

    test(`${path}: 405 for other methods`, async () => {
      const res = await get(path, basic("maintainer", PASSWORD), "POST");
      assert.equal(res.status, 405);
      assert.equal(res.headers.get("allow"), "GET");
    });
  }

  test("a non-ASCII password works (browsers send UTF-8)", async () => {
    const password = "pässwörd-ünïcode-länger";
    setup(password);
    assert.equal((await get("/stats.json", basic("maintainer", password))).status, 200);
    const ascii = "passwoerd-unicode-laenger";
    assert.equal((await get("/stats.json", basic("maintainer", ascii))).status, 401);
  });

  test("a password may contain colons (the first colon ends the user name, RFC 7617)", async () => {
    const password = "colons:in:the:password:too";
    setup(password);
    assert.equal((await get("/stats.json", basic("maintainer", password))).status, 200);
  });
});
