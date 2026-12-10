# Website and documentation

<https://parlarr.app> is one static website: the landing page at `/`, this documentation under
`/docs/` and the Unraid template under `/unraid/`. It is hosted on Cloudflare Workers with static
assets (no Worker code runs) and deployed by `release.yml`.

## Layout

| In the repository | What it is |
|---|---|
| `website/` | The landing page: `index.html`, `css/site.css`, `js/site.js`, `fonts/` (with the font licence), `img/`, `favicon.ico`, the response headers `_headers`, `robots.txt` and the source of the social image `og/` |
| `docs/`, `mkdocs.yml` | The documentation, built by Zensical |
| `scripts/build_site.py` | Puts the landing page and the rest around the built docs (stdlib only) |
| `scripts/check_site.py` | Checks the built site before it is published (stdlib only) |
| `scripts/subset_site_fonts.py` | Cuts the fonts of the language examples to the characters the page uses (fontTools, run by hand) |
| `scripts/cf_www_redirect.py` | Sends `www.parlarr.app` to `parlarr.app` (stdlib only) |
| `scripts/indexnow.py` | Holds the IndexNow key and sends the sitemap's URLs to IndexNow after a deploy (stdlib only) |
| `wrangler.jsonc` | The Cloudflare Worker `parlarr-site` that serves `site/` |
| `site/` | The build (not committed) |

| On the website | Where it comes from |
|---|---|
| `/` | `website/index.html` |
| `/css/`, `/js/`, `/fonts/`, `/img/`, `/favicon.ico` | `website/`, with content-hashed names (below) |
| `/docs/` | Zensical (`site_url: https://parlarr.app/docs/`, `site_dir: site/docs`) |
| `/unraid/parlarr.xml`, `/unraid/parlarr-icon-512.png` | `docker/unraid/parlarr.xml` and `assets/brand/png/parlarr-icon-512.png` |
| `/404.html` | a copy of the docs' 404 page (`overrides/404.html`, with links home and to the docs), for missing paths outside `/docs/` |
| `/sitemap.xml` | `scripts/build_site.py`: one sitemap for the whole site, the landing page first, then the docs pages of Zensical's `/docs/sitemap.xml` in its order (which stays where it is) |
| `/robots.txt` | `website/robots.txt`, unchanged: it allows all crawlers and names `/sitemap.xml` |
| `/<key>.txt` | `scripts/build_site.py`: the IndexNow key file, named after the key in `scripts/indexnow.py` and holding only the key (UTF-8, no trailing newline) |
| `_headers` | `website/_headers` (read by Cloudflare, not served) |

The landing page owns the root paths in the first rows; Zensical writes only under `site/docs/`,
so the two never collide.

## Commands

| Command | What it does |
|---|---|
| `make docs` | checks that the generated files are current, then builds the docs into `site/docs/` with `zensical build --strict` (any warning fails) |
| `make docs-serve` | serves the docs at `http://127.0.0.1:8000/docs/` with live reload; it serves only `docs/`, so images from `website/img/` (the scenes on the docs home) show as broken there: check them with `make site` or `make site-serve` |
| `make docs-reference` | rewrites the generated references and the README cost table |
| `make site` | `make docs`, then `scripts/build_site.py` and `scripts/check_site.py`: the whole website in `site/` |
| `make site-serve` | serves `site/` at `http://127.0.0.1:8787` with `wrangler dev`, the way Cloudflare does: headers, 404 pages, trailing slashes |
| `make site-dry-run` | validates `wrangler.jsonc` against `site/` offline (`wrangler deploy --dry-run`) |

`make site-serve` and `make site-dry-run` run Wrangler through `pnpm dlx` at the exact version
`release.yml` deploys with; nothing is installed. To see the headers of each kind of response:

```sh
make site-serve        # in one terminal
curl -sI http://127.0.0.1:8787/                  # landing page: strict policy, no-cache
curl -sI http://127.0.0.1:8787/docs/install/     # docs policy
curl -sI http://127.0.0.1:8787/img/og.png        # max-age=86400
curl -sI http://127.0.0.1:8787/nope              # 404 with the docs' 404 page
```

