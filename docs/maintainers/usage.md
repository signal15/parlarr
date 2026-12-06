# Usage collector

Parlarr counts how many installations are in use with an anonymous ping, once a day, on by
default. Users switch it off in Settings, General, **Send anonymous usage data**, or with
`PARLARR_ANONYMOUS_USAGE=false` (issue #97). This page is for maintainers: it covers the receiving
side, a small Cloudflare Worker at `https://usage.parlarr.app` whose code is in `usage/`
(issue #96).

## The ping

```
POST https://usage.parlarr.app/v1/ping
Content-Type: application/json        (body at most 1 KiB)

{"schema": 1, "installId": "<random UUIDv4>", "version": "0.1.0",
 "os": "linux", "arch": "amd64", "docker": true}
```

| Field | Rule |
|---|---|
| `schema` | the number `1` |
| `installId` | a random UUIDv4, created once per installation (stored in lower case) |
| `version` | starts with a digit, at most 32 characters of `0-9 A-Z a-z . + -` |
| `os` | `linux`, `darwin` or `windows`; any other string is stored as `other` |
| `arch` | `amd64` or `arm64`; any other string is stored as `other` |
| `docker` | `true` or `false` (`true` in the official container image) |

The body must have exactly these six keys. Answers: `204` stored, `400` invalid body, `413` body
larger than 1 KiB (checked before parsing, also for bodies without a length), `405` any method but
`POST`. The app ignores the answer and never retries in a loop.

## What is stored, and for how long

One SQLite table in one Durable Object, at most one row per installation and UTC day:

| Column | Value |
|---|---|
| `day` | the UTC date the ping arrived, `YYYY-MM-DD` |
| `install_id`, `version`, `os`, `arch`, `docker` | from the ping, as above |
| `country` | the two-letter country Cloudflare derives from the request (`request.cf.country`); `XX` when unknown |

A second ping from the same installation on the same day updates that day's row. The collector
never stores or logs IP addresses, user agents or any other request header, and the Worker keeps
no request log: Workers Logs are turned off (`observability.enabled: false` in
`usage/wrangler.jsonc`). `wrangler tail` would show live requests to whoever runs it; do not use
it on this Worker.

A cron trigger runs every day at 03:17 UTC and deletes the rows older than 13 months. Nothing
else is kept: there is no other table, backup or export.

## Reading the numbers

Open `https://usage.parlarr.app/stats` (an HTML page that works on a phone) or
`https://usage.parlarr.app/stats.json`. Both ask for HTTP Basic authentication: any user name, and
the password in the Worker secret `USAGE_STATS_PASSWORD`. The password is checked in constant time
and only ever sent in the `Authorization` header, never in a URL. Without the secret, or when it
is shorter than 20 characters, both pages answer `404`: failed logins are not limited per client
(the Worker never sees addresses), so only a long password resists guessing.

| Number | Meaning |
|---|---|
| Active installations, last day / 7 days / 30 days | distinct installations that pinged today (UTC) or on the 1, 7 or 30 days before it. A window of N days therefore spans N + 1 calendar days: the app pings every 24 hours with some random jitter, so an installation that runs all day always falls inside the 1-day window. |
| Installations per day (90 days) | installations that pinged on that UTC day (one row each) |
| New | of those, the installations seen that day for the first time in the 13 months kept |
| Breakdowns | the installations active in the last 30 days, each counted once with its latest ping: by version, by os/arch, by the `docker` flag and by country. Each breakdown adds up to the 30-day count. |

`/stats.json` has the same numbers: `activeInstalls` (`lastDay`, `last7Days`, `last30Days`),
`breakdowns` (`version`, `platform`, `docker`, `country`, each a list of `{key, count}`, largest
first) and `daily` (90 entries `{day, active, new}`, oldest first).

Read them with care: the ping is on by default but can be switched off, installations without
internet access never ping, and anyone can send pings, so the numbers are a floor and an estimate,
not an audit.

## Secrets and setup

Deployment is the `usage` job of `.github/workflows/release.yml`. It runs only on pushes to `main`
and `v*` tags, only when the repository variable `PUBLISH_ENABLED` is `true`, in the GitHub
environment `publish` (whose branch and tag rules are in [Releasing](releasing.md#1-the-publish-environment)),
with `permissions: contents: read`. It deploys with `cloudflare/wrangler-action` and the exact
wrangler version of `usage/pnpm-lock.yaml`. A main push and a tag push of the same commit both
deploy the same code; the second deploy changes nothing.

Secrets of the `publish` environment (Settings, Environments, `publish`, Environment secrets):

| Secret | Needed | What it is |
|---|---|---|
| `CLOUDFLARE_API_TOKEN` | yes | an API token created from the template "Edit Cloudflare Workers", plus Zone DNS Edit and Zone Single Redirect Edit, limited to the account and the `parlarr.app` zone |
| `CLOUDFLARE_ACCOUNT_ID` | yes | the Cloudflare account ID (dashboard, Workers & Pages, right-hand column) |
| `USAGE_STATS_PASSWORD` | no | the password of `/stats`, at least 20 characters (a shorter one turns the page off); generate a long random one, for example `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |

When `CLOUDFLARE_API_TOKEN` or `CLOUDFLARE_ACCOUNT_ID` is missing, the job prints a warning and
deploys nothing; it does not fail. When `USAGE_STATS_PASSWORD` is set, every deploy uploads it to
the Worker first. Removing it from the environment does not remove it from the Worker: to turn the
statistics off again, delete it there (Workers & Pages, `parlarr-usage`, Settings, Variables and
Secrets, or `pnpm --dir usage exec wrangler secret delete USAGE_STATS_PASSWORD`). To change the
password, change the environment secret and push to `main` again, or set it at once with
`wrangler secret put USAGE_STATS_PASSWORD`.

No other permission is needed. Storage is a SQLite-backed Durable Object, which is part of the
Worker itself: the first deploy creates it from the `exports` entry in `usage/wrangler.jsonc`, with
the Workers Scripts permission that the template already grants. There is no database to create,
no binding ID to copy and no D1 or Analytics Engine permission. The custom domain
`usage.parlarr.app` is created by the deploy too (the template's Workers Routes permission and the
zone's DNS Edit); there is no DNS record to add by hand.

Why a Durable Object: it is on the Workers Free plan, its SQL gives exact distinct counts and an
upsert per installation and day, and it needs nothing but the Worker. D1 would also work but needs
a database created beforehand and the D1 Edit permission. Workers Analytics Engine samples data
(no exact distinct counts) and keeps it for three months only.

## Free-plan limits

The account is on the Workers Free plan. These limits apply (daily ones reset at 00:00 UTC; past
a limit, further operations of that kind fail until the reset):

| Limit | Free plan | What uses it |
|---|---|---|
| Worker requests | 100,000 per day, for all Workers of the account | one per ping and per stats page view |
| Worker CPU time | 10 ms per request and per cron run | parsing a ping or rendering the page takes well under that |
| Durable Object requests | 100,000 per day | one per stored ping, stats view and cron run |
| Durable Object duration | 13,000 GB-s per day | a few milliseconds per request |
| SQLite rows written | 100,000 per day | about three per new row (the row and its two index entries) |
| SQLite rows read | 5 million per day | a stats view reads about 240 rows per installation that pings daily (every query searches the day index for the last 31 or 90 days, whatever the retention) |
| SQLite storage | 5 GB per account | about 200 bytes per row with its index entries; 13 months of 10,000 daily installations stay under 1 GB |
| Cron triggers | 5 per account | this Worker uses one |

In practice: pings stay within the free plan up to roughly 30,000 installations a day. The stats
page is the tighter limit: with 1,000 installations it can be opened about 20 times a day, with
10,000 about twice. If that is too few, the Workers Paid plan (USD 5 a month) includes 25 billion
rows read a month. When a limit is hit, pings fail for the rest of the UTC day; the app ignores
the failure, so that day's counts are low and nothing else breaks.

Anyone can send pings or guess the stats password, so someone could inflate the numbers or use up
the daily allowances. If that happens, a Cloudflare rate limiting rule (the free plan includes
one) limits requests per client at the edge, before the Worker runs, without the collector ever
seeing or storing addresses. Match all three paths in that one rule (the free plan's rules match
on the URI path only): `http.request.uri.path in {"/v1/ping" "/stats" "/stats.json"}`.

## Rollback and shutdown

- **Roll back a bad deploy**: Workers & Pages, `parlarr-usage`, Deployments, pick the previous
  version, Rollback. Or, from `usage/` with `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` in
  the environment: `pnpm exec wrangler deployments list`, then
  `pnpm exec wrangler rollback <version-id>`. The stored rows stay: they live in the Durable
  Object, not in the code version. Cloudflare refuses a rollback across a change of the Durable
  Object class (its `exports` entry), so never rename or remove `UsageStore`. Then fix the code
  and push again; the next deploy replaces the rollback.
- **Stop collecting for a while**: Workers & Pages, `parlarr-usage`, Settings, Domains & Routes,
  remove `usage.parlarr.app`. Pings then fail and the app ignores them. The next deploy adds the
  domain again, so also unset `CLOUDFLARE_API_TOKEN` (the job then skips) until you want it back.
- **Shut it down for good**: remove the `UsageStore` class and its binding from the code, set its
  `exports` entry to `{"type": "durable-object", "state": "deleted"}` and deploy once: that
  deletes the Durable Object and every stored row, permanently. Then
  `pnpm --dir usage exec wrangler delete` removes the Worker and its domain. Remove the Cloudflare
  secrets from the `publish` environment so the job skips from then on.

## Developing the collector

```sh
make usage-check                  # install, type check, tests, offline deploy dry run
pnpm --dir usage test             # the tests only
pnpm --dir usage dev              # local server (workerd) with a local Durable Object
```

`usage/test/worker.test.js` drives the Worker's `fetch` and `scheduled` handlers with
`node:sqlite` in place of the Durable Object storage (validation, one row per day, retention,
the statistics of a small fixture, authentication). `usage/test/runtime.test.js` runs the bundled
Worker in workerd through wrangler's test harness on a random local port. For `pnpm --dir usage
dev`, put `USAGE_STATS_PASSWORD=<any 20 or more characters>` in `usage/.dev.vars` (git ignores
it) to open the local `/stats`. CI runs the same checks in the `usage-test` job of `.github/workflows/usage.yml`.
