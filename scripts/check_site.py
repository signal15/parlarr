#!/usr/bin/env python3
"""Check the built website (scripts/build_site.py) before it is published. Stdlib only.

    uv run --locked python scripts/check_site.py [site]

- No page runs an inline script. The landing page also has no <style> element, style
  attribute, event handler or javascript: URL, and loads nothing from another origin (the
  Cloudflare Web Analytics beacon is the one allowed script). Every Donate link goes to the
  PayPal donation page. No page, script or stylesheet of the site names the donation platform
  the project used before. The landing page, the 404 page and the docs home link the source
  repository; their footers link the privacy page.
- Every link into the site (/... or https://parlarr.app/... on any page)
  resolves to a built file and, with a #fragment, to an element id on that page; so does every
  image the pages load from the site (img src and srcset).
- sitemap.xml parses and lists the landing page; every URL in it is a built page of the site
  and none appears twice. robots.txt names that sitemap.
- The IndexNow key file (scripts/indexnow.py) is at the site root and holds exactly the key.
- The beacon is on every page when CF_WEB_ANALYTICS_TOKEN is set, and on none otherwise.
- _headers gives every response exactly one Content-Security-Policy and at most one
  Cache-Control, and the landing page its strict policy; no policy allows inline scripts or
  another origin than Web Analytics.

Prints one line per problem and exits 1 if there is any.
"""

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from indexnow import KEY, KEY_FILE

ROOT = Path(__file__).resolve().parents[1]
SITE_URL = "https://parlarr.app"
PAYPAL = "https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ"
BEACON_SRC = "https://static.cloudflareinsights.com/beacon.min.js"
PRIVACY = "/docs/privacy/"
REPOSITORY = "https://github.com/signal15/parlarr"
# The only sources outside the site a policy may name, each in its directive: the Web Analytics
# beacon and the endpoint it reports to, and data: images (the docs theme's icons).
ALLOWED_SOURCES = {
    ("script-src", "https://static.cloudflareinsights.com"),
    ("connect-src", "https://cloudflareinsights.com"),
    ("img-src", "data:"),
}
LOADING_LINKS = {"stylesheet", "icon", "preload", "modulepreload", "apple-touch-icon", "mask-icon"}
# The donation platform the project no longer uses, written in two parts so that a search of the
# repository for its name finds nothing.
RETIRED = "pat" + "reon"
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
ROBOTS_SITEMAP = f"Sitemap: {SITE_URL}/sitemap.xml"
TEXT_FILES = {".html", ".css", ".js", ".json", ".xml", ".txt", ".svg"}