`make check` runs `make site`, and `tests/docs/` checks that every image and local link in the
README and the docs pages points at a committed file.

## The landing page

One static HTML page with its stylesheet, a small script, self-hosted fonts and images.
There is no framework and no build step beyond renaming. Edit the files in `website/` and run
`make site`. The page must keep to these rules; `scripts/check_site.py` enforces the first four:

- No inline `<script>`, no `<style>` element, no `style` attribute, no `on…` event handler and no
  `javascript:` URL. The script changes styles only through CSSOM (`el.style.setProperty`), which
  the strict policy allows.
- Nothing is loaded from another origin: fonts, images, scripts and stylesheets are all on
  parlarr.app. The only exception is the Web Analytics beacon, which the build adds (below).
- Donate links go to exactly `https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ`, as
  plain links: no PayPal form, button image or tracking pixel.
- Links into the documentation are root-relative (`/docs/install/#unraid`) and must point at a
  page and heading that exist in the built docs. Renaming a heading in the docs breaks its anchor:
  the check names the link.
- Every word is readable without JavaScript and with reduced motion; the colour sweep, the live
  subtitle demo and the scroll-built specimen only start from content that is already visible.
- The page names only Parlarr and the apps and services it works with. Its subtitle lines are
  invented and the screenshots come from the demo instance, with one exception (brief D18): the
  credited frames in `img/frames/` show real scenes from works that are public domain or under
  CC BY, with the subtitles Parlarr burned into them. Those works' titles and authors appear only
  in the scene credits and alt text on the page, in the captions, credits and alt text of the
  same scenes in the README and on the docs home, and in the rights file next to the images.

Check a visual change in a browser in the light and the dark theme, at about 390 px and 1440 px
wide, and with reduced motion turned on.

**Asset names.** In `website/` the assets have plain names and the page refers to them with
root-relative paths (`/img/review-720.webp`). The build renames every file in `css/`, `js/`,
`fonts/*.woff2` and `img/` to `name.<hash>.ext`, where the hash is the first 10 hex digits of the
file's SHA-256, and rewrites the references in `index.html`, the stylesheet and the script. Docs pages refer to
site images by root-relative `/img/` paths too (the docs home shows `/img/frames/es-1280.jpg`),
and the build rewrites those `src` and `href` values in every built docs page to the hashed
names; such images therefore show only in `make site` or `make site-serve`, not in
`make docs-serve`. A
changed file therefore gets a new URL, and the long cache below is safe. Only `index.html`,
`favicon.ico`, `img/og.png` (social sites fetch it by the absolute URL in `og:image`) and
`fonts/OFL.txt` keep their names.

**Fonts.** Noto Sans (variable roman and italic) and Noto Sans Mono by the Noto Project Authors,
under the SIL Open Font License 1.1, whose text ships as `/fonts/OFL.txt`. They are subsets for
Latin text (French accents and typographic punctuation), made with fonttools through `uv`:

```sh
uv run --no-project --with fonttools --with brotli pyftsubset NotoSans-VF.ttf --flavor=woff2 \
  --layout-features='*' --output-file=website/fonts/noto-sans.woff2 \
  --unicodes='U+0020-007E,U+00A0-00FF,U+0152-0153,U+2013-2014,U+2018-201D,U+2022,U+2026'
```

**Fonts of the language examples.** The section "Which language are you learning?" shows one
invented line each in Spanish, Japanese, Russian, Arabic, Mandarin and English. Their scripts come
from four more faces, each a subset of exactly the characters the page shows in it, with that set
as its `unicode-range`: `noto-sans-ext.woff2` (more Noto Sans: Cyrillic, and Latin letters with
tone marks or macrons such as ǎ and ō, both axes kept), `noto-sans-jp.woff2` (Noto Sans JP),
`noto-sans-sc.woff2` (Noto Sans SC) and `noto-sans-arabic.woff2` (Noto Sans Arabic), the last
three cut at weight 700. None is preloaded, and a browser fetches each only when the page shows
one of its characters; together they add about 22 KB. `:lang(ja)`, `:lang(zh)` and `:lang(ar)`
pick the family. Download the source fonts from the google/fonts repository on GitHub
(`ofl/notosans/NotoSans[wdth,wght].ttf`, `ofl/notosansjp/NotoSansJP[wght].ttf`,
`ofl/notosanssc/NotoSansSC[wght].ttf`, `ofl/notosansarabic/NotoSansArabic[wdth,wght].ttf`) into one
folder, then, after changing any example line:

