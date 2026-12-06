# Security policy

## Supported versions

Security fixes go into the newest release. Parlarr is young and moves fast, so please update to
the latest image (`ghcr.io/signal15/parlarr:latest`) before reporting.

## Reporting a vulnerability

Please do **not** open a public issue. Report it privately through GitHub: on the repository
page, open **Security → Report a vulnerability**. Include what an attacker can do, the steps to
reproduce it (a request, a configuration, a small script) and the version you tested.

You can expect an acknowledgement within 7 days and a first assessment within 14 days. When the
problem is confirmed, the fix is prepared in a private fork, released, and then published as a
GitHub security advisory that credits you, unless you prefer to stay anonymous.

## Scope

Parlarr is a self-hosted application for a home network, often reachable through a reverse proxy.
Reports about these are especially welcome:

- bypassing authentication (the API key, the login, the local-address bypass, the first-run
  setup), or reading the API key without it;
- reading or writing files outside the configured library roots, or touching files Parlarr did
  not create;
- server-side request forgery through connection URLs, webhooks or redirects;
- secrets (API keys, passwords, tokens) appearing in logs, API answers or the interface;
- cross-site attacks against a logged-in browser (CSRF, DNS rebinding, XSS);
- denial of service through small requests (unbounded uploads, archives, subtitle files).

Out of scope: problems that need an administrator's API key or password; a reverse proxy that
passes the client's `X-Forwarded-Host` (or `Forwarded: host=`) through, or that does not send
`X-Forwarded-For` (the README's reverse proxy section says the proxy must overwrite the host
header and must send `X-Forwarded-For`; appending to a client's `X-Forwarded-For` is supported,
because Parlarr takes the rightmost address that is not a trusted proxy); turning off authentication for local addresses behind a port
forwarder that the documentation warns about; findings in third-party services Parlarr connects
to.

## How Parlarr protects you

The design is in `docs/design/01-architecture.md` (section 12, security model). In short: every
API route needs the API key; the web interface needs a login; secrets are write-only through the
API and redacted in logs; the database and backups are readable by Parlarr's user only (backups
contain your secrets by design); outbound requests are checked against link-local and cloud
metadata addresses; every incoming path must lie inside a library root; subprocesses never use a
shell.
