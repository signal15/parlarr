<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/brand/png/parlarr-logo-dark@2x.png">
  <img alt="Parlarr" src="assets/brand/png/parlarr-logo-light@2x.png" width="320">
</picture>

**Colour-coded language-learning subtitles for your Sonarr and Radarr library.**

Parlarr is a self-hosted, *arr-style web app. It watches your films and series, and for the
language you are learning it writes an `.ass` subtitle file next to each video. Every line of
dialogue shows the original words in colour, a word-for-word gloss in your own language in the
same colours, and a natural translation. You see what each word means while you watch.

Any language to any language: Parlarr does not restrict language pairs. The language you are
learning and your own language can be any two of the languages Parlarr knows, which include every
language Sonarr and Radarr list, so Japanese glossed in German works just like French glossed in
English. When Parlarr transcribes the audio, the spoken language must be one your transcription
model handles, and the quality of the gloss and the translation depends on the AI model you
choose.

> Language-learning apps and courses are expensive. I built Parlarr to help me understand the
> spoken language and speak it myself, and it has helped me more than any other app I've tried.

**Website:** [parlarr.app](https://parlarr.app) · **Documentation:**
[parlarr.app/docs](https://parlarr.app/docs/) · **Donate:**
[PayPal](https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ)

![Parlarr's movie library](docs/screenshots/library-movies.png)

## What watching with Parlarr looks like

Three real scenes, each with the subtitles Parlarr wrote for it: a short film in Spanish, a TV
debate in French and a short film in Hindi. Here they are glossed in English; yours are glossed
in your own language. Tap or click a scene to see it full size.

[![A young woman with dark hair and a fringe leans towards the camera in a dim room lit in red. Parlarr’s subtitle shows the Spanish line “¿Vos querés que yo vaya o no?” with each word in its own colour, the English gloss “you want that I go or not” under the words in the same colours, and the translation “Do you want me to come or not?”](website/img/frames/es-1280.jpg)](website/img/frames/es-1920.webp)

**Spanish**, glossed in English. From *Pasión Oriental* (2017) by Santiago Korovsky,
[CC BY 3.0](https://creativecommons.org/licenses/by/3.0/),
[source page](https://commons.wikimedia.org/wiki/File:Pasi%C3%B3n_Oriental.webm). Subtitles
added by Parlarr.

[![A presenter in a dark suit and a striped tie speaks in a television studio, a city skyline behind him. Parlarr’s subtitle shows the French line “Et tout à l'heure, nous allons revenir évidemment là-dessus” with each word in its own colour, the English gloss “and all at the hour we go come back obviously on that” under the words in the same colours, and the translation “And of course we'll come back to that later”.](website/img/frames/fr-1280.jpg)](website/img/frames/fr-1920.webp)

**French**, glossed in English. From *Washington Forum: La crise politique au Togo, marquée par
des manifestations de l’opposition et des contre-manifestations du parti au pouvoir* (2017) by
Voice of America (VOA Afrique),
[public domain](https://commons.wikimedia.org/wiki/Template:PD-USGov-VOA),
[source page](https://commons.wikimedia.org/wiki/File:Washington_Forum-_La_crise_politique_au_Togo,_marqu%C3%A9e_par_des_manifestations_de_l%E2%80%99opposition_et_des_contre-manifestations_du_parti_au_pouvoir.webm).
Subtitles added by Parlarr.

[![A smiling man in a checked jacket sits at a desk and gestures with one hand. Parlarr’s subtitle shows the Hindi line “हमारी नेहा भी उन में से एक है” with each word in its own colour, the romanisation “hamārī Nehā bhī un meṃ se ek hai” and the English gloss “our Neha also them in from one is” under the words in the same colours, and the translation “Our Neha is one of them too.”](website/img/frames/hi-1280.jpg)](website/img/frames/hi-1920.webp)

**Hindi**, glossed in English, with a romanisation in Latin letters. From *The College Fees*
(2018) by Deepak Ramteke, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
[source page](https://archive.org/details/TheCollegeFeesShortFilm). Subtitles added by Parlarr.

## What it does

For every cue Parlarr writes three lines (four with transliteration):

1. **The original line**, each word in its own colour.
2. **A transliteration** in Latin letters, only for scripts that need one (Russian, Arabic,
   Japanese, Hindi and others; optional per language).
3. **A word-for-word gloss** in your language, smaller and in italics. Each gloss word has the
   colour of the word it translates, so "C'est" → "it is" and "ne … pas" → "not" stay readable.
4. **A natural translation** in white.

Two layouts are available, globally or per title. **Inline** centres each line and lets the
colours carry the alignment:

![Inline layout: an invented French line with its gloss and translation](docs/examples/example-inline.png)

**Column**, the layout of the scenes above, places each gloss directly under its word, measured
with the real font:

![Column layout: the same line with each gloss under its word](docs/examples/example-column.png)

Both frames were rendered by Parlarr's own renderer and libass from an invented line of dialogue
([`scripts/render_examples.py`](scripts/render_examples.py)); the generated `.ass` files are next
to them in [`docs/examples/`](docs/examples/).

Where does the text come from? Parlarr picks the best source for each title, in an order you
choose: a text subtitle track inside the video, a subtitle file next to it, a subtitle Bazarr
downloaded, Whisper speech recognition of the audio, or OCR of image subtitles. **Hybrid** mode
combines Whisper's timing with the subtitle text. It needs a text subtitle in the language you
learn: inside the video, next to it, or from Bazarr. If there is only an image subtitle or a
subtitle in another language, Parlarr uses the next source in your order, usually Whisper alone,
and the job says why. A quality gate rejects tracks that only cover part of the film (forced
tracks, partial tracks). A language model (Claude, an OpenAI-compatible
API or a local Ollama) then writes the gloss and the translation, fixes obvious typos in the source
and records what it changed.

## Features

<!-- --8<-- [start:features] -->

- **Learning subtitles**: colour-coded source line, aligned word-for-word gloss, natural
  translation and an optional transliteration line; inline or column layout, or both files.
- **Every source**: embedded text tracks, sidecar files, Bazarr, Whisper transcription, optional
  OCR of PGS/VobSub tracks, and Hybrid mode. Forced and partial tracks are detected and skipped.
- **Library**: syncs with Sonarr and Radarr, flags titles in the languages you learn, recommends
  what to generate next and can queue it automatically with rules.
- **Costs under control**: an estimate before every job, a cost ledger, and per-job, daily and
  monthly budgets that pause the queue.
- **Review editor**: fix a cue's text, gloss or alignment and re-render without paying for
  another translation.
- **Style editor with live preview**: a colour-blind-safe palette that stays vivid on bright
  scenes, fonts per script, sizes, outline, backing box and embedded fonts.
- **Right-to-left and complex scripts**: Arabic and Hebrew lines read right to left in both
  layouts; Indic scripts are shaped correctly.
- **Integrations**: Sonarr and Radarr webhooks, Bazarr post-processing, Jellyfin, Emby and Plex
  library refresh, and notifications (webhook, Discord, Telegram, ntfy, Gotify, e-mail, Apprise).
- **Safe with your files**: writes next to the video, records every file it writes and never
  overwrites or deletes a file it did not create.
- **Familiar interface**: the Sonarr/Radarr layout in a dark or light theme, API key, forms or
  Basic login, backups, logs, health checks and an update check.
- **One container**: `linux/amd64` and `linux/arm64`, SQLite by default or PostgreSQL.
<!-- --8<-- [end:features] -->

| | |
|---|---|
| ![Title page with generated subtitles](docs/screenshots/title-movie.png) | ![Cue review editor](docs/screenshots/review.png) |
| ![Output style settings with the live preview](docs/screenshots/settings-output-style.png) | ![Activity queue](docs/screenshots/activity-queue.png) |

The screenshots come from the demo instance with invented titles and dialogue
([`scripts/screenshots.ts`](scripts/screenshots.ts)).

## Quick start

<!-- --8<-- [start:quick-start] -->

You need Docker and a media folder that Sonarr or Radarr manage. Mount the media at the same path
inside Parlarr as inside Sonarr and Radarr, so the paths they report need no mapping.
`/data/media` below is only an example: before you start, look up the media lines of your Sonarr
and Radarr containers (the `volumes:` of their services, or `Mounts` in `docker inspect sonarr`)
and use them on Parlarr's media line, both sides, one line each.

```sh
docker run -d --name parlarr \
  -p 9797:9797 \
  -e PUID=1000 -e PGID=1000 -e TZ=Etc/UTC \
  -v /path/to/parlarr/config:/config \
  -v /path/to/media:/data/media \
  --restart unless-stopped \
  ghcr.io/signal15/parlarr:latest
```

With Docker Compose:

```yaml
services:
  parlarr:
    image: ghcr.io/signal15/parlarr:latest
    container_name: parlarr
    environment:
      PUID: 1000
      PGID: 1000
      UMASK: "022"
      TZ: Etc/UTC
    volumes:
      - ./config/parlarr:/config
      - /path/to/media:/data/media  # an example: use Sonarr's and Radarr's media lines
    ports:
      - "9797:9797"
    restart: unless-stopped
```

`PUID` and `PGID` should own your media files (`id -u`, `id -g`); Parlarr never runs as root.
The source repository also has a complete stack with Sonarr, Radarr and Bazarr
(`docker/docker-compose.yml`) and an overlay that adds transcription on a Mac
(`docker/docker-compose.mac-whisper.yml`). The image is public on the GitHub Container Registry
(no login) and covers `linux/amd64` and `linux/arm64` under one tag. Unraid, Synology, TrueNAS,
Portainer, PostgreSQL and all environment variables are covered in the
[installation guide](https://parlarr.app/docs/install/).
<!-- --8<-- [end:quick-start] -->

## First-run setup

<!-- --8<-- [start:first-run] -->

Open `http://<server-ip>:9797` **by IP address or `localhost`**: until the first account exists,
Parlarr only answers the setup wizard, and only for those addresses (a defence against DNS
rebinding). After setup, any host name works for a normal login. The wizard has six steps; every
step after the first can be skipped and finished later in Settings.

1. **Account**: the username and password for the web interface.
2. **Languages**: your own language (used for the gloss and the translation) and the languages
   you learn, most important first.
3. **Library**: add Sonarr and Radarr (URL and API key from their Settings → General, then
   **Test**), pick the root folders Parlarr may read and write, and add path mappings if Sonarr
   or Radarr see the media under other paths. Library roots are Parlarr's own paths, as it sees
   them inside its container. Each root folder shows Parlarr's own check: "Not accessible from
   Parlarr" means the folder does not exist or cannot be read inside Parlarr's container (fix
   the media line of the compose file, or add a path mapping), and "Parlarr cannot write here"
   means `PUID:PGID` lacks write access. A path mapping pairs a **remote path**, the folder as
   Sonarr or Radarr report it, with a **local path**, the same folder inside Parlarr's container:
   if Sonarr reports `/tv` and Parlarr mounts that folder at `/data/media/tv`, enter `/tv` as the
   remote path and `/data/media/tv` as the local path, and use `/data/media/tv` as the library
   root.
4. **Transcription**: a remote Whisper server (recommended, for example whisper.cpp on a Mac),
   the local faster-whisper in the container, or none.
5. **Translation**: Anthropic or an OpenAI-compatible provider, the model, and optional budgets.
6. **Finish**: copy the API key and the webhook URLs, and start the first library sync.

After the sync, the library flags titles in the languages you learn. Select titles and choose
**Generate**, or let Recommendations and auto-generate rules queue them. Each job shows its source,
progress and cost in Activity.
<!-- --8<-- [end:first-run] -->

## Reverse proxy

<!-- --8<-- [start:reverse-proxy] -->

Parlarr works behind nginx, Caddy, Traefik, HAProxy or Apache, at the root of a host name or under
a sub-path (set `PARLARR_URL_BASE`, for example `/parlarr`). Three things matter:

1. **Add the proxy to Settings → General → Trusted proxies** (its address or subnet as Parlarr
   sees it, for example the Docker network `172.18.0.0/16`). Proxy headers from any other address
   make the request non-local and raise a health warning on System → Status.
2. **The proxy must send `X-Forwarded-For`.** Without it no client counts as local, so the
   "disabled for local addresses" login option never applies. nginx:
   `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`. Caddy, Traefik and HAProxy
   with `option forwardfor` add it on their own. Parlarr does not read `Forwarded: for=`.
3. **The proxy must set `X-Forwarded-Host` itself**, overwriting any value the client sent, and
   must never pass the client's value through: Parlarr cannot tell a proxy-set header from a
   client-set one, and it uses the last value to decide whether the host name is allowed.
   Caddy and Traefik overwrite it by default. nginx: `proxy_set_header X-Forwarded-Host $host;`.
   HAProxy: `http-request set-header X-Forwarded-Host %[req.hdr(host)]`. Apache `mod_proxy`
   appends its own value, which is the last one and therefore the one Parlarr reads. A proxy
   that sends only `Forwarded: host=` must remove a client's `X-Forwarded-Host`.

An nginx example for a sub-path (with `PARLARR_URL_BASE=/parlarr`; without a URL base use
`location /`):

```nginx
location /parlarr/ {
    proxy_pass http://192.168.1.20:9797;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    # live updates use a WebSocket
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $http_connection;
    # restoring a backup uploads up to 2 GB
    client_max_body_size 2g;
}
```

Caddy needs no extra headers:

```caddyfile
parlarr.example.com {
    reverse_proxy 192.168.1.20:9797
}
```

To use the local-address login bypass or finish the first-run setup through the proxy's host
name, also add that name to Settings → General → Allowed hosts. A normal login works under any
name.
<!-- --8<-- [end:reverse-proxy] -->

## Integrations

<!-- --8<-- [start:integrations] -->

### Sonarr and Radarr

Add each instance in Settings → Connect (URL, API key, **Test**). Parlarr then reads the library,
posters and root folders, and asks Sonarr or Radarr to rescan a title after it writes a subtitle.
For automatic processing of new imports, add a webhook in Sonarr or Radarr:

1. In Parlarr, open the connection in Settings → Connect and copy its webhook URL. It looks like
   `http://<parlarr>:9797/api/v1/webhook/sonarr?apikey=<key>` (`/radarr` for Radarr).
2. In Sonarr or Radarr, open Settings → Connect, add a **Webhook**, paste the URL, choose the
   **POST** method and tick **On File Import**, **On File Upgrade**, **On Rename**, the delete
   events (**On Series Delete** / **On Movie Delete**, **On Episode File Delete** / **On Movie File
   Delete**) and **… File Delete For Upgrade**.
3. The host in the URL must be one Sonarr or Radarr can reach. In the example compose stack use
   `http://parlarr:9797`; elsewhere use the server's LAN address.
4. With more than one Sonarr or Radarr, set each instance name (Settings → General in Sonarr or
   Radarr) to the connection name in Parlarr.

An import syncs the title into Parlarr's library, and an auto-generate rule that matches it
queues a generation. Renames move Parlarr's subtitles along with the video, and deleting
the video deletes Parlarr's subtitles (Settings → Media Management, on by default). The webhook
URL contains your API key: treat it like a password.

### Bazarr

Bazarr can tell Parlarr about every subtitle it downloads, so a better subtitle leads to a better
learning file:

1. In Parlarr, add Bazarr in Settings → Connect and copy the **post-processing command** from its
   card. It is a `sh -c '…'` line that calls `curl` with the video, the subtitle and its language.
2. In Bazarr, open Settings → Subtitles → Post-Processing, turn on **Custom Post-Processing** and
   paste the command. Replace the host if Bazarr reaches Parlarr at another address.
3. The command needs `curl` inside the Bazarr container; the common images include it
   (`docker exec bazarr curl --version` shows it).

Only subtitles in a language you learn queue a job (low priority, in Hybrid mode when Hybrid is
on and transcription is configured); forced subtitles are ignored. **Bazarr counts as an
explicit regenerate**: it replaces Parlarr's own, unchanged subtitle for that video even when
Settings → Media Management → Overwrite is "never", because a new subtitle from Bazarr is a
reason to redo the file. It never replaces a file you created or edited.

### Jellyfin, Emby and Plex

Add the media server in Settings → Connect: Jellyfin and Emby with their URL and an API key
(Dashboard → API Keys), Plex with its URL and your `X-Plex-Token`. After writing a subtitle,
Parlarr asks the server to refresh that item so the new track shows up. If the server sees the
media under other paths, add path mappings to the connection.

### Notifications and scripts

Settings → Connect also takes notification targets (webhook, Discord, Telegram, ntfy, Gotify,
e-mail and Apprise) for finished and failed jobs, reached budgets, retired translation models and new recommendations. Scripts can drive everything through
the HTTP API with the API key, for example `POST /api/v1/command` with `{"name": "Generate", ...}`.
See the [API reference](https://parlarr.app/docs/reference/api/).
<!-- --8<-- [end:integrations] -->

## Transcription

<!-- --8<-- [start:transcription] -->

When a title has no usable subtitle in the language you learn, Parlarr transcribes its audio with
Whisper. Choose the backend in Settings → Transcription:

- **Remote** (recommended): any OpenAI-compatible `/v1/audio/transcriptions` server, such as
  whisper.cpp's `whisper-server` on a Mac or a GPU machine, speaches, or the OpenAI API.
  When the server sends a separate list of words without punctuation, Parlarr uses the transcript
  text to restore marks such as `¿` and `¡` and to recognise sound tags such as `(rires)`.
- **Local**: faster-whisper inside the container, on the CPU. Models download on demand into
  `/config/models`. Fine for a few titles; slow for a whole library.
- **None**: only titles with usable subtitles are processed.

The audio leaves your network only if you choose a cloud service such as the OpenAI API; Parlarr
shows a privacy notice when it would. Keep **Language hint** on: it tells the server which
language to expect.

### Transcription on a Mac with whisper.cpp

Whisper on Apple's Metal GPU runs only natively on macOS, never inside Docker. A Mac with Apple
Silicon on your network makes a fast transcription server for Parlarr running anywhere else.

**1. Install whisper.cpp.** With [Homebrew](https://brew.sh): `brew install whisper-cpp`. This
installs `whisper-server` in `/opt/homebrew/bin`. (Or build it from source:
`git clone https://github.com/ggml-org/whisper.cpp && cd whisper.cpp && cmake -B build && cmake --build build -j --config Release`;
the server is `build/bin/whisper-server`.)

**2. Download a model.** `large-v3-turbo` (about 1.6 GB) is a good balance of speed and accuracy.
The same Hugging Face repository has the other sizes (`small`, `medium`, `large-v3`).

```sh
mkdir -p ~/whisper-models
curl -L -o ~/whisper-models/ggml-large-v3-turbo.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo.bin
```

**3. Try the server.** Replace `192.168.1.50` with the Mac's LAN address (give the Mac a fixed
address with a DHCP reservation, so it does not change):

```sh
whisper-server -m ~/whisper-models/ggml-large-v3-turbo.bin \
  --host 192.168.1.50 --port 8080 --inference-path /v1/audio/transcriptions
```

In Parlarr, set Settings → Transcription → Backend **Remote**, Base URL `http://192.168.1.50:8080`
and press **Test**. (A container cannot resolve `.local` Bonjour names; use the address, or map
the name with `extra_hosts` as the compose overlay does.)

whisper.cpp prompts each 30-second window with the text it decoded before. After a stretch
without dialogue, that can make it repeat one hallucinated line to the end of the upload; the
filter removes the line and leaves that part without subtitles. So Parlarr sends `max_context=0`,
which turns this off, with every request, except when a **Prompt** is set (the field would silence the prompt) or
the Base URL is the OpenAI API. An entry `max_context` under **Extra form fields** replaces the
value. If other clients use the same server, start it with `-mc 0` as well, so their requests get
the same limit (it silences their prompts too). When a part still comes back without text, the
job shows a warning with its time range.

**4. Start it at login with launchd.** Save this as
`~/Library/LaunchAgents/local.whisper-server.plist`, with your user name and address:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>local.whisper-server</string>
  <key>ProgramArguments</key>
  <array>
    <string>/opt/homebrew/bin/whisper-server</string>
    <string>-m</string>
    <string>/Users/YOU/whisper-models/ggml-large-v3-turbo.bin</string>
    <string>--host</string>
    <string>192.168.1.50</string>
    <string>--port</string>
    <string>8080</string>
    <string>--inference-path</string>
    <string>/v1/audio/transcriptions</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>/tmp/whisper-server.log</string>
  <key>StandardErrorPath</key>
  <string>/tmp/whisper-server.log</string>
</dict>
</plist>
```

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.whisper-server.plist
launchctl kickstart -k gui/$(id -u)/local.whisper-server   # restart after a change
launchctl bootout gui/$(id -u)/local.whisper-server        # stop and unload
```

A LaunchAgent runs while you are logged in. For a Mac that serves headless, turn on automatic
login, and keep it awake (System Settings → Energy → "Prevent automatic sleeping when the display
is off").

**5. Keep it on your LAN.** `whisper-server` has no authentication: anyone who can reach the port
can use it.

- Bind it to the Mac's LAN address (as above) or `127.0.0.1`, never `0.0.0.0` on a Mac with a
  public interface, and never forward the port on your router.
- Turn on the macOS firewall (System Settings → Network → Firewall) and allow incoming
  connections for `whisper-server` only.
- If other people share your network, put a token in front of it. Bind `whisper-server` to
  `127.0.0.1`, run [Caddy](https://caddyserver.com) (`brew install caddy`) with this Caddyfile,
  set Base URL to `http://192.168.1.50:8081` and put the token in Settings → Transcription → API
  key (Parlarr sends it as `Authorization: Bearer <key>`):

```caddyfile
http://192.168.1.50:8081 {
    @unauthorized not header Authorization "Bearer REPLACE-WITH-A-LONG-RANDOM-TOKEN"
    respond @unauthorized 401
    reverse_proxy 127.0.0.1:8080
}
```

Generate the token with `openssl rand -hex 32`. The same approach works for any GPU machine
running whisper-server or speaches.
<!-- --8<-- [end:transcription] -->

## Translation providers

<!-- --8<-- [start:translation] -->

A language model writes the word-for-word gloss, the alignment and the natural translation of every
cue. Configure it in Settings → Translation; the model per task (translation, Hybrid fusion,
review of cues that still fail checks) is chosen there too. If the gloss or alignment is not good
enough for a language, choose `claude-sonnet-5-5` in Settings → Translation. The provider you
choose receives the subtitle text and the title of the film or episode from your library; it never
receives file names, paths, audio or video.

| Provider | Settings |
|---|---|
| **Anthropic** (default) | Anthropic API key from the Anthropic Console. The default model is `claude-haiku-5-5`; `claude-sonnet-5-5` is the stronger alternative. |
| **OpenAI** | OpenAI-compatible, Base URL `https://api.openai.com/v1`, your OpenAI API key, and the model ID as OpenAI names it. |
| **OpenRouter** | OpenAI-compatible, Base URL `https://openrouter.ai/api/v1`, your OpenRouter key, and a model ID as OpenRouter lists it (`vendor/model`). |
| **Ollama** | OpenAI-compatible, Base URL `http://<ollama-host>:11434/v1`, no API key, and a model you pulled with `ollama pull`. Free and private; small models misalign words more often. |

One OpenAI-compatible endpoint is configured at a time (it also fits LM Studio, vLLM and similar
servers). Structured output is detected automatically (JSON schema, then tool calling, then a
validated plain answer). The prompt templates are editable.

### Cost expectations

<!-- cost-table:start -->
Estimated translation cost per title with the default settings and price table (Anthropic list
prices; edit them in Settings → Translation → Costs). The first figure is the estimate, the
range in brackets is what Parlarr shows before a job (0.7 to 1.5 times the estimate).

| Title | Cues | `claude-haiku-5-5` (default) | `claude-sonnet-5-5` | `claude-opus-5-5` |
|---|---|---|---|---|
| TV episode, 22 min | 308 | $0.02 ($0.01–$0.03) | $0.43 ($0.30–$0.64) | $0.85 ($0.60–$1.28) |
| TV episode, 45 min | 630 | $0.04 ($0.03–$0.07) | $0.87 ($0.61–$1.31) | $1.75 ($1.22–$2.62) |
| Film, 1 h 40 min | 1,400 | $0.10 ($0.07–$0.15) | $1.94 ($1.36–$2.91) | $3.88 ($2.72–$5.82) |
<!-- cost-table:end -->

The table is generated from Parlarr's own estimator (`scripts/gen_docs_reference.py`). Hybrid
mode adds a fusion pass and a transliteration line adds output, so both cost more; retries of
failing cues add a little.

Local servers cost nothing out of the box: Whisper on your own hardware, and every model on an
OpenAI-compatible server in your network (Ollama, LM Studio, vLLM). A server counts as local when
its Base URL's host resolves only to loopback or private-network addresses (`localhost`, a LAN
address or a compose service name such as `ollama`); Settings → Translation then says so under the
Base URL. OpenAI and OpenRouter models need a row in the price table (Settings → Translation →
Costs) for estimates and budgets; without one, their jobs pause before the first translation
request and name the model. A row you add always wins, also for a local server (for example a
gateway on your network that forwards to a paid API). Budgets (Settings → Translation → Budgets)
pause jobs before they spend more than a per-job, daily or monthly limit.
<!-- --8<-- [end:translation] -->

## Output files

<!-- --8<-- [start:output] -->

Parlarr writes `<video name>.<language>.learn.ass` next to the video, for example
`Example Film (2024).fr.learn.ass` (the language is ISO 639-1, or ISO 639-3 where there is no
two-letter code). Settings → Media Management controls:

- **File pattern**, with the placeholders `{base}`, `{lang}`, `{lang3}`, `{layout}` and
  `{native}`. Writing both layouts uses a second pattern that must contain `{layout}`.
- **SRT fallback**: an extra `.srt` with the three lines without colours, for players that ignore
  styling.
- **Overwrite**: "never" (the default) or "own files". Parlarr records the path and checksum of
  every file it writes. It never touches a file it did not create, and never replaces a file you
  edited. "Own files" lets a new job replace Parlarr's earlier, unchanged output; the explicit
  **Regenerate** and **Re-render** actions (and Bazarr, see Integrations) may always do that.

Parlarr checks the target files before a job spends anything: a job that would hit a file it may
not replace fails at once with `output_exists` or `output_modified`, at no cost. When a
regenerate writes under a new pattern or layout, Parlarr removes its own earlier outputs of that
video and language, but only files that are still unchanged.

### Transliteration and right-to-left scripts

Each language you learn has its own transliteration switch and scheme, in Settings →
Transliteration: BGN/PCGN, scientific or ISO 9 for Cyrillic; Hepburn, Kunrei, hiragana or
katakana for Japanese; Revised Romanization for Korean; Pinyin (Mandarin) and Jyutping
(Cantonese); ALA-LC or a practical scheme for Arabic; SBL or a practical scheme for Hebrew; RTGS
for Thai, BGN/PCGN for Lao, UNGEGN for Khmer and MLCTS for Burmese; IAST, ISO 15919,
Harvard-Kyoto or ITRANS for the Indic scripts (Tamil, Telugu, Kannada, Malayalam and Sinhala
default to ISO 15919, which keeps long and short vowels apart).

A library computes the line where one is reliable, and the language model's version is checked
against it; cues where they disagree are flagged for review. Languages without a library (Greek,
for example) get the model's line. For Mandarin the model writes the Pinyin, and Parlarr checks
each syllable against the readings that the Unicode Unihan database lists for that character, so
characters with several readings are not flagged by mistake. With a kana scheme for Japanese,
the library's kana replace a romaji line from the model.

Arabic and Hebrew lines read right to left with their per-word colours in both layouts (the
column layout places the words right to left itself instead of relying on the player). The
transliteration, gloss and translation lines stay left to right.
<!-- --8<-- [end:output] -->

## Player compatibility

<!-- --8<-- [start:players] -->

The files are standard Advanced SubStation Alpha. How much of the styling you see depends on the
player's subtitle renderer:

| Player | Inline | Column | Notes |
|---|---|---|---|
| mpv, VLC, IINA, Kodi | yes | yes | libass renders everything. |
| Jellyfin in a web browser | yes | yes | The web client renders ASS with a WebAssembly build of libass. |
| Plex | yes, when burned in | yes, when burned in | Plex Web and many apps simplify ASS; set subtitle burn-in to "Always" to let the server render it. |
| Smart-TV and streaming-box apps | varies | often not | Many native clients drop colours or positions. Use burn-in on the server, or the SRT fallback. |

Column mode positions every word, so the font must match the one Parlarr measured. Turn on
**Embed fonts** (Settings → Output & Style) to store the needed font subsets inside the `.ass` file
for players that do not have the fonts. The SRT fallback works everywhere but shows no colours.
<!-- --8<-- [end:players] -->

## Backups and security

<!-- --8<-- [start:backups] -->

- **Backups contain your secrets.** The database in `/config` holds every API key, password and
  token, and a backup (System → Backup, a zip of the database) holds the same secrets by design,
  so a restore brings your connections back. Parlarr writes the database and every backup
  readable by its own user only (mode `0600`, whatever `UMASK` says), and listing, downloading or
  restoring a backup needs the API key. Keep copies somewhere only you can read.
- **Logins.** Forms (a login page) or Basic authentication. After 10 failed attempts in 5 minutes
  an address is locked out for 5 minutes. Requests with a valid API key are never locked out, so
  webhooks keep working.
- **"Disabled for local addresses"** skips the login for clients on your LAN. Behind Docker
  Desktop, rootless Podman or a router that forwards ports, every client appears to come from the
  forwarder's private address, so Parlarr refuses the bypass for Docker Desktop's
  `192.168.65.0/24` and for the container's default gateway and shows a warning in Settings →
  General and on System → Status. Keep **Authentication required** set to "Enabled" on such hosts.
  If a forwarder only ever carries trusted LAN clients, Settings → General → **Trusted port
  forwarders** lets its clients count as local again.
- **API key.** Shown in Settings → General, regenerable there or with `parlarr apikey
  --regenerate`. Webhook URLs contain it.
- **Your files.** Parlarr never modifies media files, and never overwrites or deletes a file it
  did not create.

Found a vulnerability? Report it privately as the security policy describes:
[SECURITY.md in the source repository](https://github.com/signal15/parlarr/blob/main/SECURITY.md).
<!-- --8<-- [end:backups] -->

## FAQ

<!-- --8<-- [start:faq] -->

**Do I need Sonarr or Radarr?** For the library, webhooks and recommendations, yes. A single file
also works from the command line inside the container:
`docker exec --user 1000:1000 parlarr parlarr generate "/data/media/Film/Film.mkv" --dry-run`
prints the source plan and the estimate; without `--dry-run` it generates.

**Can it run without any cloud service?** Yes: transcribe with whisper-server or the local
backend, and translate with Ollama. Expect lower quality from small local models.

**Does my audio leave my network?** Only if you choose a cloud transcription service. The
translation provider you configure receives the subtitle text and the title of the film or episode
from your library (nothing leaves your network with Ollama); it never receives file names, paths,
audio or video.

**Does Parlarr send anything to its developer?** One anonymous ping a day, on by default, so the
developer can see how many people use Parlarr and which versions to support. It contains a
random installation ID, the Parlarr version, the operating system, the processor architecture and
whether Parlarr runs in the official Docker image: never media, titles, file paths, settings,
host names or account data, and never your audio or subtitle text. The collector at
`usage.parlarr.app` also stores the two-letter country Cloudflare derives from the connection,
keeps no IP addresses and deletes its records after 13 months. Turn it off
with **Send anonymous usage data** in Settings → General (or in the last setup step), or for
good with `PARLARR_ANONYMOUS_USAGE=false`. The "Anonymous usage data" section of the
documentation's Backups and security guide has the details, and the
[privacy page](https://parlarr.app/docs/privacy/) says who runs the collector.

**Which languages work?** Any pair: Parlarr does not restrict language pairs, so the language you
learn and your own language can be any two of the languages it knows, which include every language
Sonarr and Radarr list. When Parlarr transcribes the audio, the spoken language must be one your
transcription model handles; the quality of the gloss and the translation depends on the AI model
you choose. Parlarr bundles Noto fonts for the major scripts, and the transliteration line and the
right-to-left layout apply to the scripts listed under Output files.

**Does Parlarr change my media?** Never. It only adds subtitle files next to the videos and
removes only files it wrote itself (if they are unchanged).

**Can I fix a wrong line?** Yes: open the title, choose **Review**, edit the cue and re-render.
Re-rendering costs nothing.

**Is there a GPU image?** No. The image is CPU-only for both architectures; for fast
transcription, point Parlarr at whisper-server or another OpenAI-compatible server on a Mac or
a GPU machine.

**Why "Parlarr"?** From the French *parler*, "to speak", plus the *arr family's double r.
<!-- --8<-- [end:faq] -->

## Troubleshooting

<!-- --8<-- [start:troubleshooting] -->

Start with System → Status (health checks) and System → Logs. The log files are in
`/config/logs/` and never contain secrets.

| Problem | What to do |
|---|---|
| Setup says "Open Parlarr by IP address or localhost to finish setup" | Open it as `http://<server-ip>:9797` for the first run, or add the host name to Allowed hosts later. |
| Login is required although you are on the LAN | Behind a proxy or port forwarder this is intended; see Backups and security and the reverse-proxy section. A health warning names the address that sent proxy headers. |
| Locked out | `docker exec --user 1000:1000 parlarr parlarr auth reset` (with your `PUID:PGID`), then restart the container; the setup wizard asks for new credentials. |
| Sonarr or Radarr test fails, or the webhook gets "Connection refused" | The URL must be reachable from the other container: in the compose stack `http://sonarr:8989` from Parlarr and `http://parlarr:9797` from Sonarr. |
| `path_not_allowed`: "The path is outside the library roots" | Add the folder in Settings → Media Management → Library roots, or a path mapping when Sonarr sees the media under another path. |
| A setup root folder shows "Not accessible from Parlarr", or System → Status says a library root "does not exist inside Parlarr's container" | Parlarr's container does not have the media at that path. Compare its media line with Sonarr's and Radarr's ([Volumes and ports](https://parlarr.app/docs/install/#volumes-and-ports)) and fix it, or add a path mapping to where Parlarr has the folder. |
| The library sync reports "… is outside the library roots (check the path mappings)" | Sonarr or Radarr report the file under a path that, after the path mappings, lies in no library root. Add a path mapping from their path (remote) to Parlarr's path (local), or add Parlarr's folder as a library root, then sync again. |
| A job fails with `file_missing`: "The video file is missing" | Parlarr cannot find the video at the path Sonarr or Radarr reported (after the path mappings): the media is mounted at another path in Parlarr's container, a path mapping points to the wrong folder, or the file was moved or deleted since the last sync. Check the media line and the path mappings, then retry. |
| A job fails with `output_not_writable` | `PUID:PGID` cannot create files in the video's folder. Give that user write access (on a NAS, in the shared folder's permissions) and retry; the job stopped before transcription and translation, so it cost nothing. |
| Parlarr no longer recognises its own subtitles after a mount change | It records each file by its full path; see [Changing the media mount](https://parlarr.app/docs/install/#changing-the-media-mount). |
| A job fails with `output_exists` | A subtitle with the target name exists and Parlarr did not write it (or Overwrite is "never"). Rename or delete that file, change the file pattern, or use Regenerate. |
| A job fails with `output_modified` | Someone edited Parlarr's file; it is kept. Delete or rename it to let Parlarr write a new one. |
| Transcription comes back in English or the wrong language | Keep Language hint on (whisper-server otherwise uses its `-l` default, English). |
| The remote Whisper server is unreachable | Test from the Parlarr host: `curl http://<mac-ip>:8080/`. Check the macOS firewall, the `--host` address and that the Mac is awake. Containers cannot resolve `.local` names. |
| Jobs are paused | A budget was reached, the model has no price, or a model is no longer offered (Activity shows which). Raise the budget, add the model's price in Settings → Translation → Costs (0 for a free server), or resume the job; for a retired model, choose another in Settings → Translation and save (see Translation and costs). |
| No colours in the player | The player simplifies ASS; see Player compatibility. |
| Column layout overlaps or looks misaligned | The player lacks the font: turn on Embed fonts. |
<!-- --8<-- [end:troubleshooting] -->

## Documentation

The full documentation (installation on Unraid, Synology, TrueNAS and Portainer, every setting,
the HTTP API, maintainer guides) is published at <https://parlarr.app/docs/>. Its source is in
[`docs/`](docs/index.md), and `make site` builds the whole website:

- [Installation](docs/install.md) and [environment variables](docs/install.md#environment-variables)
- [Configuration reference](docs/reference/configuration.md) (generated from the settings schema)
- [API reference](docs/reference/api.md) (generated from the OpenAPI document)
- [Continuous integration](docs/maintainers/ci.md), [releasing](docs/maintainers/releasing.md)
  and [the documentation site](docs/maintainers/docs-site.md) for maintainers

## Contributing

Bug reports, translations of the interface and pull requests are welcome. Read
[CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and the rules (tests with every
change, no copyrighted media), [SECURITY.md](SECURITY.md) for reporting vulnerabilities, and
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Support Parlarr

Parlarr is free software. If it helps you learn a language, you can support its development
with a donation through
[PayPal](https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ). The Donate link at
the bottom of the app's sidebar opens the same PayPal page.

[![Donate with PayPal](https://www.paypalobjects.com/en_US/i/btn/btn_donateCC_LG.gif)](https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ)

## Licence

Copyright © 2026 Snow Automation, LLC.

Parlarr is free software under the GNU Affero General Public License v3.0 or later
(AGPL-3.0-or-later); see [LICENSE](LICENSE). You may use, study, share, change and host it, and
if you change it and let other people use your changed version over a network, you must offer
those people its source code under the same licence.

**Additional permission under GNU AGPL version 3 section 7.** If you modify Parlarr, or any
covered work, by linking or combining it with the Intel Math Kernel Library or the NVIDIA CUDA
libraries that are shipped inside the ctranslate2 Python wheels (or a modified version of those
libraries), containing parts covered by the terms of Intel's or NVIDIA's licences for those
libraries, Snow Automation, LLC, the licensor of Parlarr, grants you additional permission to
convey the resulting work.

## Acknowledgements

- [OpenAI Whisper](https://github.com/openai/whisper), [whisper.cpp](https://github.com/ggml-org/whisper.cpp)
  and [faster-whisper](https://github.com/SYSTRAN/faster-whisper) for speech recognition.
- The *arr community, especially [Sonarr](https://sonarr.tv), [Radarr](https://radarr.video) and
  [Bazarr](https://www.bazarr.media), whose conventions Parlarr follows.
- [libass](https://github.com/libass/libass), [FFmpeg](https://ffmpeg.org) and the
  [Noto fonts](https://fonts.google.com/noto), which render the subtitles.

Parlarr is not affiliated with or endorsed by any app or service named here.