```sh
uv run --with brotli python scripts/subset_site_fonts.py <folder with the source fonts>
```

It reads `website/index.html`, rewrites the four fonts and sets each `unicode-range` in
`website/css/site.css`; `tests/scripts/test_site.py` fails while the page and the ranges disagree,
or when foreign text has no font or no `lang`. Japanese and Chinese characters are assigned by the
`lang` of the text they are in (`ja`, `zh`), so mark every foreign line with its language, and an
Arabic or Hebrew one with `dir="rtl"`. The licence file lists the copyright of every font shipped.
Each transliteration row must pass Parlarr's own cross-check for the scheme its caption names (a
test runs it); write the line the way the app's library or the model would.

**Images.** The scene frames in `img/frames/` are WebP at 720, 1280 and 1920 px wide (`cwebp -q 85
-m 6 -sharp_yuv -metadata none`) with a 1280 px JPEG fallback (quality 82, metadata stripped).
Every file there needs a complete entry in the rights file `img/frames/CREDITS.md` and a credit
next to the image (title, author, licence linked to its deed, source page, "Subtitles added by
Parlarr"); `scripts/check_no_media.py` fails on a frame without an entry and on an entry that
names a missing file. Each scene links to its 1920 px WebP, because the burned-in glosses are
too small to read in the page on a phone. The screenshots are `docs/screenshots/*.png` as WebP at 720, 1440 and 2160 px
with a 1440 px PNG fallback. The brand files come from `assets/brand/`.

**Social image.** `img/og.png` (1200 × 630) is rendered from `website/og/index.html`. Serve the
folder (`python3 -m http.server -d website`), open `/og/` in a browser with a 1200 × 630 window,
take a screenshot, reduce it to 128 colours (for example with Pillow through `uv run --with
pillow`) and save it as `website/img/og.png`.

## The documentation

The docs are built from `docs/` and `mkdocs.yml` by [Zensical](https://zensical.org), the static
site generator of the Material for MkDocs team. It reads `mkdocs.yml` and renders the Material
theme, so the configuration stays in MkDocs format. The theme loads no web fonts (`font: false`):
the site makes no request to another origin.

### Why Zensical and not MkDocs

The spec names MkDocs with Material for MkDocs. Before the docs were built (build plan proposal
P5), both failed the dependency policy (brief D19) on 2026-11-29:

- MkDocs' last stable release, 1.6.1, is from 2024-08-30. Only 2.0 development releases have
  appeared since, and 2.0 drops the plugin and theme system that Material needs.
- Material for MkDocs is in maintenance mode: its PyPI classifier is "Development Status :: 7 -
  Inactive", and its project links point to Zensical as the successor and migration path.

Zensical is MIT-licensed, maintained by the same team (6,000+ stars, releases every few days),
reads `mkdocs.yml`, and has no unpatched advisories. It is a development-only dependency in the
`docs` dependency group of `pyproject.toml`; nothing of it ships in the Docker image. If the
project ever has to move back to MkDocs, `mkdocs.yml` needs no structural change.

### How the pages are made

- **README sections.** Most guide pages contain one line, `--8<-- "README.md:<section>"`, which
  `pymdownx.snippets` replaces with the text between `<!-- --8<-- [start:<section>] -->` and
  `<!-- --8<-- [end:<section>] -->` in `README.md`. Edit the README, never the page. Inside those
  sections, links must work on GitHub and on the site alike, so they are absolute: link to docs
  pages with `https://parlarr.app/docs/...` URLs and to repository files with
  `https://github.com/signal15/parlarr/blob/main/...` URLs. Keep images outside the sections:
  a relative path works on GitHub but not on the site, and the docs' Content-Security-Policy
  blocks images from other origins (`img-src 'self' data:`).
- **Generated references.** `scripts/gen_docs_reference.py` writes
  `docs/reference/configuration.md` (from `parlarr settings schema --format markdown`),
  `docs/reference/api.md` (from `parlarr openapi`) and the cost table in `README.md` (from
  `translate.cost` with the default price table). After a change to a settings section, a route,
  a response model or the price table, run `make docs-reference` and commit the result.
- **Example frames.** `scripts/render_examples.py` renders `docs/examples/example-inline.*` and
  `example-column.*` from an invented French cue, and `example-column-ar.*` from the invented
  Arabic line of the website (column layout, with its practical transliteration), with the real
  renderer. The `.ass` files need no
  ffmpeg; the PNG frames need ffmpeg with libass (Homebrew's lacks it). On a Mac, render them in
  a built Parlarr image, with the checkout mounted so the current renderer is used:

  ```sh
  docker run --rm --network none --entrypoint python \
    -e PYTHONPATH=/src/backend -v "$PWD:/src:ro" -v "$PWD/docs/examples:/out" \
    <parlarr image> /src/scripts/render_examples.py --out /out
  ```

- **Screenshots.** `docs/screenshots/*.png` come from `scripts/screenshots.ts` against the demo
  instance (`make screenshots`); the README and the docs pages link to them.

## Checks on every pull request (`docs.yml`)

`.github/workflows/docs.yml` runs on every pull request and push to `staging` and `main`. Its job
`docs-build` fails when a generated file is out of date, the strict docs build warns,
`scripts/check_site.py` finds a problem or `wrangler deploy --dry-run` rejects `wrangler.jsonc`.
It uploads the built site as the `website` artifact (kept 7 days) for review. It holds no secret
and deploys nothing.

`scripts/check_site.py` checks, on the built `site/`:

- the landing page rules above (inline code, other origins, Donate links), that no page of the
  site runs an inline script, and that no file of the site names the donation platform the
  project used before;
- every link from the landing page into the site, and every `https://parlarr.app/...` link on
  any page, down to the `#anchor`;
- the Web Analytics beacon: on every page when `CF_WEB_ANALYTICS_TOKEN` is set, on none
  otherwise;
- the headers: for every file of the site and for missing paths, the rules of `_headers` are
  applied the way Cloudflare applies them; each response must get exactly one
  `Content-Security-Policy` and at most one `Cache-Control`, and the landing page its strict
  policy. No policy may allow inline scripts or another origin than Web Analytics.

## Hosting on Cloudflare Workers

The site is the Worker `parlarr-site` with static assets only (`wrangler.jsonc`). Requests for
static assets are free and unlimited on Cloudflare's plans. The configuration:

- `assets.directory: ./site`: the build;
- `not_found_handling: 404-page`: a missing path gets the nearest `404.html`, so under `/docs/`
  the docs' 404 page and elsewhere its copy at `/404.html`, with status 404;
- `html_handling: auto-trailing-slash`: `/docs/install` redirects to `/docs/install/`, and
  `/index.html` to `/`;
- `routes`: `parlarr.app` as a Custom Domain. On the first deploy Cloudflare creates the DNS
  record and the certificate for it. If the zone already has an A, AAAA or CNAME record for
  `parlarr.app`, delete it first, or the deploy fails;
- `workers_dev: false`, `preview_urls: false`: the site has no other address.

### Response headers (`website/_headers`)

| Paths | Headers |
|---|---|
| all | `Strict-Transport-Security: max-age=31536000; includeSubDomains`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, a `Permissions-Policy` that turns off camera, microphone, location, payment, USB and motion sensors, `X-Frame-Options: DENY`, and the docs' Content-Security-Policy |
| `/`, `/index.html` | the landing page's strict policy instead, `Cache-Control: no-cache` (a new deploy shows at once) |
| `/css/*`, `/js/*`, `/fonts/*.woff2`, `/img/*` | `Cache-Control: public, max-age=31536000, immutable` (hashed names) |
| `/img/og.png`, `/fonts/OFL.txt`, `/favicon.ico` | `Cache-Control: public, max-age=86400` (fixed names) |

Everything else keeps Cloudflare's default `Cache-Control: public, max-age=0, must-revalidate`
with an `ETag`.

The landing page's policy is
`default-src 'none'; script-src 'self' https://static.cloudflareinsights.com; style-src 'self';
img-src 'self'; font-src 'self'; connect-src https://cloudflareinsights.com; base-uri 'none';
form-action 'none'; frame-ancestors 'none'`.

The docs' policy allows what the theme needs and nothing more: scripts from the site only, inline
styles (the theme's search adds a `<style>` element at run time), `data:` images (its icons), its
search index and worker from the site, and the Web Analytics beacon. Zensical writes a few small
scripts inline into every page; `scripts/build_site.py` moves each into a file named by its hash
under `/docs/assets/javascripts/inline/` and loads it from the same place in the page, so no page
runs inline code. The theme's configuration, a JSON block (`<script id="__config"
type="application/json">`), becomes a hidden `<div id="__config">` holding the same JSON: the
theme reads it only by that id and its text, and no page keeps an inline `<script>` element.

Cloudflare adds the headers of every rule that matches a path, in file order, and joins two values
of the same header with a comma. A narrower rule therefore comes after the broad one and removes
the header first (`! Content-Security-Policy`) before it sets its own value. `check_site.py` fails
when a response would get two policies.

## Visitor statistics (Cloudflare Web Analytics)

The landing page and every docs page count visits with Cloudflare Web Analytics: no cookies, no
fingerprinting, and the footers say so. The build adds Cloudflare's beacon, one external script
(`https://static.cloudflareinsights.com/beacon.min.js` with the site token in its
`data-cf-beacon` attribute) before `</body>` of every page, only when the repository variable
`CF_WEB_ANALYTICS_TOKEN` is set. The `site` job of `release.yml` passes the variable to the build;
pull requests and local builds have no token and add nothing. Both policies allow the beacon
script and the endpoint it reports to (`https://cloudflareinsights.com`), and no other origin.

To turn it on, once:

1. In the Cloudflare dashboard, open Web Analytics and add a site with the hostname
   `parlarr.app`. Choose the JavaScript snippet (manual setup), not the automatic setup: the build
   adds the beacon itself, and the automatic setup would add a second one. Copy the value of
   `token` from the snippet's `data-cf-beacon` attribute.
2. In GitHub, Settings, Secrets and variables, Actions, Variables: add the repository variable
   `CF_WEB_ANALYTICS_TOKEN` with that value. The next deploy adds the beacon; delete the variable
   to remove it again.

## One-time setup for the deploy

1. **The domain.** `parlarr.app` is registered with Cloudflare Registrar, so its DNS zone is on
   Cloudflare already.
2. **The API token.** Cloudflare dashboard, My Profile, API Tokens, Create Token, template
   **Edit Cloudflare Workers**. Under Account Resources include only the Parlarr account, and under
   Zone Resources only the specific zone `parlarr.app`. Add the permissions **Zone, DNS, Edit** and
   **Zone, Single Redirect, Edit** (for the `www` redirect), and make sure the token has **Zone,
   Zone, Read** (the script and Wrangler look the zone up by name). Optionally give it an expiry
   date, and renew the secret when it expires.
3. **The secrets.** GitHub, Settings, Environments, `publish`, Environment secrets: add
   `CLOUDFLARE_API_TOKEN` (the token) and `CLOUDFLARE_ACCOUNT_ID` (shown on the account's overview
   page in the dashboard). Environment secrets reach only the jobs that run in that environment,
   which its branch and tag rules limit to `main` and `v*` tags (`releasing.md`, One-time setup).
   Without either secret the `site` job warns and deploys nothing.
4. **Publishing on.** The site deploys only while `PUBLISH_ENABLED` is `true`, like the image
   (`releasing.md`).
5. **The first deploy.** Push to `main` or tag a release. The `site` job deploys, Cloudflare
   attaches the custom domain, and `scripts/cf_www_redirect.py` sets up `www`. Then check
   `https://parlarr.app/`, `https://parlarr.app/docs/` and `https://www.parlarr.app/docs/?q=1`
   (it must answer 301 with `Location: https://parlarr.app/docs/?q=1`).

## The `www` redirect (`scripts/cf_www_redirect.py`)

Runs in the `site` job before every deploy and does nothing when everything is in place:

- it looks the zone `parlarr.app` up in the account (or takes `CLOUDFLARE_ZONE_ID` if set);
- it makes sure `www.parlarr.app` has a proxied DNS record: an existing A, AAAA or CNAME record is
  switched to proxied, otherwise it creates a proxied AAAA record to `100::` (the placeholder
  address for a host whose requests Cloudflare answers itself);
- it makes sure the zone's Single Redirects (the entry point ruleset of the
  `http_request_dynamic_redirect` phase) hold its rule: requests with the host `www.parlarr.app`
  get a 301 to `https://parlarr.app` with the same path and query string. It finds the rule by its
  description, `parlarr-site: www.parlarr.app to https://parlarr.app (scripts/cf_www_redirect.py)`,
  creates or updates only that rule, adds it after the existing rules, and never deletes, disables
  or reorders another rule.

It prints each change. To see what it would change without changing anything:

```sh
export CLOUDFLARE_API_TOKEN=... CLOUDFLARE_ACCOUNT_ID=...
python3 scripts/cf_www_redirect.py --dry-run
```

## IndexNow (`scripts/indexnow.py`)

[IndexNow](https://www.indexnow.org/documentation) lets a site tell the participating search
engines about its pages right after they change, instead of waiting for the next crawl. One request
to `https://api.indexnow.org/indexnow` reaches all of them.

- **What:** every URL of `site/sitemap.xml`, in one POST with a JSON body of `host`
  (`parlarr.app`), `key`, `keyLocation` (the key file's URL) and `urlList`. There is no change
  detection: the site has about twenty pages and deploys a few times a week.
- **When:** in the `site` job, right after "Deploy to Cloudflare Workers", on pushes to `main` only
  and with the same Cloudflare condition as the deploy. A `v*` tag deploys the same pages again a
  few minutes later, so it sends nothing. The step gets no secret.
- **Answers:** 200 and 202 (the engine has not checked the key file yet) count as success. Any
  other status, a network error or a timeout prints a `::warning::` with the reason; so does a
  sitemap URL outside `https://parlarr.app/`, which is refused before any request. The script
  always exits 0, so IndexNow never fails a release.
- **The key** is the `KEY` constant in `scripts/indexnow.py`, the only place it lives.
  `scripts/build_site.py` writes it to `site/<key>.txt`, which covers every URL of the host, and
  `scripts/check_site.py` checks that file. The key is not a secret: it only shows that the request
  comes from whoever controls the site.
- **Changing the key:** generate a new one (8 to 128 characters of `a-z`, `A-Z`, `0-9` and `-`;
  for example `python3 -c "import secrets; print(secrets.token_hex(16))"`) and replace `KEY`. The
  file name follows the key, so the next deploy serves the new file, and the engines check it on
  the next request.

## Deploys and rollback

Every push to `main` and every `v*` tag deploys a new version of the Worker when publishing is on;
pull requests never deploy. To go back to the previous version, run Wrangler from the repository
root (`wrangler.jsonc` names the Worker) with the token and the account ID in the environment:

```sh
export CLOUDFLARE_API_TOKEN=... CLOUDFLARE_ACCOUNT_ID=...
pnpm dlx wrangler@4.170.0 deployments list                 # the versions, newest first
pnpm dlx wrangler@4.170.0 rollback                         # back to the previous version
pnpm dlx wrangler@4.170.0 rollback <version-id> -m "why"   # or to a chosen one
```

The dashboard does the same: Workers & Pages, `parlarr-site`, Deployments. A rollback lasts until
the next deploy, so fix `main` before the next push. Wrangler needs a token with Workers edit
rights for this; the deploy token above has them.
