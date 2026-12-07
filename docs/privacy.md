# Privacy

Last updated: 7 December 2026

## Who runs this

Snow Automation, LLC runs the website parlarr.app and the usage collector at usage.parlarr.app.
Questions about privacy go to [privacy@parlarr.app](mailto:privacy@parlarr.app).

## The website

The website, these docs included, is hosted on Cloudflare. It counts visits with Cloudflare Web
Analytics, without cookies, and loads nothing from other sites apart from the Web Analytics script.

## The app

Parlarr runs on your own server. Your media, audio and subtitles stay there unless you configure a
cloud transcription backend or a translation provider: the transcription backend then receives the
audio, and the translation provider receives the subtitle text and the title of the film or episode
from your library, for example "Invented Film (2021)" or "Invented Show S01E02". The translation
provider never receives file names, paths, audio or video; a file that is not in your library is
sent without a title.

### Daily usage ping

Parlarr sends one anonymous ping a day to usage.parlarr.app, which counts the installations in use
and the versions they run. It is on by default, and nothing is sent before you finish the first-run
setup. The ping contains these fields and nothing else:

| Field | Value |
|---|---|
| `schema` | version of the format, `1` |
| `installId` | a random installation ID, created once; it is never derived from your hardware, files or account |
| `version` | the Parlarr version |
| `os` | `linux`, `darwin` (macOS), `windows` or `other` |
| `arch` | `amd64`, `arm64` or `other` |
| `docker` | `true` in the official Docker image |

The collector, which also runs on Cloudflare, adds the day (UTC) and the two-letter country that
Cloudflare derives from the connection. It keeps at most one record per installation ID per day:
the day, the installation ID, version, os, arch, docker and the country. It stores no IP address
and no user agent, and it deletes records after 13 months.

To turn the ping off, switch off **Send anonymous usage data** in Settings → General, or set
`PARLARR_ANONYMOUS_USAGE=false` to keep it off whatever the setting says. The
[Anonymous usage data](guides/security.md#anonymous-usage-data) section of the Backups and
security guide has the details.

### Update check

Once a day Parlarr asks GitHub (`api.github.com`) for the latest Parlarr release. This is on by
default. The request names the Parlarr version in its user agent and carries nothing else about
your installation. GitHub sees the connection's IP address, as with any request. To turn it
off, switch off **Check for updates** in Settings → General.

## Changes

When this page changes, the date at the top changes too.
