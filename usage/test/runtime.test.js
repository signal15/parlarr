// The collector in the real Workers runtime (workerd through wrangler's test harness, locally and
// offline): the Durable Object's SQLite storage, the RPC calls and the cron handler, driven over
// HTTP on a random local port.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createTestHarness } from "wrangler";

const PASSWORD = "runtime-test-password";
const auth = { authorization: `Basic ${btoa(`maintainer:${PASSWORD}`)}` };
let harness;

// Miniflare would fetch request.cf data from workers.cloudflare.com; its built-in fallback (country
// US) keeps the test offline and deterministic. Wrangler sends no telemetry either.
process.env.CLOUDFLARE_CF_FETCH_ENABLED = "false";
process.env.WRANGLER_SEND_METRICS = "false";

before(async () => {
  harness = createTestHarness({
    root: new URL("..", import.meta.url).pathname,
    workers: [{ configPath: "wrangler.jsonc", secrets: { USAGE_STATS_PASSWORD: PASSWORD } }],
  });
  await harness.listen();
});

after(() => harness?.close());

function ping(body) {
  return harness.fetch("/v1/ping", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

test("pings, statistics and the retention run work in workerd", async () => {
  const today = new Date().toISOString().slice(0, 10);
  const installId = crypto.randomUUID();
  const body = { schema: 1, installId, version: "0.1.0", os: "linux", arch: "arm64", docker: true };
  assert.equal((await ping(body)).status, 204);
  assert.equal((await ping({ ...body, version: "0.2.0" })).status, 204);
  assert.equal((await ping({ ...body, schema: 2 })).status, 400);
  assert.equal((await harness.fetch("/v1/ping")).status, 405);

  assert.equal((await harness.fetch("/stats.json")).status, 401);
  const s = await (await harness.fetch("/stats.json", { headers: auth })).json();
  assert.equal(s.today, today);
  assert.deepEqual(s.activeInstalls, { lastDay: 1, last7Days: 1, last30Days: 1 });
  assert.deepEqual(s.breakdowns.version, [{ key: "0.2.0", count: 1 }]);
  assert.deepEqual(s.daily.at(-1), { day: today, active: 1, new: 1 });
  assert.deepEqual(s.breakdowns.country, [{ key: "US", count: 1 }]);

  const html = await (await harness.fetch("/stats", { headers: auth })).text();
  assert.match(html, /Last day<b>1<\/b>/);

  // One row for the two pings, with exactly the contract's columns.
  const worker = harness.getWorker("parlarr-usage");
  const sql = await worker.getDurableObjectStorage("USAGE", { name: "usage" });
  const rows = await sql.exec("SELECT * FROM pings");
  assert.equal(rows.length, 1);
  assert.deepEqual(Object.keys(rows[0]), ["day", "install_id", "version", "os", "arch", "docker", "country"]);
  assert.deepEqual(rows[0], {
    day: today, install_id: installId, version: "0.2.0", os: "linux", arch: "arm64", docker: 1, country: "US",
  });

  // The cron run deletes a row older than 13 months and keeps today's.
  await sql.exec("INSERT INTO pings VALUES ('2020-01-01', ?, '0.0.1', 'linux', 'amd64', 0, 'DE')", crypto.randomUUID());
  const run = await worker.scheduled({ cron: "17 3 * * *" });
  assert.equal(run.outcome, "ok");
  assert.deepEqual((await sql.exec("SELECT day FROM pings")).map((r) => r.day), [today]);
});
