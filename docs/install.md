# Installation

Parlarr ships as one Docker image for `linux/amd64` and `linux/arm64`:
`ghcr.io/signal15/parlarr` on the GitHub Container Registry. It is public, so pulling it needs
no account or login, and each tag covers both architectures: Docker picks the right one. It
listens on port `9797` and keeps everything it needs in `/config`.

## Docker and Docker Compose

--8<-- "README.md:quick-start"

### Tags

| Tag | Meaning |
|---|---|
| `latest` | the newest stable release |
| `X.Y.Z` | one exact release, for example `1.2.3` |
| `X.Y` | the newest patch release of a minor version, for example `1.2` |
| `develop` | the current `main` branch (may be ahead of the newest release) |

### Updating

Pull the new image and recreate the container (`docker compose pull && docker compose up -d`).
Database migrations run on start-up, and jobs that were running continue from their last
completed stage. System → Updates shows when a new release is out.

## Environment variables

The environment only bootstraps the server; everything else is configured in the web interface
and stored in the database (see the [configuration reference](reference/configuration.md)).

| Variable | Default | Meaning |
|---|---|---|
| `PUID` | `1000` | user id Parlarr runs as (never 0) |
| `PGID` | `1000` | group id Parlarr runs as (never 0) |
| `UMASK` | `022` | umask for files Parlarr writes (octal) |
| `TZ` | `Etc/UTC` | time zone, for example `Europe/Paris` |
| `PARLARR_PORT` | `9797` | port Parlarr listens on inside the container |
| `PARLARR_URL_BASE` | empty | sub-path when served behind a reverse proxy, for example `/parlarr` |
| `PARLARR_CONFIG_DIR` | `/config` | where the database, backups and models live |
| `PARLARR_DATABASE_URL` | SQLite in `/config` | `postgresql://user:password@host/db` to use PostgreSQL |
| `PARLARR_LOG_LEVEL` | `info` | `debug`, `info`, `warning` or `error` |
| `PARLARR_ANONYMOUS_USAGE` | empty | `false` turns the anonymous daily usage ping off and locks its switch in Settings → General ([details](guides/security.md#anonymous-usage-data)) |
| `HF_HOME` | `/config/models` | cache for downloaded local Whisper models |
| `PARLARR_USAGE_URL` | empty | where the usage ping goes instead of the collector; only for testing |
| `PARLARR_CONTAINER` | `1` | set by the image: the usage ping reports the official image; leave it |

## Volumes and ports

| Path or port | Purpose |
|---|---|
| `/config` | database, backups, logs and downloaded models. Required; keep it on fast local storage. |
| `/data/media` (an example) | your media library. Mount it at the container path Sonarr and Radarr use; Parlarr writes each subtitle next to its video. |
| `9797/tcp` | web interface and API |

**Look up the paths Sonarr and Radarr use before you write the compose file.** Sonarr and
Radarr report every file by its path inside their own containers, and Parlarr has to find the
file at that path inside its container. `/data/media` in the examples is only a placeholder.
Find the media lines of your Sonarr and Radarr containers and copy them, both sides: the host
folder on the left and the container path on the right. Where to see them:

| Where Sonarr and Radarr run | Where their media lines are |
|---|---|
| Docker Compose | the `volumes:` lines of their services in the compose file; for a running container, `docker inspect sonarr` lists them under `Mounts` (`Source` is the host folder, `Destination` the container path) |
| Synology Container Manager | **Container**, open the Sonarr container, **General** → **Volume** |
| Unraid | the **Docker** tab, Sonarr's icon → **Edit**: the path entries (Container Path and Host Path) |
| TrueNAS SCALE | **Apps**, select the Sonarr app → **Edit**: its storage settings (Host Path and Mount Path) |
| Portainer | **Containers**, open the Sonarr container: **Volumes** (Host/volume and Path in container) |

For example, if Sonarr has `/volume1/video/tv:/tv` and Radarr `/volume1/video/movies:/movies`,
give Parlarr the same two lines. If you cannot use the same container paths, mount the media
anywhere and add a path mapping in Settings → Media Management for each folder (the remote path
is Sonarr's or Radarr's, the local path is Parlarr's); library roots are always Parlarr's own
paths. The setup wizard then shows, for each root folder Sonarr and Radarr report, whether Parlarr
itself can read and write it, and System → Status names every library root Parlarr cannot find,
read or write.

Parlarr takes ownership of `/config` (`PUID:PGID`) at start, but not of other mounts: the
media folders must be writable by `PUID:PGID`. A job checks that it can write into the video's
folder before any transcription or translation and otherwise fails with `output_not_writable`.

## Changing the media mount

Change the media line, then recreate the container:

- **Docker Compose:** edit the `volumes:` line and run `docker compose up -d`; Compose recreates
  the container with the new mount. (With `docker run`, remove the container and run it again
  with the new `-v` option; the settings stay in `/config`.)
- **Synology Container Manager:** **Project**, select `parlarr`, **Action** → **Stop**. Open the
  project's **YAML Configurations**, **Edit** the media line and save. Then **Action** →
  **Clean** (this removes the container; your settings stay in the `config` folder) and
  **Action** → **Build**, and **Action** → **Start** if the project is not running.
- **Unraid:** the **Docker** tab, Parlarr's icon → **Edit**, change the **Media** path, **Apply**.
- **TrueNAS SCALE:** **Apps**, select Parlarr → **Edit**, change the media storage entry, **Save**.
- **Portainer:** open the `parlarr` stack → **Editor**, change the media line, **Update the
  stack**.

Then update Settings → Media Management (library roots and path mappings) to the new paths and
run a library sync.

Parlarr records each subtitle it writes by its full path. After a mount change the same files
have other paths, so Parlarr no longer recognises the subtitles it already wrote as its own: it
does not replace them (a new job for that video fails with `output_exists`), does not rename or
delete them when Sonarr or Radarr rename or delete the video, and treats them like any other
subtitle next to the video. Delete or rename those `.learn.ass` files if you want Parlarr to
write them again. Keeping the container paths unchanged avoids this.

## Unraid

Parlarr has a Community Applications template, published at
<https://parlarr.app/unraid/parlarr.xml>. Until it is listed in the Apps tab, add it as a user
template from the Unraid terminal:

```sh
wget -O /boot/config/plugins/dockerMan/templates-user/my-parlarr.xml \
  https://parlarr.app/unraid/parlarr.xml
```

First look up the media paths of Sonarr and Radarr: on the **Docker** tab, click Sonarr's icon →
**Edit** and note the path entry for the media (its **Container Path** and **Host Path**); do the
same for Radarr.

Then open Docker → Add Container, pick **parlarr** as the template, check the Config path
(default `/mnt/user/appdata/parlarr`) and set **Media** to the share Sonarr and Radarr use, with
the same container path as in their templates. The template's container path `/data/media` is
only an example: edit the **Media** entry and replace it with Sonarr's and Radarr's container
path (add a second path entry when they use two, for example `/tv` and `/movies`). `PUID` 99 and
`PGID` 100 are Unraid's usual `nobody:users`.

## Synology

Parlarr runs in Container Manager, Synology's Docker package, as a project (a Compose file).
Every step works in the DSM web interface; SSH is only an alternative.

### Requirements

- DSM 7.2 or later with the **Container Manager** package (Package Center). Its Project page
  runs Compose files.
- A model that runs Container Manager: Synology offers it for most plus (`+`), `xs` and `xs+`
  models from the 16 series onwards, for the FS, SA and DVA models, and for some value and j
  models such as the DS124, DS223, DS223j, DS423, DS420j, DS220j and DS120j. Package Center lists
  it only on models that support it; the full list is under Applied Models on
  [Synology's Container Manager page](https://www.synology.com/en-global/dsm/packages/ContainerManager).
- Nothing to choose for your CPU: Intel and AMD models use the `linux/amd64` image, ARM models
  the `linux/arm64` one, both under the same tag.

### 1. Folders

1. **Configuration.** In File Station, open a shared folder on your fastest volume (an SSD
   volume if you have one), for example a shared folder named `docker`; create one in Control
   Panel → Shared Folder → Create if you need to. In it, create the folder `parlarr` and, inside
   that, `config`. Parlarr keeps its database, backups and logs there.
2. **Media.** Use the shared folder that Sonarr and Radarr already use, for example `media`.
   On the NAS, a shared folder lives at `/volume1/<name>` (or `/volume2/<name>` and so on, after
   the volume it was created on).
3. **The paths Sonarr and Radarr use.** Before you write the compose file, open Container
   Manager → **Container**, open the Sonarr container and look under **General** → **Volume**:
   each line pairs a folder on the NAS with a path inside the container, for example
   `/volume1/video/tv` → `/tv`. Note the media lines of Sonarr and Radarr; Parlarr gets the same
   ones in step 3.

### 2. The user Parlarr runs as (`PUID` and `PGID`)

Parlarr runs as the user and group ids in `PUID` and `PGID`, and it writes each subtitle next
to its video, so that user needs read and write access to the media. If Sonarr and Radarr run in
Container Manager already, use the same `PUID` and `PGID` as they do. Otherwise use the DSM user
that owns your media (or create one in Control Panel → User & Group → User → Create) and look up
its ids.

Without SSH, with the Task Scheduler:

1. Control Panel → Task Scheduler → **Settings**: tick **Save output results** and choose a
   folder for them, for example `docker/parlarr`.
2. **Create** → **Scheduled Task** → **User-defined script**. Give it any name and user, set the
   schedule to a specific date, and enter the script `id media` (with your user's name instead of
   `media`).
3. Select the task, click **Run**, then **Action** → **View Result**. The output looks like
   `uid=1026(media) gid=100(users) groups=100(users)`: the `uid` number is `PUID`, the `gid`
   number is `PGID`.
4. Delete the task (**Action** → **Delete**).

With SSH: enable it in Control Panel → Terminal & SNMP → Terminal (**Enable SSH service**,
**Apply**), sign in with an administrator account (`ssh <admin>@<NAS address>`; DSM accepts SSH
logins only from administrators) and run `id media`.

Then give that user write access to the media and to the configuration: in Control Panel →
Shared Folder, select the media shared folder, **Edit** → **Permissions**, choose **Local
users**, tick **Read/Write** for the user and click **OK**. Do the same for the shared folder
that holds `parlarr/config` (`docker` in the example).

### 3. Create the project

1. Open Container Manager → **Project** → **Create**.
2. **Project name**: `parlarr`. **Path**: the `docker/parlarr` folder from step 1. **Source**:
   create a `docker-compose.yml` in the editor and paste the file below.
3. Edit the values marked in the comments, skip the Web Station portal settings (leave
   **Set up web portal via Web Station** unticked), and finish the wizard with **Done**,
   letting it start the project.

Skip the Web Station portal because Parlarr publishes its own port: a portal on port 9797 takes
that port on the NAS, the container can then not publish it, and the browser gets a 502 error
from DSM's web server instead of Parlarr. If you created one, remove it: Web Station → **Web
Portal**, select the portal for `parlarr` and **Delete** it, then restart the project in Container
Manager (**Project**, select `parlarr`, **Action** → **Stop**, then **Action** → **Start**).

```yaml
services:
  parlarr:
    image: ghcr.io/signal15/parlarr:latest
    container_name: parlarr
    environment:
      PUID: 1026        # the uid from step 2
      PGID: 100         # the gid from step 2
      TZ: Europe/Paris  # your time zone
    volumes:
      - ./config:/config
      # An example: replace it with the media lines of Sonarr and Radarr from step 1
      # (NAS folder : the same path inside the container), one line each.
      - /volume1/media:/data/media
    ports:
      - "9797:9797"
    restart: unless-stopped
```

`./config` is the `config` folder inside the project's path. On the media line, the left side is
the shared folder on the NAS and the right side the path inside the container: `/data/media` is
only an example. Use the lines you noted in step 1 (for example `/volume1/video/tv:/tv` and
`/volume1/video/movies:/movies`), so the paths Sonarr and Radarr report need no mapping. To
change them later, see [Changing the media mount](#changing-the-media-mount).

Container Manager's **Registry** tab cannot add `ghcr.io` (it shows an error), and you do not
need it: the project pulls the image straight from the GitHub Container Registry, without a
login.

### 4. First start

When the project is running, open `http://<NAS address>:9797` and follow the setup wizard.

If the DSM firewall is on (Control Panel → Security → Firewall), allow the port first: **Edit
Rules** → **Create**, Ports **Custom** with `9797`, Source IP **All** (or **Specific IP** with
your local network), Action **Allow**, then **OK**. Rules apply in list order, so drag the new
rule above any rule that denies access, and click **Apply**.

### Updating

In Container Manager:

1. **Project**, select `parlarr`, **Action** → **Stop**, then **Action** → **Clean** (this
   removes the container; your settings stay in the `config` folder).
2. **Image**: select `ghcr.io/signal15/parlarr` and **Delete** it, if it is still listed.
3. **Project**, select `parlarr`, **Action** → **Build**: this downloads the new image. Then
   **Action** → **Start** if the project is not running.

Or over SSH:

```sh
cd /volume1/docker/parlarr      # the project's path
sudo docker compose pull
sudo docker compose up -d
```

Container Manager versions before 24.0.2-1543 have `docker-compose` instead of
`docker compose`.

### Transcription

NAS processors are slow at speech recognition. Run the Whisper server on a faster machine on
your network, such as a Mac with Apple Silicon, and point Parlarr at it: see
[Transcription on a Mac](#transcription-on-a-mac) below and the
[transcription guide](guides/transcription.md).

## TrueNAS SCALE

TrueNAS SCALE 24.10 and later run apps with Docker. First look up the media paths of the Sonarr
and Radarr apps: **Apps**, select the app → **Edit**, and note each storage entry for the media
(its host path and the mount path inside the container). Parlarr needs the same entries.

Create a dataset for the configuration (for example `apps/parlarr`), then open Apps → Discover
Apps and either:

- choose **Install via YAML** and paste the Compose file from
  [Docker and Docker Compose](#docker-and-docker-compose), with your dataset paths as
  host paths and Sonarr's and Radarr's mount paths instead of the example `/data/media`, or
- choose **Custom App**: image `ghcr.io/signal15/parlarr`, tag `latest`, port `9797`, the
  environment variables `PUID`, `PGID` and `TZ`, and host-path storage entries for `/config`
  and for the media, with the same host paths and mount paths as Sonarr and Radarr.

TrueNAS's built-in `apps` user is `568:568`; use it for `PUID`/`PGID` when it owns your media
datasets, or the user that does. Give that user write access to the media datasets (Parlarr
writes the subtitles next to the videos).

## Portainer

First look up the media paths of Sonarr and Radarr: **Containers**, open the Sonarr container and
note the media entries under **Volumes** (the host folder or volume and the path in the
container); do the same for Radarr.

Open Stacks → Add stack, give it the name `parlarr`, paste the Compose file from
[Docker and Docker Compose](#docker-and-docker-compose) into the web editor, replace the example
media line with Sonarr's and Radarr's lines (both sides) and choose **Deploy the stack**. Values such as `PUID` can go in the stack's
environment variables section and be referenced as `${PUID}` in the file. To update, open the
stack and choose **Pull and redeploy**.

## PostgreSQL

SQLite in `/config` is the default and suits almost everyone. To use PostgreSQL instead, create
an empty database and set
`PARLARR_DATABASE_URL=postgresql://parlarr:password@postgres:5432/parlarr`. Parlarr creates its
tables on the first start. The database then holds every secret Parlarr stores, so protect it like
the `/config` folder.

## Transcription on a Mac

Speech recognition runs fastest on a whisper.cpp server on Apple Silicon, next to a Parlarr
container anywhere on your network. The [transcription guide](guides/transcription.md) covers the
installation, the model, a launchd job and how to keep the server private;
`docker/docker-compose.mac-whisper.yml` is a Compose overlay with the matching settings.
