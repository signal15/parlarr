#!/usr/bin/env python3
"""Build the website of https://parlarr.app into site/ (docs/maintainers/docs-site.md).

The documentation comes first, from Zensical, into site/docs/; this script adds the rest:

    uv run --locked --group docs zensical build --strict    # the docs, into site/docs/
    uv run --locked python scripts/build_site.py            # everything else, into site/

- the landing page from website/ at /, with content-hashed asset names (name.<hash>.ext, the first
  10 hex digits of the file's SHA-256) so they can be cached for a year: everything in css/, js/,
  fonts/*.woff2 and img/ (with its subfolders) except img/og.png, which social sites fetch by its
  absolute URL. The references in index.html, the stylesheet and the script are rewritten, and
  so are the src and href values under /img/ in the docs pages (the docs home shows the scene
  frames). The frames' rights file (img/frames/CREDITS.md) stays in the repository;
- the Unraid template and its icon at /unraid/;
- the docs theme's small inline scripts moved into files and its JSON configuration into a hidden
  element, so that no page has an inline <script>;
- the documentation's 404 page at /404.html as well, for missing paths outside /docs/;
- the response headers (website/_headers);
- one sitemap for the whole site at /sitemap.xml: the landing page first, then every page of the
  sitemap Zensical writes for the docs (site/docs/sitemap.xml, which stays as it is), in its order;
- website/robots.txt, unchanged, at /robots.txt: it allows all crawlers and names the sitemap;
- the IndexNow key file at /<key>.txt, holding the key of scripts/indexnow.py and nothing else
  (no trailing newline); the release workflow runs that script after each deploy from main;
- the Cloudflare Web Analytics beacon in every page, only when CF_WEB_ANALYTICS_TOKEN is set.

Stdlib only. scripts/check_site.py checks the result.
"""

import argparse
import hashlib
import html
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from indexnow import KEY, KEY_FILE

ROOT = Path(__file__).resolve().parents[1]
WEBSITE = ROOT / "website"
# What the landing page puts at the site root; the docs build must not write any of these.
PAGE = ("index.html", "favicon.ico", "css", "js", "fonts", "img")
# Served path -> repository file. The Unraid template's TemplateURL and Icon point here.
EXTRA = {
    "unraid/parlarr.xml": ROOT / "docker" / "unraid" / "parlarr.xml",
    "unraid/parlarr-icon-512.png": ROOT / "assets" / "brand" / "png" / "parlarr-icon-512.png",
}
BEACON_SRC = "https://static.cloudflareinsights.com/beacon.min.js"
BEACON = re.compile(r'\n?<script defer src="' + re.escape(BEACON_SRC) + r'"[^>]*></script>')
# Zensical writes a few small scripts inline into every page. They move into files named by their
# hash, so the docs policy allows scripts from the site only; a classic <script src> without async
# or defer runs at the same point as the inline code did. The theme's configuration
# (<script id="__config" type="application/json">) becomes a hidden <div id="__config"> holding the
# same JSON, HTML-escaped: the theme reads it only through its id and textContent, and the page
# then has no inline <script> element at all.
INLINE_SCRIPT = re.compile(r"<script>(.*?)</script>", re.S)
THEME_CONFIG = re.compile(r'<script id="__config" type="application/json">(.*?)</script>', re.S)
THEME_SCRIPTS = "docs/assets/javascripts/inline"
DOCS_IMG_REF = re.compile(r'((?:src|href)=")(/img/[^"]+)"')
SITE_URL = "https://parlarr.app/"
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def beacon(token: str) -> str:
    """The Web Analytics snippet: one external script, its site token in a data attribute."""
    data = f'{{"token": "{token}"}}'
    return f"<script defer src=\"{BEACON_SRC}\" data-cf-beacon='{data}'></script>"


def _hashed(path: Path) -> Path:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:10]
    return path.with_name(f"{path.stem}.{digest}{path.suffix}")


def landing(out: Path) -> int:
    """Copy the landing page to the site root with hashed asset names; return how many."""
    for name in PAGE:
        src = WEBSITE / name
        if src.is_dir():
            # img/frames/CREDITS.md is the frames' rights record in the repository; the page
            # credits each frame next to it.
            shutil.copytree(src, out / name, ignore=shutil.ignore_patterns("*.md"))
        else:
            shutil.copy2(src, out / name)
    names: dict[str, str] = {}  # "/img/x.svg" -> "/img/x.<hash>.svg"

    def rename(path: Path) -> None:
        new = _hashed(path)
        path.rename(new)
        names["/" + path.relative_to(out).as_posix()] = "/" + new.relative_to(out).as_posix()

    def rewrite(path: Path) -> None:
        text = path.read_text(encoding="utf-8")
        for old, new in names.items():
            # Absolute references (/img/x.svg) and the stylesheet's relative ones (../fonts/x.woff2)
            pattern = r"(?<![\w.-])(\.\.)?" + re.escape(old) + r"(?![\w.-])"
            text = re.sub(pattern, lambda m, new=new: (m[1] or "") + new, text)
        path.write_text(text, encoding="utf-8")

    images = [p for p in (out / "img").rglob("*") if p.is_file()]
    for path in sorted([*images, *(out / "fonts").glob("*.woff2")]):
        if path.name != "og.png":
            rename(path)
    for path in (out / "css" / "site.css", out / "js" / "site.js"):
        rewrite(path)
        rename(path)
    rewrite(out / "index.html")
    # Docs pages show the scene frames by their plain root-relative names (/img/frames/x.jpg):
    # rewrite those src and href values to the hashed names, never the text of a page.
    for page in sorted((out / "docs").rglob("*.html")):
        text = page.read_text(encoding="utf-8")
        text = DOCS_IMG_REF.sub(lambda m: m[1] + names.get(m[2], m[2]) + '"', text)
        page.write_text(text, encoding="utf-8")
    html = (out / "index.html").read_text(encoding="utf-8")
    refs = re.findall(
        r'(?:src|href|content)="(?:https://parlarr\.app)?(/(?:img|css|js|fonts)/[^"#?]+)"', html
    )
    refs += [u.split()[0] for s in re.findall(r'srcset="([^"]+)"', html) for u in s.split(",")]
    missing = sorted({u for u in refs if not (out / u.lstrip("/")).is_file()})
    if missing:
        raise SystemExit(f"website/index.html: unresolved references: {missing}")
    return len(names)


