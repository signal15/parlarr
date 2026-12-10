#!/usr/bin/env python3
"""Tell the search engines that take part in IndexNow about every page of https://parlarr.app
(docs/maintainers/docs-site.md). Stdlib only.

    uv run --locked python scripts/indexnow.py [site]

Reads site/sitemap.xml and sends all of its URLs in one POST to api.indexnow.org, which shares
them with every participating engine. The key below is the one place the site's key lives:
scripts/build_site.py writes it to site/<key>.txt (IndexNow's key file at the root of the host)
and scripts/check_site.py checks that file. The key is not a secret: it only shows that the
request comes from whoever controls the site.

200 and 202 (the key file is not verified yet) count as success. Any other answer, a network
error, a malformed answer or a timeout prints a GitHub Actions warning, and so does a sitemap URL
outside the site, which is refused before any request. The script always exits 0: a release never
fails because of IndexNow.
"""

import argparse
import http.client
import json
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

KEY = "be6ed76cf1c1a4546a89e29c9a15447f"
KEY_FILE = f"{KEY}.txt"  # served at the site root
HOST = "parlarr.app"
SITE_URL = f"https://{HOST}/"
ENDPOINT = "https://api.indexnow.org/indexnow"
USER_AGENT = "parlarr-site-indexnow (+https://parlarr.app/)"
TIMEOUT = 30
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
ROOT = Path(__file__).resolve().parents[1]


def sitemap_urls(sitemap: Path) -> list[str]:
    tree = ET.parse(sitemap)  # noqa: S314 (written by our own build, not untrusted input)
    return [(loc.text or "").strip() for loc in tree.iter(f"{SITEMAP_NS}loc")]


def submit(urls: list[str]) -> str | None:
    """POST the URLs; return None on success, otherwise the warning to print."""
    outside = [url for url in urls if not url.startswith(SITE_URL)]
    if outside or not urls:
        return f"not sent: the sitemap lists no URL or URLs outside {SITE_URL}: {outside}"
    body = {"host": HOST, "key": KEY, "keyLocation": SITE_URL + KEY_FILE, "urlList": urls}
    request = urllib.request.Request(
        ENDPOINT,
        method="POST",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 (fixed https URL)
            status = response.status
    except urllib.error.HTTPError as err:
        err.close()
        status = err.code
    except (OSError, http.client.HTTPException) as err:
        # URLError, a timeout, a dropped connection, or a malformed answer (BadStatusLine,
        # LineTooLong, IncompleteRead), which http.client does not raise as OSError.
        return f"request failed: {type(err).__name__}: {getattr(err, 'reason', err)}"
    print(f"indexnow: {len(urls)} URLs sent, HTTP {status}")
    return None if status in (200, 202) else f"HTTP {status}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("site", nargs="?", type=Path, default=ROOT / "site")
    args = parser.parse_args(argv)
    try:
        warning = submit(sitemap_urls(args.site / "sitemap.xml"))
    except (OSError, ET.ParseError) as err:
        warning = f"sitemap.xml cannot be read ({err})"
    if warning:
        print(f"::warning::IndexNow: {warning} (docs/maintainers/docs-site.md)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
