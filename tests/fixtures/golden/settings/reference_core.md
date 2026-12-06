# Settings reference

## General (`general`, tab `general`)

| Setting | Type | Default | Description |
|---|---|---|---|
| `instanceName` | string | `"Parlarr"` | Name shown in the browser title. |
| `authMethod` | "forms", "basic" | `"forms"` | Forms shows a login page; Basic uses the browser's login prompt. |
| `authenticationRequired` | "enabled", "disabledForLocalAddresses" | `"enabled"` | Skip the web UI login for clients on the local network (RFC 1918, loopback, link-local and ULA addresses) that open Parlarr by IP address, localhost or an allowed host name. The API key is still required. Clients that arrive from a port forwarder (Docker Desktop's 192.168.65.0/24 or the container's default gateway) still log in: every client the forwarder passes on, even one from the internet, arrives from its address. See trusted port forwarders. |
| `sessionDays` | integer | `30` | How long a 'remember me' login lasts. |
| `trustedProxies` | list of string | `[]` | IP addresses or CIDR ranges of reverse proxies whose X-Forwarded-For and X-Forwarded-Host (or Forwarded) headers are trusted. Proxy headers from any other peer make the request non-local. A trusted proxy must send X-Forwarded-For (without it no client is local), and for the local-address bypass and first-run setup to work through it, it must set X-Forwarded-Host itself, overwriting any value the client sent (nginx: proxy_set_header X-Forwarded-Host $host;). |
| `trustedForwarders` | list of string | `[]` | IP addresses or CIDR ranges of port forwarders whose clients may use the local-address bypass: Docker Desktop's 192.168.65.0/24 or the container's default gateway (for example 172.17.0.1), which are refused otherwise. List one only when Parlarr's published port cannot be reached from outside your network. |
| `allowedHosts` | list of string | `[]` | Host names (without port) that may use the local-address login bypass and the first-run setup, in addition to IP addresses and localhost. Protects against DNS rebinding. |
| `corsAllowedOrigins` | list of string | `[]` | Exact origins allowed to call the API from a browser; empty turns CORS off. |
| `logLevel` | "debug", "info", "warning", "error" or null | `null` | Overrides PARLARR_LOG_LEVEL while the app runs; empty uses the variable. |
| `backupIntervalDays` | integer | `7` | Days between scheduled backups. |
| `backupRetentionDays` | integer | `28` | Scheduled backups older than this are deleted. |
| `updateCheck` | boolean | `true` | Check GitHub for new releases. |
| `anonymousUsage` | boolean | `true` | A daily anonymous ping shows the developer how many people use Parlarr and which versions to support. |

## UI (`ui`, tab `ui`)

| Setting | Type | Default | Description |
|---|---|---|---|
| `theme` | "dark", "light", "auto" | `"dark"` | Colour theme; auto follows the operating system. |
| `uiLanguage` | string | `"en"` | Language of the web interface. |
| `firstDayOfWeek` | "sunday", "monday" | `"monday"` | First day of the week in calendars. |
| `shortDateFormat` | "MMM D YYYY", "DD MMM YYYY", "MM/D/YYYY", "MM/DD/YYYY", "DD/MM/YYYY", "YYYY-MM-DD" | `"MMM D YYYY"` | Short date format. |
| `longDateFormat` | "dddd, MMMM D YYYY", "dddd, D MMMM YYYY" | `"dddd, MMMM D YYYY"` | Long date format. |
| `timeFormat` | "12h", "24h" | `"24h"` | Clock format. |
| `showRelativeDates` | boolean | `true` | Show 'today', 'yesterday' and similar instead of dates where possible. |
| `libraryView` | "poster", "table", "overview" | `"poster"` | Default view of the library pages. |
| `colorImpairedMode` | boolean | `false` | Add patterns and icons where the UI uses colour to show status. |