def move_inline_scripts(docs: Path) -> int:
    """Replace each inline script of the docs pages with a file and the theme's configuration with
    a hidden element; return how many script files are new."""
    folder = docs.parent / THEME_SCRIPTS
    written = 0

    def move(match: re.Match[str]) -> str:
        nonlocal written
        target = folder / f"{hashlib.sha256(match[1].encode()).hexdigest()[:10]}.js"
        if not target.exists():
            folder.mkdir(parents=True, exist_ok=True)
            target.write_text(match[1], encoding="utf-8")
            written += 1
        return f'<script src="/{THEME_SCRIPTS}/{target.name}"></script>'

    for page in sorted(docs.rglob("*.html")):
        text = page.read_text(encoding="utf-8")
        text = THEME_CONFIG.sub(
            lambda m: f'<div id="__config" hidden>{html.escape(m[1], quote=False)}</div>', text
        )
        page.write_text(INLINE_SCRIPT.sub(move, text), encoding="utf-8")
    return written


def set_beacon(out: Path, token: str) -> int:
    """Put the beacon before </body> of every page (or take it out without a token, so a rebuild
    without the token never keeps one from before); return how many pages carry it."""
    pages = sorted(out.rglob("*.html"))
    for page in pages:
        text = BEACON.sub("", page.read_text(encoding="utf-8"))
        if token:
            if text.count("</body>") != 1:
                raise SystemExit(f"{page.relative_to(out)}: expected exactly one </body>")
            text = text.replace("</body>", beacon(token) + "\n</body>")
        page.write_text(text, encoding="utf-8")
    return len(pages) if token else 0


def sitemap(out: Path) -> int:
    """Write site/sitemap.xml: the landing page, then the docs pages of Zensical's sitemap in its
    order without duplicates (<loc> only: Zensical writes no lastmod); return how many URLs."""
    docs_map = out / "docs" / "sitemap.xml"
    if not docs_map.is_file():
        raise SystemExit(f"{docs_map} is missing: the docs build writes it (make site)")
    tree = ET.parse(docs_map)  # noqa: S314 (written by our own docs build, not untrusted input)
    locs = [(loc.text or "").strip() for loc in tree.iter(f"{{{SITEMAP_NS}}}loc")]
    if not any(locs):
        raise SystemExit(f"{docs_map} lists no page")
    urls = list(dict.fromkeys([SITE_URL, *filter(None, locs)]))
    entries = "".join(f"  <url><loc>{html.escape(url)}</loc></url>\n" for url in urls)
    head = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="{SITEMAP_NS}">\n'
    (out / "sitemap.xml").write_text(head + entries + "</urlset>\n", encoding="utf-8")
    return len(urls)


def build(out: Path, token: str = "") -> None:
    docs = out / "docs"
    if not (docs / "index.html").is_file() or not (docs / "404.html").is_file():
        raise SystemExit(
            f"{docs} has no built documentation: run `zensical build --strict` first (make site)"
        )
    if token and not re.fullmatch(r"[0-9A-Za-z]{16,64}", token):
        raise SystemExit("CF_WEB_ANALYTICS_TOKEN is not a Web Analytics site token")
    for entry in out.iterdir():  # a previous build's landing page, keep the fresh docs
        if entry.name == "docs":
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    hashed = landing(out)
    moved = move_inline_scripts(docs)
    for served, src in EXTRA.items():
        (out / served).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out / served)
    # Missing paths outside /docs/ get the docs' 404 page too: it links its assets under /docs/.
    not_found = (docs / "404.html").read_text(encoding="utf-8")
    if re.search(r'(?:href|src)="\.', not_found):
        raise SystemExit("site/docs/404.html uses relative links: set site_url in mkdocs.yml")
    (out / "404.html").write_text(not_found, encoding="utf-8")
    pages = set_beacon(out, token)
    shutil.copy2(WEBSITE / "_headers", out / "_headers")
    shutil.copy2(WEBSITE / "robots.txt", out / "robots.txt")
    (out / KEY_FILE).write_bytes(KEY.encode())
    urls = sitemap(out)
    print(f"{out}: landing page with {hashed} hashed assets, docs under /docs/, Unraid template")
    print(f"sitemap.xml: {urls} URLs (the landing page and the docs), robots.txt")
    print(f"IndexNow key file: /{KEY_FILE}")
    print(f"docs: {moved} inline theme scripts moved into {THEME_SCRIPTS}/")
    print(f"Web Analytics beacon in {pages} pages" if token else "Web Analytics: off (no token)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "site", help="build directory")
    args = parser.parse_args(argv)
    build(args.out, os.environ.get("CF_WEB_ANALYTICS_TOKEN", "").strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
