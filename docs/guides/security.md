# Backups and security

<!-- The text below is the "backups" section of README.md (pymdownx.snippets). -->

--8<-- "README.md:backups"

## Anonymous usage data

Parlarr sends one anonymous ping a day so that its developer can see how many people use Parlarr
and which versions to support. It is on by default and easy to turn off.

**What is sent.** A `POST` to `https://usage.parlarr.app/v1/ping` with this JSON body and nothing
else:

```json
{"schema": 1, "installId": "0b8f2c4e-3a51-4f7d-9c2e-6d1a7e5b9f30", "version": "0.1.0", "os": "linux", "arch": "amd64", "docker": true}
```

| Field | Value |
|---|---|
| `schema` | version of this format, `1` |
| `installId` | a random UUID created before the first ping and kept in the database; it is never derived from your hardware, paths or account. A restored backup keeps it. |
| `version` | the Parlarr version |
| `os` | `linux`, `darwin` (macOS), `windows` or `other` |
| `arch` | `amd64`, `arm64` or `other` |
| `docker` | `true` in the official Docker image |

Parlarr never sends media, titles, file paths, settings, host names or account data with it. Your
audio and subtitle text go only to the transcription and translation services you configure.

**How often.** Nothing is sent before you finish the first-run setup, whose last step shows the
switch and this list. The first ping goes out about five minutes after you finish it, then every
24 hours plus a random delay of up to an hour, and at most one accepted ping per UTC day. A failed ping is logged at debug
level and waits for the next run; it is never retried in a loop. The task is listed in System →
Tasks as "Send anonymous usage data".

**What the collector keeps.** At most one record per installation ID per UTC day: the day, the
installation ID, version, os, arch, docker, and the two-letter country that Cloudflare derives
from the connection. It never stores IP addresses or user agents, and it deletes records older
than 13 months.

**Turning it off.** Switch off **Send anonymous usage data** in Settings → General (group
Privacy) or in the last step of the first-run setup. To keep it off whatever the setting says,
set `PARLARR_ANONYMOUS_USAGE=false` in the container's environment; Settings then shows the switch
off and locked. While it is off, and until the setup is finished, Parlarr makes no request and creates no
installation ID.
`PARLARR_USAGE_URL` sends the ping to another address instead, which is meant for testing.

The [privacy page](../privacy.md) says who runs the collector and what it keeps.