class Page(HTMLParser):
    """The parts of a page the checks need: every start tag, element ids, scripts, links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.ids: set[str] = set()
        self.scripts: list[tuple[dict[str, str], str]] = []  # (attributes, inline body)
        self.links: list[tuple[str, str]] = []  # (href, text)
        self.footer_links: list[str] = []  # hrefs inside <footer> elements
        self._footers = 0
        self._script: dict[str, str] | None = None
        self._body: list[str] = []
        self._link: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        self.tags.append((tag, values))
        if "id" in values:
            self.ids.add(values["id"])
        if tag == "footer":
            self._footers += 1
        if tag == "script":
            self._script, self._body = values, []
        elif tag == "a" and "href" in values:
            self._link, self._text = values["href"], []

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            self._body.append(data)
        if self._link is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script is not None:
            self.scripts.append((self._script, "".join(self._body)))
            self._script = None
        elif tag == "a" and self._link is not None:
            self.links.append((self._link, " ".join("".join(self._text).split())))
            if self._footers:
                self.footer_links.append(self._link)
            self._link = None
        elif tag == "footer" and self._footers:
            self._footers -= 1


@cache
def parse(path: Path) -> Page:
    page = Page()
    page.feed(path.read_text(encoding="utf-8"))
    page.close()
    return page


def same_site(url: str) -> bool:
    if url.startswith("//"):
        return False
    return url.startswith(SITE_URL + "/") or url == SITE_URL or not re.match(r"[a-z][\w+.-]*:", url)


def landing_problems(site: Path) -> list[str]:
    page = parse(site / "index.html")
    problems = []
    for tag, attrs in page.tags:
        if tag in {"style", "iframe", "embed", "object"}:
            problems.append(f"index.html: <{tag}> element")
        for name, value in attrs.items():
            if name.startswith("on"):
                problems.append(f"index.html: <{tag} {name}=...> event handler attribute")
            elif name == "style":
                problems.append(f"index.html: <{tag} style=...> attribute")
            elif value.strip().lower().startswith("javascript:"):
                problems.append(f"index.html: <{tag} {name}> has a javascript: URL")
        loads = [attrs[a] for a in ("src", "poster", "data") if a in attrs]
        loads += [u.split()[0] for u in attrs.get("srcset", "").split(",") if u.strip()]
        if tag == "link" and LOADING_LINKS & set(attrs.get("rel", "").split()):
            loads.append(attrs.get("href", ""))
        for url in loads:
            if not same_site(url) and not (tag == "script" and url == BEACON_SRC):
                problems.append(f"index.html: <{tag}> loads {url} from another origin")
    for css in sorted(site.glob("css/*.css")):
        for url in re.findall(r"url\(\s*['\"]?([^'\")]+)", css.read_text(encoding="utf-8")):
            if not same_site(url):
                problems.append(f"{css.relative_to(site)}: loads {url} from another origin")
    donate = [h for h, text in page.links if "donate" in text.lower() or "paypal.com" in h]
    if not donate:
        problems.append("index.html: no Donate link")
    problems += [f"index.html: a Donate link goes to {h}" for h in donate if h != PAYPAL]
    return problems


def privacy_problems(site: Path) -> list[str]:
    """The privacy page link in the footer: the landing page's footer nav and the docs theme's
    footer (the copyright text of mkdocs.yml) on the 404 page and the docs pages."""
    return [
        f"{name}: no link to {PRIVACY} in the footer"
        for name in ("index.html", "404.html", "docs/index.html")
        if not (site / name).is_file() or PRIVACY not in parse(site / name).footer_links
    ]


def repository_problems(site: Path) -> list[str]:
    """The GitHub link: the landing page's navs and the docs theme's footer (issue #122)."""
    return [
        f"{name}: no link to {REPOSITORY}"
        for name in ("index.html", "404.html", "docs/index.html")
        if not (site / name).is_file() or REPOSITORY not in dict(parse(site / name).links)
    ]


def retired_problems(site: Path) -> list[str]:
    return [
        f"{path.relative_to(site)}: names {RETIRED.capitalize()}"
        for path in sorted(site.rglob("*"))
        if path.suffix in TEXT_FILES and RETIRED in path.read_text("utf-8", "replace").lower()
    ]


def inline_script_problems(site: Path) -> list[str]:
    """Script elements without src. Only JSON-LD is allowed inline: the browser never runs it."""
    return [
        f"{path.relative_to(site)}: inline script {body.strip()[:40]!r}"
        for path in sorted(site.rglob("*.html"))
        for attrs, body in parse(path).scripts
        if "src" not in attrs and attrs.get("type") != "application/ld+json"
    ]


def resolve(site: Path, path: str) -> Path | None:
    """The file the host serves for a path (directories serve index.html, as on Cloudflare)."""
    target = site / unquote(path).lstrip("/")
    if path.endswith("/") or target.is_dir():
        target = target / "index.html"
    return target if target.is_file() else None


def link_problems(site: Path) -> list[str]:
    problems = []
    landing = site / "index.html"
    for page_path in sorted(site.rglob("*.html")):
        page = parse(page_path)
        for href, _ in page.links:
            if page_path == landing and href.startswith("#"):
                if href[1:] and href[1:] not in page.ids:
                    problems.append(f"index.html: {href} has no target on the page")
                continue
            if href.startswith(SITE_URL + "/"):
                href = href.removeprefix(SITE_URL)
            elif not (href.startswith("/") and not href.startswith("//")):
                continue
            parts = urlsplit(href)
            target = resolve(site, parts.path)
            where = page_path.relative_to(site)
            if target is None:
                problems.append(f"{where}: {href} is not a page of the site")
            elif parts.fragment and parts.fragment not in parse(target).ids:
                problems.append(f"{where}: {href} has no #{parts.fragment} on that page")
        for tag, attrs in page.tags:  # and every image from the site resolves to a built file
            images = [attrs["src"]] if tag == "img" and "src" in attrs else []
            images += [u.split()[0] for u in attrs.get("srcset", "").split(",") if u.strip()]
            for url in images:
                path = url.removeprefix(SITE_URL)
                if path.startswith("/") and not path.startswith("//") and not resolve(site, path):
                    problems.append(
                        f"{page_path.relative_to(site)}: image {url} is not in the site"
                    )
    return problems


def sitemap_problems(site: Path) -> list[str]:
    problems = []
    try:
        root = ET.parse(site / "sitemap.xml").getroot()  # noqa: S314 (our own build output)
    except (OSError, ET.ParseError) as error:
        problems.append(f"sitemap.xml: cannot be read ({error})")
    else:
        if root.tag != SITEMAP_NS + "urlset":
            problems.append("sitemap.xml: is not a sitemaps.org <urlset>")
        urls = [(loc.text or "").strip() for loc in root.iter(SITEMAP_NS + "loc")]
        if SITE_URL + "/" not in urls:
            problems.append(f"sitemap.xml: does not list {SITE_URL}/")
        seen: set[str] = set()
        for url in urls:
            if url in seen:
                problems.append(f"sitemap.xml: {url} is listed twice")
            seen.add(url)
            if not url.startswith(SITE_URL + "/"):
                problems.append(f"sitemap.xml: {url} is outside {SITE_URL}/")
            elif resolve(site, urlsplit(url).path) is None:
                problems.append(f"sitemap.xml: {url} is not a page of the site")
    robots = site / "robots.txt"
    if not robots.is_file():
        problems.append("robots.txt is missing")
    elif ROBOTS_SITEMAP not in robots.read_text(encoding="utf-8").splitlines():
        problems.append(f"robots.txt: no line {ROBOTS_SITEMAP!r}")
    return problems


def indexnow_problems(site: Path) -> list[str]:
    path = site / KEY_FILE
    if not path.is_file():
        return [f"{KEY_FILE} (the IndexNow key file) is missing"]
    if path.read_bytes() != KEY.encode():
        return [f"{KEY_FILE}: does not hold exactly the IndexNow key (and no newline)"]
    return []


def beacon_problems(site: Path, token: str) -> list[str]:
    problems = []
    for page_path in sorted(site.rglob("*.html")):
        beacons = [a for a, _ in parse(page_path).scripts if a.get("src") == BEACON_SRC]
        where = page_path.relative_to(site)
        if not token and beacons:
            problems.append(f"{where}: Web Analytics beacon without CF_WEB_ANALYTICS_TOKEN")
        elif token and len(beacons) != 1:
            problems.append(f"{where}: {len(beacons)} Web Analytics beacons, expected 1")
        elif token and json.loads(beacons[0].get("data-cf-beacon", "{}")).get("token") != token:
            problems.append(f"{where}: the beacon does not carry CF_WEB_ANALYTICS_TOKEN")
    return problems


Rules = list[tuple[str, list[tuple[str, str, str]]]]


def parse_headers(text: str) -> Rules:
    """The rules of a Cloudflare _headers file: (pattern, [("set"|"detach", name, value)])."""
    rules: Rules = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            rules.append((line.strip(), []))
        elif line.strip().startswith("!"):
            rules[-1][1].append(("detach", line.strip()[1:].strip().lower(), ""))
        else:
            name, _, value = line.strip().partition(":")
            rules[-1][1].append(("set", name.strip().lower(), value.strip()))
    return rules


def headers_for(rules: Rules, path: str) -> dict[str, list[str]]:
    """What Cloudflare sends for a path: every matching rule in file order adds its headers (two
    values of one header end up joined with a comma) and "! Name" removes what came before."""
    sent: dict[str, list[str]] = {}
    for pattern, ops in rules:
        regex = re.escape(pattern).replace(r"\*", ".*")
        regex = re.sub(r":[A-Za-z]\w*", "[^/]+", regex)
        if not re.fullmatch(regex, path):
            continue
        for op, name, value in ops:
            if op == "detach":
                sent.pop(name, None)
            else:
                sent.setdefault(name, []).append(value)
    return sent


def policy(value: str) -> dict[str, list[str]]:
    directives = [part.split() for part in value.split(";") if part.strip()]
    return {d[0]: d[1:] for d in directives}


def header_problems(site: Path) -> list[str]:
    if not (site / "_headers").is_file():
        return ["_headers is missing"]
    rules = parse_headers((site / "_headers").read_text(encoding="utf-8"))
    paths = {"/", "/nope", "/docs/nope"}
    for path in site.rglob("*"):
        if path.is_file() and path.name != "_headers":
            rel = "/" + path.relative_to(site).as_posix()
            paths.add(rel.removesuffix("index.html") if path.name == "index.html" else rel)
    problems = []
    for path in sorted(paths):
        sent = headers_for(rules, path)
        csp, cache_control = sent.get("content-security-policy", []), sent.get("cache-control", [])
        if len(csp) != 1:
            problems.append(f"_headers: {path} gets {len(csp)} Content-Security-Policy headers")
            continue
        if len(cache_control) > 1:
            problems.append(f"_headers: {path} gets {len(cache_control)} Cache-Control headers")
        for name in ("strict-transport-security", "x-content-type-options", "referrer-policy"):
            if len(sent.get(name, [])) != 1:
                problems.append(f"_headers: {path} lacks a single {name}")
        directives = policy(csp[0])
        for directive, sources in directives.items():
            for source in sources:
                other = source.startswith(("http:", "https:", "*", "data:", "blob:"))
                if other and (directive, source) not in ALLOWED_SOURCES:
                    problems.append(f"_headers: {path} allows {source} in {directive}")
        scripts = directives.get("script-src", directives.get("default-src", []))
        if "'unsafe-inline'" in scripts or any(s.startswith("'sha") for s in scripts):
            problems.append(f"_headers: {path} allows inline scripts")
        if directives.get("frame-ancestors") != ["'none'"]:
            problems.append(f"_headers: {path} may be framed (frame-ancestors is not 'none')")
        if path in {"/", "/index.html"}:
            strict = directives.get("default-src") == ["'none'"] and "'unsafe-inline'" not in csp[0]
            if not strict or cache_control != ["no-cache"]:
                problems.append(f"_headers: {path} lacks the landing page's strict policy")
    return problems


def check(site: Path, token: str = "") -> list[str]:
    if not (site / "index.html").is_file() or not (site / "docs" / "index.html").is_file():
        return [f"{site} holds no built website: run `make site`"]
    parse.cache_clear()
    return (
        landing_problems(site)
        + privacy_problems(site)
        + repository_problems(site)
        + inline_script_problems(site)
        + retired_problems(site)
        + link_problems(site)
        + sitemap_problems(site)
        + indexnow_problems(site)
        + beacon_problems(site, token)
        + header_problems(site)
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("site", nargs="?", type=Path, default=ROOT / "site")
    args = parser.parse_args(argv)
    problems = check(args.site, os.environ.get("CF_WEB_ANALYTICS_TOKEN", "").strip())
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"check_site: {len(problems)} problem(s)" if problems else "check_site: the site is fine")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
