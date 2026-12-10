"""The website build and its checks: scripts/build_site.py, scripts/check_site.py, website/_headers
and wrangler.jsonc (issue #93). The docs are a small synthetic tree here; docs.yml runs both
scripts on the real Zensical build."""

import hashlib
import html
import importlib.util
import json
import re
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from types import ModuleType

import pytest

from parlarr.transliterate import registry

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "0123456789abcdef0123456789abcdef"
PAYPAL = "https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ"
THEME_SCRIPT = 'var palette=__md_get("__palette")'
REPOSITORY = "https://github.com/signal15/parlarr"
# The docs theme's footer on every page: the social link of mkdocs.yml (extra.social).
THEME_SOCIAL = f'<a href="{REPOSITORY}" target="_blank" rel="noopener" title="GitHub">'
# The copyright text of mkdocs.yml, which the theme puts in the same footer.
THEME_PRIVACY = '<div class="md-copyright"><a href="/docs/privacy/">Privacy</a></div>'
# The XML namespace of the sitemap protocol, used to parse sitemap.xml.
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# build_site and check_site import the IndexNow key from scripts/indexnow.py, which Python finds
# next to them when they run as scripts; here the scripts folder has to be on the path.
sys.path.insert(0, str(ROOT / "scripts"))
build_site = load("build_site")
check_site = load("check_site")


def docs_page(ids: set[str]) -> str:
    headings = "".join(f'<h2 id="{i}">{i}</h2>' for i in sorted(ids))
    return (
        '<!doctype html><html><head><link rel="stylesheet" href="/docs/assets/main.css">'
        f"<script>{THEME_SCRIPT}</script></head><body>{headings}<footer>{THEME_PRIVACY}"
        f"{THEME_SOCIAL}<svg></svg></a></footer>"
        '<script id="__config" type="application/json">{"base": "/docs", "x": "a<b&c"}</script>'
        "</body></html>\n"
    )


def fake_docs(site: Path) -> None:
    """A docs build with every page and anchor the landing page links to."""
    landing = check_site.Page()
    landing.feed((ROOT / "website" / "index.html").read_text(encoding="utf-8"))
    pages: dict[str, set[str]] = {}
    for href, _ in landing.links:
        if href.startswith("/docs/"):
            path, _, fragment = href.partition("#")
            pages.setdefault(path, set()).update({fragment} - {""})
    for path, ids in pages.items():
        target = site / path.lstrip("/") / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(docs_page(ids), encoding="utf-8")
    (site / "docs" / "404.html").write_text(docs_page({"not-found"}), encoding="utf-8")
    docs_sitemap(site, [f"https://parlarr.app{path}" for path in pages])


def docs_sitemap(site: Path, urls: list[str]) -> None:
    """The sitemap Zensical writes for the docs: <loc> only, in the sitemaps.org namespace."""
    entries = "".join(f"<url><loc>{url}</loc></url>" for url in urls)
    (site / "docs" / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="{SITEMAP_NS}">{entries}</urlset>',
        encoding="utf-8",
    )


def sitemap_urls(site: Path) -> list[str]:
    root = ET.parse(site / "sitemap.xml").getroot()  # noqa: S314 (our own build output)
    assert root.tag == f"{{{SITEMAP_NS}}}urlset"
    return [loc.text or "" for loc in root.iter(f"{{{SITEMAP_NS}}}loc")]


@pytest.fixture
def site(tmp_path: Path) -> Path:
    out = tmp_path / "site"
    fake_docs(out)
    build_site.build(out)
    return out


def test_build_puts_the_landing_page_at_the_root_next_to_the_docs(site: Path) -> None:
    html = (site / "index.html").read_text(encoding="utf-8")
    css = [p.name for p in (site / "css").iterdir()]
    assert len(css) == 1 and re.fullmatch(r"site\.[0-9a-f]{10}\.css", css[0])
    assert f'href="/css/{css[0]}"' in html and "/css/site.css" not in html
    for font in (site / "fonts").glob("*.woff2"):
        digest = hashlib.sha256(font.read_bytes()).hexdigest()[:10]
        assert font.name.endswith(f".{digest}.woff2")
        assert font.name in (site / "css" / css[0]).read_text(encoding="utf-8")
    # fixed names: social sites fetch og.png by URL, the licence and the favicon by name
    assert (site / "img" / "og.png").is_file() and (site / "fonts" / "OFL.txt").is_file()
    assert (site / "favicon.ico").is_file()
    assert {p.name for p in site.iterdir()} == {
        "index.html", "favicon.ico", "css", "js", "fonts", "img", "docs", "unraid", "404.html",
        "_headers", "sitemap.xml", "robots.txt", "be6ed76cf1c1a4546a89e29c9a15447f.txt",
    }  # fmt: skip
    assert (site / "docs" / "install" / "index.html").is_file()
    # The frames keep their folder and get hashed names; their rights file stays in the repository.
    frames = sorted(p.name for p in (site / "img" / "frames").iterdir())
    assert len(frames) == 12 and all(
        re.fullmatch(r"\w\w-\d+\.[0-9a-f]{10}\.(webp|jpg)", n) for n in frames
    )
    jpg = next(n for n in frames if n.startswith("es-1280.") and n.endswith(".jpg"))
    assert not list(site.rglob("*.md")) and f'src="/img/frames/{jpg}"' in html


def test_unraid_template_and_icon_are_published_where_the_template_points(site: Path) -> None:
    template = (ROOT / "docker" / "unraid" / "parlarr.xml").read_text(encoding="utf-8")
    for tag in ("TemplateURL", "Icon"):
        match = re.search(rf"<{tag}>https://parlarr\.app/([^<]+)</{tag}>", template)
        assert match, tag
        served = site / match[1]
        assert served.read_bytes() == build_site.EXTRA[match[1]].read_bytes()


def test_missing_paths_outside_the_docs_get_the_docs_404_page(site: Path) -> None:
    assert (site / "404.html").read_bytes() == (site / "docs" / "404.html").read_bytes()


def test_a_docs_404_page_with_relative_links_is_refused(tmp_path: Path) -> None:
    """Under /nope a relative ./assets link would point at /assets: site_url must be set."""
    out = tmp_path / "site"
    fake_docs(out)
    (out / "docs" / "404.html").write_text('<link href="./assets/main.css"></body>')
    with pytest.raises(SystemExit, match="relative links"):
        build_site.build(out)


def test_build_needs_the_docs_first(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="zensical build"):
        build_site.build(tmp_path / "site")


def test_a_rebuild_replaces_the_landing_page_and_keeps_the_docs(site: Path) -> None:
    (site / "stale.txt").write_text("from an older build")
    (site / "css" / "site.0000000000.css").write_text("old")
    build_site.build(site)
    assert not (site / "stale.txt").exists()
    assert len(list((site / "css").iterdir())) == 1
    assert (site / "docs" / "faq" / "index.html").is_file()


def test_the_built_site_passes_its_checks(site: Path) -> None:
    assert check_site.check(site) == []


# --- sitemap.xml and robots.txt (issue #53) -----------------------------------------------------


def test_sitemap_lists_the_landing_page_then_the_docs_pages_in_order(tmp_path: Path) -> None:
    out = tmp_path / "site"
    fake_docs(out)
    docs = ["https://parlarr.app/docs/install/", "https://parlarr.app/docs/faq/"]
    docs_sitemap(out, [*docs, docs[0]])  # a duplicate is listed once
    build_site.build(out)
    assert sitemap_urls(out) == ["https://parlarr.app/", *docs]
    assert (out / "docs" / "sitemap.xml").read_text(encoding="utf-8").count("<loc>") == 3
    assert check_site.check(out) == []


def test_sitemap_keeps_the_unraid_template_and_the_404_page_out(site: Path) -> None:
    urls = sitemap_urls(site)
    assert urls[0] == "https://parlarr.app/" and len(urls) == len(set(urls))
    assert not [u for u in urls if "/unraid/" in u or u.endswith("404.html")]


def test_build_without_the_docs_sitemap_fails_with_a_message(tmp_path: Path) -> None:
    out = tmp_path / "site"
    fake_docs(out)
    (out / "docs" / "sitemap.xml").unlink()
    with pytest.raises(SystemExit, match=r"docs/sitemap\.xml is missing"):
        build_site.build(out)


def test_build_with_an_empty_docs_sitemap_fails_with_a_message(tmp_path: Path) -> None:
    out = tmp_path / "site"
    fake_docs(out)
    docs_sitemap(out, [])
    with pytest.raises(SystemExit, match="lists no page"):
        build_site.build(out)


def test_robots_txt_is_copied_unchanged_and_names_the_sitemap(site: Path) -> None:
    robots = (site / "robots.txt").read_bytes()
    assert robots == (ROOT / "website" / "robots.txt").read_bytes()
    assert robots.decode() == (
        "User-agent: *\nAllow: /\n\nSitemap: https://parlarr.app/sitemap.xml\n"
    )


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("<loc>https://parlarr.app/docs/faq/</loc>", "<loc>https://example.org/docs/faq/</loc>",
         "https://example.org/docs/faq/ is outside https://parlarr.app/"),
        ("<loc>https://parlarr.app/docs/faq/</loc>", "<loc>https://parlarr.app/docs/gone/</loc>",
         "https://parlarr.app/docs/gone/ is not a page of the site"),
        ("<loc>https://parlarr.app/docs/faq/</loc>", "<loc>https://parlarr.app/docs/install/</loc>",
         "https://parlarr.app/docs/install/ is listed twice"),
        ("<loc>https://parlarr.app/</loc>", "<loc>https://parlarr.app/docs/gone/</loc>",
         "does not list https://parlarr.app/"),
        ("</urlset>", "", "sitemap.xml: cannot be read"),
    ],
)  # fmt: skip
def test_check_finds_sitemap_mistakes(site: Path, old: str, new: str, problem: str) -> None:
    text = (site / "sitemap.xml").read_text(encoding="utf-8")
    assert text.count(old) == 1
    (site / "sitemap.xml").write_text(text.replace(old, new), encoding="utf-8")
    assert any(problem in p for p in check_site.check(site)), check_site.check(site)


def test_check_finds_a_robots_txt_without_the_sitemap_line(site: Path) -> None:
    (site / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
    assert "robots.txt: no line 'Sitemap: https://parlarr.app/sitemap.xml'" in check_site.check(
        site
    )
    (site / "robots.txt").unlink()
    assert "robots.txt is missing" in check_site.check(site)


def test_web_analytics_beacon_is_on_every_page_only_with_the_token(site: Path) -> None:
    pages = sorted(site.rglob("*.html"))
    assert not any("cloudflareinsights" in p.read_text(encoding="utf-8") for p in pages)
    build_site.build(site, TOKEN)
    for page in pages:
        text = page.read_text(encoding="utf-8")
        assert text.count(build_site.BEACON_SRC) == 1, page
        assert f'data-cf-beacon=\'{{"token": "{TOKEN}"}}\'></script>\n</body>' in text
    assert check_site.check(site, TOKEN) == []
    assert any("without CF_WEB_ANALYTICS_TOKEN" in p for p in check_site.check(site))
    build_site.build(site)  # a later build without the token removes it again
    assert not any("cloudflareinsights" in p.read_text(encoding="utf-8") for p in pages)
    assert any("expected 1" in p for p in check_site.check(site, TOKEN))


def test_both_policies_allow_the_beacon_and_its_endpoint(site: Path) -> None:
    rules = check_site.parse_headers((site / "_headers").read_text(encoding="utf-8"))
    for path in ("/", "/docs/", "/docs/install/"):
        policy = check_site.policy(
            check_site.headers_for(rules, path)["content-security-policy"][0]
        )
        assert "https://static.cloudflareinsights.com" in policy["script-src"]
        assert policy["connect-src"][-1] == "https://cloudflareinsights.com"


@pytest.mark.parametrize("token", ['"><script>alert(1)</script>', "short", "a" * 65])
def test_a_token_that_is_not_a_site_token_is_refused(site: Path, token: str) -> None:
    with pytest.raises(SystemExit, match="not a Web Analytics site token"):
        build_site.build(site, token)


def test_main_reads_the_token_from_the_environment(
    site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CF_WEB_ANALYTICS_TOKEN", TOKEN)
    assert build_site.main(["--out", str(site)]) == 0
    assert build_site.BEACON_SRC in (site / "index.html").read_text(encoding="utf-8")
    assert check_site.main([str(site)]) == 0
    monkeypatch.delenv("CF_WEB_ANALYTICS_TOKEN")
    assert check_site.main([str(site)]) == 1


# --- the IndexNow key file (issue #56) ---------------------------------------------------------


def test_build_writes_the_indexnow_key_file_with_exactly_the_key(site: Path) -> None:
    key = site / "be6ed76cf1c1a4546a89e29c9a15447f.txt"
    assert key.read_bytes() == b"be6ed76cf1c1a4546a89e29c9a15447f"  # no trailing newline


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (None, "be6ed76cf1c1a4546a89e29c9a15447f.txt (the IndexNow key file) is missing"),
        (b"be6ed76cf1c1a4546a89e29c9a15447f\n", "does not hold exactly the IndexNow key"),
        (b"0123456789abcdef0123456789abcdef", "does not hold exactly the IndexNow key"),
    ],
)
def test_check_finds_a_missing_or_wrong_indexnow_key_file(
    site: Path, content: bytes | None, problem: str
) -> None:
    key = site / "be6ed76cf1c1a4546a89e29c9a15447f.txt"
    if content is None:
        key.unlink()
    else:
        key.write_bytes(content)
    assert any(problem in p for p in check_site.check(site)), check_site.check(site)


# --- response headers --------------------------------------------------------------------------


def test_docs_theme_scripts_run_from_files_so_no_page_runs_inline_code(site: Path) -> None:
    """The theme's inline scripts move into files named by their hash, at the same place in the
    page, and its JSON configuration into a hidden element the theme reads by id. So no page has
    an inline <script> and the docs policy allows none."""
    name = hashlib.sha256(THEME_SCRIPT.encode()).hexdigest()[:10] + ".js"
    moved = site / build_site.THEME_SCRIPTS / name
    assert moved.read_text(encoding="utf-8") == THEME_SCRIPT
    tag = f'<script src="/{build_site.THEME_SCRIPTS}/{name}"></script>'
    for page in (site / "docs" / "faq" / "index.html", site / "404.html"):
        text = page.read_text(encoding="utf-8")
        assert tag in text and "<script>" not in text and "application/json" not in text
        config = re.search(r'<div id="__config" hidden>(.*?)</div>', text)
        assert config and json.loads(html.unescape(config[1])) == {"base": "/docs", "x": "a<b&c"}
    policy = check_site.policy(
        check_site.headers_for(
            check_site.parse_headers((site / "_headers").read_text(encoding="utf-8")), "/docs/"
        )["content-security-policy"][0]
    )
    assert policy["script-src"] == ["'self'", "https://static.cloudflareinsights.com"]
    build_site.build(site)  # a rebuild finds nothing left to move
    assert (site / "docs" / "faq" / "index.html").read_text(encoding="utf-8").count(tag) == 1


def test_check_finds_an_inline_script_on_a_docs_page_and_an_inline_policy(site: Path) -> None:
    page = site / "docs" / "faq" / "index.html"
    page.write_text(page.read_text().replace("</body>", "<script>run()</script></body>"))
    assert check_site.check(site) == ["docs/faq/index.html: inline script 'run()'"]
    data = '<script type="application/json">{}</script>'
    page.write_text(page.read_text().replace("<script>run()</script>", data))
    assert check_site.check(site) == ["docs/faq/index.html: inline script '{}'"]
    page.write_text(page.read_text().replace(data, ""))
    headers = (site / "_headers").read_text(encoding="utf-8")
    loose = headers.replace("script-src 'self' https", "script-src 'self' 'unsafe-inline' https", 1)
    (site / "_headers").write_text(loose)
    assert any("/docs/ allows inline scripts" in p for p in check_site.check(site))


def test_every_kind_of_response_gets_one_policy_and_the_documented_caching(site: Path) -> None:
    """INTEGRATION.md caching: the page always revalidates, hashed assets are immutable for a
    year, fixed names keep a day; the docs keep Cloudflare's default (revalidate)."""
    rules = check_site.parse_headers((site / "_headers").read_text(encoding="utf-8"))
    immutable, day = ["public, max-age=31536000, immutable"], ["public, max-age=86400"]
    expected = {
        "/": ("landing", ["no-cache"]),
        "/index.html": ("landing", ["no-cache"]),
        "/css/site.0123456789.css": ("docs", immutable),
        "/js/site.0123456789.js": ("docs", immutable),
        "/fonts/noto-sans.0123456789.woff2": ("docs", immutable),
        "/img/review-720.0123456789.webp": ("docs", immutable),
        "/img/og.png": ("docs", day),
        "/fonts/OFL.txt": ("docs", day),
        "/favicon.ico": ("docs", day),
        "/docs/": ("docs", None),
        "/docs/install/": ("docs", None),
        "/unraid/parlarr.xml": ("docs", None),
        "/no/such/page": ("docs", None),
    }
    for path, (kind, cache_control) in expected.items():
        sent = check_site.headers_for(rules, path)
        assert len(sent["content-security-policy"]) == 1, path
        policy = sent["content-security-policy"][0]
        assert ("default-src 'none'" in policy) == (kind == "landing"), path
        assert "frame-ancestors 'none'" in policy
        assert sent.get("cache-control") == cache_control, path
        assert sent["strict-transport-security"] == ["max-age=31536000; includeSubDomains"]
        assert sent["x-content-type-options"] == ["nosniff"]
        assert sent["referrer-policy"] == ["strict-origin-when-cross-origin"]
        assert "camera=()" in sent["permissions-policy"][0]


def test_landing_policy_is_the_strict_one_from_the_design(site: Path) -> None:
    rules = check_site.parse_headers((site / "_headers").read_text(encoding="utf-8"))
    policy = check_site.policy(check_site.headers_for(rules, "/")["content-security-policy"][0])
    assert policy == {
        "default-src": ["'none'"],
        "script-src": ["'self'", "https://static.cloudflareinsights.com"],
        "style-src": ["'self'"],
        "img-src": ["'self'"],
        "font-src": ["'self'"],
        "connect-src": ["https://cloudflareinsights.com"],
        "base-uri": ["'none'"],
        "form-action": ["'none'"],
        "frame-ancestors": ["'none'"],
    }


def test_headers_combine_like_cloudflare() -> None:
    """Matching rules add up in file order (two values of one header are joined), and "! Name"
    removes only what an earlier rule added."""
    rules = check_site.parse_headers(
        "# comment\n/*\n  A: 1\n/x\n  A: 2\n/y\n  ! A\n  A: 3\n/z/:name\n  ! A\n/*.png\n  B: p\n"
    )
    assert check_site.headers_for(rules, "/x") == {"a": ["1", "2"]}
    assert check_site.headers_for(rules, "/y") == {"a": ["3"]}
    assert check_site.headers_for(rules, "/z/q") == {}
    assert check_site.headers_for(rules, "/z/q/r") == {"a": ["1"]}
    assert check_site.headers_for(rules, "/i/a.png") == {"a": ["1"], "b": ["p"]}
    detach_first = check_site.parse_headers("/y\n  ! A\n  A: 3\n/*\n  A: 1\n")
    assert check_site.headers_for(detach_first, "/y") == {"a": ["3", "1"]}


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        # without the detach, / would get the docs policy and the landing one, joined
        ("/\n  ! Content-Security-Policy\n", "/\n", "/ gets 2 Content-Security-Policy"),
        ("/img/og.png\n  ! Cache-Control\n", "/img/og.png\n", "/img/og.png gets 2 Cache-Control"),
        ("connect-src 'self'", "connect-src 'self' https://cdn.example", "allows https://cdn.ex"),
        ("frame-ancestors 'none'\n\n/\n", "frame-ancestors *\n\n/\n", "may be framed"),
        ("Cache-Control: no-cache\n\n/index", "Cache-Control: max-age=60\n\n/index", "strict"),
    ],
)
def test_check_finds_header_mistakes(site: Path, old: str, new: str, problem: str) -> None:
    headers = (site / "_headers").read_text(encoding="utf-8")
    assert headers.count(old) == 1
    (site / "_headers").write_text(headers.replace(old, new))
    assert any(problem in p for p in check_site.check(site)), check_site.check(site)


# --- landing page rules ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("</head>", "<script>console.log(1)</script></head>", "inline script"),
        ("</head>", "<style>p{}</style></head>", "<style> element"),
        ('<main id="main">', '<main id="main" style="color:red">', "style=...> attribute"),
        ('<main id="main">', '<main id="main" onclick="go()">', "event handler"),
        ('href="#how"', 'href="javascript:go()"', "javascript: URL"),
        ("</head>", '<script src="https://cdn.example/x.js"></script></head>', "another origin"),
        (
            "</head>",
            '<link rel="stylesheet" href="//fonts.example/a.css"></head>',
            "another origin",
        ),
        ("</main>", '<img src="https://img.example/a.png" alt=""></main>', "another origin"),
        ("</main>", '<iframe src="/docs/"></iframe></main>', "<iframe> element"),
        (
            f'href="{PAYPAL}">Donate</a></li>',
            'href="https://pay.example/">Donate</a></li>',
            "Donate",
        ),
        ("</main>", f"<p>Also on {check_site.RETIRED.title()}.</p></main>", "names "),
        ('href="/docs/faq/"', 'href="/docs/no-such-page/"', "is not a page of the site"),
        ('href="/docs/#two-layouts"', 'href="/docs/#no-such-anchor"', "has no #no-such-anchor"),
        ('href="#how"', 'href="#nowhere"', "#nowhere has no target"),
    ],
)
def test_check_finds_landing_page_mistakes(site: Path, old: str, new: str, problem: str) -> None:
    html = (site / "index.html").read_text(encoding="utf-8")
    assert old in html, old
    (site / "index.html").write_text(html.replace(old, new, 1), encoding="utf-8")
    problems = check_site.check(site)
    assert any(problem in p for p in problems), problems


def test_check_finds_a_stylesheet_that_loads_from_another_origin(site: Path) -> None:
    css = next((site / "css").iterdir())
    css.write_text(css.read_text() + "@font-face{src:url(https://fonts.example/a.woff2)}")
    assert any("loads https://fonts.example" in p for p in check_site.check(site))


def test_check_follows_absolute_links_to_the_site_from_every_page(site: Path) -> None:
    page = site / "docs" / "faq" / "index.html"
    page.write_text(page.read_text().replace("</body>", '<a href="https://parlarr.app/x/">x</a>'))
    assert check_site.check(site) == ["docs/faq/index.html: /x/ is not a page of the site"]


def test_docs_pages_show_scene_frames_by_their_hashed_names(tmp_path: Path) -> None:
    """Issue #118: the docs home shows the frames by their plain names; the build points the
    references at the hashed files and leaves the same path in the text of a page alone."""
    out = tmp_path / "site"
    fake_docs(out)
    home = out / "docs" / "index.html"
    refs = '<a href="/img/frames/es-1920.webp"><img src="/img/frames/es-1280.jpg" alt="x"></a>'
    text = "<code>/img/frames/fr-1280.jpg</code>"
    home.write_text(home.read_text().replace("<body>", f"<body>{refs}{text}"))
    build_site.build(out)
    page = check_site.Page()
    page.feed(home.read_text(encoding="utf-8"))
    (href, _), (img,) = page.links[0], [a for tag, a in page.tags if tag == "img"]
    assert re.fullmatch(r"/img/frames/es-1920\.[0-9a-f]{10}\.webp", href)
    assert re.fullmatch(r"/img/frames/es-1280\.[0-9a-f]{10}\.jpg", img["src"])
    assert text in home.read_text(encoding="utf-8")
    assert check_site.check(out) == []


def test_check_finds_an_image_that_is_not_in_the_site(site: Path) -> None:
    page = site / "docs" / "faq" / "index.html"
    img = '<img src="/img/frames/es-1280.jpg"><source srcset="https://parlarr.app/img/a.webp 1x">'
    page.write_text(page.read_text().replace("</body>", img))
    assert check_site.check(site) == [
        "docs/faq/index.html: image /img/frames/es-1280.jpg is not in the site",
        "docs/faq/index.html: image https://parlarr.app/img/a.webp is not in the site",
    ]


def test_the_404_page_explains_and_links_to_the_landing_page_and_the_docs(site: Path) -> None:
    """The theme override gives the not-found page (also /404.html, for every missing path) a
    short explanation, links home and to the docs, and a hint to search; both links resolve."""
    assert "\n  custom_dir: overrides\n" in (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    template = (ROOT / "overrides" / "404.html").read_text(encoding="utf-8")
    links = check_site.Page()
    links.feed(template)
    assert [href for href, _ in links.links] == ["/", "/docs/"]
    assert "There is no page at this address" in template and "search" in template
    anchors = "".join(f'<a href="{href}">x</a>' for href, _ in [*links.links, ("/no/", "")])
    for name in ("404.html", "docs/404.html"):
        page = site / name
        page.write_text(page.read_text().replace("</body>", anchors + "</body>"))
    assert check_site.check(site) == [
        "404.html: /no/ is not a page of the site",
        "docs/404.html: /no/ is not a page of the site",
    ]


def test_landing_page_404_page_and_docs_footers_link_the_privacy_page(site: Path) -> None:
    """Issue #126: the landing page's footer nav links the privacy page, and so does the docs
    theme's footer (the copyright text of mkdocs.yml) on the 404 page and every docs page. The
    check reports a page whose footer lacks the link, even when the page links it elsewhere."""
    landing = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
    footer_nav = landing.split('<nav class="foot-nav"', 1)[1].split("</nav>", 1)[0]
    assert '<li><a href="/docs/privacy/">Privacy</a></li>' in footer_nav
    config = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert "\n  - Privacy: privacy.md\n" in config
    copyright = config.split("\ncopyright: >-\n", 1)[1].split("\n#", 1)[0]
    assert '<a href="/docs/privacy/">Privacy</a>' in copyright
    assert check_site.check(site) == []
    page = site / "index.html"
    page.write_text(page.read_text().replace('href="/docs/privacy/"', 'href="/docs/"'))
    for name in ("404.html", "docs/index.html"):
        page = site / name
        text = page.read_text().replace(THEME_PRIVACY, "")
        page.write_text(text.replace("<body>", '<body><a href="/docs/privacy/">Privacy</a>'))
    assert check_site.check(site) == [
        f"{name}: no link to /docs/privacy/ in the footer"
        for name in ("index.html", "404.html", "docs/index.html")
    ]


def test_landing_page_404_page_and_docs_home_link_the_repository(site: Path) -> None:
    """Issue #122: a GitHub link in the landing page's header and footer navs, opening in the same
    tab, and in the docs footer as a social link of the theme (its repo_url would make browsers
    call api.github.com). check_site.py finds each built page that lacks it."""
    built = (site / "index.html").read_text(encoding="utf-8")
    for nav in ('<nav class="nav"', '<nav class="foot-nav"'):
        assert f'<a href="{REPOSITORY}">GitHub</a>' in built.split(nav, 1)[1].split("</nav>", 1)[0]
    config = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert f"  social:\n    - icon: fontawesome/brands/github\n      link: {REPOSITORY}\n" in config
    assert not re.search(r"^repo_(url|name):", config, re.M)
    assert check_site.check(site) == []
    pages = ("index.html", "404.html", "docs/index.html")
    for name in pages:
        page = site / name
        page.write_text(page.read_text(encoding="utf-8").replace(REPOSITORY, "/"), encoding="utf-8")
    assert check_site.check(site) == [f"{name}: no link to {REPOSITORY}" for name in pages]


def test_every_donate_link_goes_to_the_paypal_page_and_no_retired_platform() -> None:
    html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
    page = check_site.Page()
    page.feed(html)
    donate = [(h, t) for h, t in page.links if "donate" in t.lower()]
    assert [h for h, _ in donate] == [PAYPAL] * 3  # header, support section, footer
    assert any(t == "Donate with PayPal" for _, t in donate)
    for path in (ROOT / "website").rglob("*"):
        if path.suffix in {".html", ".css", ".js", ".txt", ".svg"}:
            assert check_site.RETIRED not in path.read_text(encoding="utf-8").lower(), path


def test_landing_page_says_how_visits_are_counted_and_names_no_other_product() -> None:
    html = (ROOT / "website" / "index.html").read_text(encoding="utf-8")
    assert "counts visits with Cloudflare Web Analytics, without cookies" in html
    assert "A Whisper server such as whisper.cpp on a Mac, or faster-whisper" in html
    assert "Apple" not in html.replace('rel="apple-touch-icon"', "")
    # Install targets that are neither Parlarr nor one of its integrations get generic labels.
    for name in ("Synology", "TrueNAS", "Portainer"):
        assert name.lower() not in html.lower()
    assert '<a href="/docs/install/">NAS systems and container managers</a>' in html


def test_no_collision_between_the_landing_page_and_the_docs_build() -> None:
    """The landing page owns these root paths; Zensical writes only under site/docs/."""
    config = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    assert re.search(r"^site_dir: site/docs$", config, re.M)
    assert re.search(r"^site_url: https://parlarr\.app/docs/$", config, re.M)
    assert set(build_site.PAGE) == {"index.html", "favicon.ico", "css", "js", "fonts", "img"}
    assert not any(served.startswith(build_site.PAGE) for served in build_site.EXTRA)


# --- wrangler.jsonc ----------------------------------------------------------------------------


def wrangler() -> dict[str, object]:
    lines = (ROOT / "wrangler.jsonc").read_text(encoding="utf-8").splitlines()
    loaded: dict[str, object] = json.loads(
        "\n".join(line for line in lines if not line.lstrip().startswith("//"))
    )
    return loaded


def test_wrangler_config_is_a_static_assets_worker_on_the_custom_domain() -> None:
    config = wrangler()
    assert config["name"] == "parlarr-site"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(config["compatibility_date"]))
    assert "main" not in config  # no Worker code: Cloudflare serves the files
    assert config["assets"] == {
        "directory": "./site",
        "not_found_handling": "404-page",
        "html_handling": "auto-trailing-slash",
    }
    assert config["routes"] == [{"pattern": "parlarr.app", "custom_domain": True}]
    assert config["workers_dev"] is False and config["preview_urls"] is False


def test_wrangler_is_pinned_to_one_exact_version_everywhere() -> None:
    """release.yml deploys with the wrangler of usage/pnpm-lock.yaml (issue #130); docs.yml and
    the Makefile run the same version."""
    package = json.loads((ROOT / "usage" / "package.json").read_text(encoding="utf-8"))
    locked = package["devDependencies"]["wrangler"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", locked)
    assert f"\n  wrangler@{locked}:\n" in (ROOT / "usage" / "pnpm-lock.yaml").read_text("utf-8")
    versions = {
        name: set(re.findall(r"wrangler@(\d+\.\d+\.\d+)", (ROOT / name).read_text("utf-8")))
        for name in (".github/workflows/docs.yml", "Makefile")
    }
    assert all(found == {locked} for found in versions.values()), (locked, versions)


def test_site_build_has_no_dependency_beyond_the_standard_library() -> None:
    allowed = {
        "argparse", "hashlib", "os", "re", "shutil", "sys", "pathlib", "json",
        "functools", "html", "urllib", "collections", "typing", "xml", "http",
    }  # fmt: skip
    for name in ("build_site", "check_site", "cf_www_redirect", "indexnow"):
        text = (ROOT / "scripts" / f"{name}.py").read_text(encoding="utf-8")
        imported = set(re.findall(r"^(?:from|import) (\w+)", text, re.M))
        assert imported <= allowed | {"indexnow"}, (name, imported - allowed)


def test_copied_website_has_no_stray_files() -> None:
    """Only the page, the social image source, the headers and robots.txt live in website/."""
    top = {p.name for p in (ROOT / "website").iterdir()}
    assert top == set(build_site.PAGE) | {"og", "_headers", "robots.txt"}


# --- the language examples (issue #106) --------------------------------------------------------

subset_site_fonts = load("subset_site_fonts")
LINE = re.compile(r'<p class="lang-line" lang="([^"]+)"[^>]*>(.*?)</p>')
UNIT = re.compile(
    r'<span class="w">([^<]*)</span>(?:<span class="t"[^>]*>([^<]*)</span>)?'
    r'<span class="g" lang="([^"]+)"[^>]*>([^<]*)</span>'
)
# The scheme each example's transliteration row is written in (its caption names it).
SCHEMES = {"ja": "ja.hepburn", "ru": "cyrillic.bgn_pcgn", "ar": "ar.practical", "zh": "zh.pinyin"}


def landing_html() -> str:
    return (ROOT / "website" / "index.html").read_text(encoding="utf-8")


def example_lines() -> dict[str, list[tuple[str, str, str, str]]]:
    """Each example: language -> [(word, transliteration, gloss language, gloss)]."""
    return {lang: UNIT.findall(body) for lang, body in LINE.findall(landing_html())}


def test_the_hero_says_parlarr_is_not_only_for_french() -> None:
    lead = re.search(r'<p class="lead">(.*?)</p>', landing_html(), re.S)
    assert lead is not None
    assert "You just read a line of French." in lead[1]
    for name in ("Spanish", "Japanese", "Russian", "Arabic", "Mandarin"):
        assert name in lead[1]
    assert '<a href="#languages">' in lead[1] and 'id="languages"' in landing_html()


def test_examples_cover_the_required_languages_and_a_gloss_that_is_not_english() -> None:
    lines = example_lines()
    assert {"es", "ja", "ru", "ar", "zh"} <= set(lines)
    assert any(g != "en" for units in lines.values() for _, _, g, _ in units)
    for lang, units in lines.items():
        assert units, lang
        rows = {bool(t) for _, t, _, _ in units}
        assert rows == {lang in SCHEMES}, lang  # a transliteration row exactly where one is due
    # Static HTML, readable without JavaScript: the script never builds or changes them.
    script = (ROOT / "website" / "js" / "site.js").read_text(encoding="utf-8")
    assert not any(name in script for name in ("lang-", ".langs", "'.lang'", '".lang"'))


def test_each_example_caption_carries_the_whole_cue_for_screen_readers() -> None:
    figures = re.findall(r'<figure class="lang">(.*?)</figure>', landing_html(), re.S)
    assert len(figures) == len(example_lines())
    for figure in figures:
        assert '<div class="lang-screen" aria-hidden="true">' in figure
        caption = re.search(r'<span class="sr-only"> The line: (.*?)</span></figcaption>', figure)
        assert caption is not None, figure
        assert "Word for word: " in caption[1] and "Translation: " in caption[1]


def test_foreign_text_is_marked_with_its_language_and_arabic_reads_right_to_left() -> None:
    expect = {"CJK": {"ja", "zh"}, "HIRAGANA": {"ja"}, "CYRILLIC": {"ru"}, "ARABIC": {"ar"}}
    seen = set()
    for lang, direction, text in subset_site_fonts.text():
        for char in text:
            script = unicodedata.name(char, "").split(" ")[0]
            if script in expect:
                seen.add(script)
                assert lang.split("-")[0] in expect[script], (text, lang)
                assert script != "ARABIC" or direction == "rtl", text
    assert seen == set(expect)


def test_transliteration_rows_agree_with_what_parlarr_writes() -> None:
    """Each row passes the cross-check the pipeline applies to the model's line (a mismatch would
    flag the cue for review), in the scheme its caption names."""
    for lang, units in example_lines().items():
        if lang not in SCHEMES:
            continue
        if not registry.availability(lang).available:
            pytest.skip(f"the transliteration library for {lang} is not installed")
        adapter = registry.get(lang)
        assert adapter is not None
        assert registry.resolve_scheme(lang, SCHEMES[lang]) == SCHEMES[lang]
        words = [w for w, _, _, _ in units]
        library = adapter.transliterate(words, language=lang, scheme=SCHEMES[lang])
        for word, (_, said, _, _), read in zip(words, units, library, strict=True):
            assert adapter.agrees(said, read, scheme=SCHEMES[lang], token=word), (word, said, read)


def test_arabic_frame_shows_the_arabic_example_as_parlarr_romanises_it() -> None:
    cue = load("render_examples").AR_CUE
    vocalized = ["اَلْجَوّ", "جَمِيل", "اَلْيَوْم،", "هَيّا", "نَخْرُج."]
    adapter = registry.get("ar")
    assert adapter is not None
    romanised = adapter.transliterate(
        cue.tokens, language="ar", scheme="ar.practical", vocalized=vocalized
    )
    assert romanised == cue.translit
    card = [(w, t, g) for w, t, _, g in example_lines()["ar"]]
    assert card == [
        (w, t, p.gloss) for w, t, p in zip(cue.tokens, cue.translit, cue.lit, strict=True)
    ]
    assert (ROOT / "docs" / "examples" / "example-column-ar.ass").is_file()


def test_script_fonts_cover_exactly_the_characters_the_page_uses() -> None:
    """After changing an example line, run scripts/subset_site_fonts.py: it rewrites the fonts
    and these ranges. A missing character would fall back to a system font; an extra one ships a
    glyph nobody sees."""
    css = (ROOT / "website" / "css" / "site.css").read_text(encoding="utf-8")
    ranges = subset_site_fonts.css_ranges(css)
    needed = subset_site_fonts.needed()
    assert set(ranges) == set(needed) == set(subset_site_fonts.FACES)
    for name, chars in needed.items():
        assert chars and ranges[name] == chars, (name, ranges[name] ^ chars)
        assert (ROOT / "website" / "fonts" / name).is_file()
    covered = subset_site_fonts.BASE.union(*ranges.values())
    for lang, _, text in subset_site_fonts.text():
        if lang != "en":
            assert {c for c in text if not c.isspace()} <= covered, (lang, text)


def test_subset_helper_writes_ranges_the_check_reads_back() -> None:
    chars = {"a", "b", "c", "ō", "Ж"}
    assert subset_site_fonts.unicode_range(chars) == "U+0061-0063, U+014D, U+0416"
    css = (
        '@font-face { src: url("../fonts/x.woff2"); unicode-range: U+0000; }\n'
        '@font-face { src: url("../fonts/y.woff2"); unicode-range: U+0041; }\n'
    )
    css = subset_site_fonts.set_range(css, "x.woff2", chars)
    assert subset_site_fonts.css_ranges(css) == {"x.woff2": chars, "y.woff2": {"A"}}
    with pytest.raises(SystemExit, match=r"z\.woff2"):
        subset_site_fonts.set_range(css, "z.woff2", chars)


def test_only_the_fonts_the_first_view_shows_are_preloaded() -> None:
    page = check_site.Page()
    page.feed(landing_html())
    preloads = [
        a.get("href") for tag, a in page.tags if tag == "link" and a.get("rel") == "preload"
    ]
    assert preloads == ["/fonts/noto-sans.woff2", "/fonts/noto-sans-italic.woff2"]


def test_font_licence_names_every_shipped_font() -> None:
    licence = (ROOT / "website" / "fonts" / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL Open Font License, Version 1.1" in licence
    for holder in ("notofonts/latin-greek-cyrillic", "notofonts/arabic", "Adobe"):
        assert holder in licence


# --- the scenes: real frames with Parlarr's subtitles (issue #115, brief D18) ------------------

check_no_media = load("check_no_media")
FRAMES = ROOT / check_no_media.FRAMES_DIR
SCENE = re.compile(r'<figure class="scene[^"]*">(.*?)</figure>', re.S)


def rights_entries() -> list[dict[str, str]]:
    """The fields of each entry of the frames' rights file, website/img/frames/CREDITS.md."""
    text = (ROOT / check_no_media.RIGHTS).read_text(encoding="utf-8")
    return [
        dict(re.findall(r"^- ([^:\n]+): *(\S.*)$", entry, re.M))
        for entry in re.split(r"^## ", text, flags=re.M)[1:]
    ]


def image_size(path: Path) -> tuple[int, int]:
    """Width and height of a lossy WebP (as cwebp writes it) or a baseline/progressive JPEG."""
    data = path.read_bytes()
    if data[:4] == b"RIFF" and data[12:16] == b"VP8 ":
        width, height = (int.from_bytes(data[i : i + 2], "little") & 0x3FFF for i in (26, 28))
        return width, height
    i = 2
    while data[i + 1] not in (0xC0, 0xC1, 0xC2):  # walk the segments to the start of frame
        i += 2 + int.from_bytes(data[i + 2 : i + 4], "big")
    return int.from_bytes(data[i + 7 : i + 9], "big"), int.from_bytes(data[i + 5 : i + 7], "big")


def test_each_scene_shows_one_frame_of_the_rights_file_with_its_credit() -> None:
    """Every frame is on the page, credited next to the image the way D18 asks: title, author,
    licence linked to its deed, the source page and the note that Parlarr added the subtitles."""
    scenes = SCENE.findall(landing_html())
    entries = rights_entries()
    assert len(scenes) == len(entries) == 3
    for scene, entry in zip(scenes, entries, strict=True):
        page = check_site.Page()
        page.feed(scene)
        files = re.findall(r"`([^`]+)`", entry["Files"])
        used = [u.split()[0] for _, a in page.tags for u in a.get("srcset", "").split(",") if u]
        used += [a["src"] for tag, a in page.tags if tag == "img"]
        assert sorted(used) == sorted(f"/img/frames/{name}" for name in files)
        text = html.unescape(re.sub(r"<[^>]+>", "", scene)).replace("\xa0", " ")
        assert entry["Title"] in text and entry["Year"] in text
        assert entry["Author"].split(" (")[0] in text
        assert "Subtitles added by Parlarr." in text
        licence = re.search(r"https://\S+$", entry["Licence"])
        # The first link opens the frame at full size; the credit links follow.
        hrefs = [href for href, _ in page.links[1:]]
        assert licence is not None and hrefs == [licence[0], entry["Source page"]]


def test_each_scene_links_to_its_frame_at_full_size() -> None:
    """The burned-in glosses are too small to read in the page on a phone, so each scene opens
    its 1920 px frame, with an accessible name and a visible hint above the scenes."""
    html_ = landing_html()
    assert "Tap or click a scene to see it full size." in html_
    for scene, language in zip(SCENE.findall(html_), ("Spanish", "French", "Hindi"), strict=True):
        page = check_site.Page()
        page.feed(scene)
        href, text = page.links[0]
        (img,) = [a for tag, a in page.tags if tag == "img"]
        assert href == img["src"].replace("-1280.jpg", "-1920.webp")
        assert (ROOT / "website" / href.lstrip("/")).is_file()
        assert text == f"Open the {language} scene at full size:"
        assert scene.index('class="scene-full"') < scene.index("<picture>")
        assert scene.index("</picture>") < scene.index("</a>") < scene.index("<figcaption>")


def test_scene_images_are_sized_lazy_and_described() -> None:
    for scene in SCENE.findall(landing_html()):
        page = check_site.Page()
        page.feed(scene)
        (img,) = [a for tag, a in page.tags if tag == "img"]
        (source,) = [a for tag, a in page.tags if tag == "source"]
        assert img["loading"] == "lazy" and img["decoding"] == "async"
        width, height = image_size(ROOT / "website" / img["src"].lstrip("/"))
        assert (int(img["width"]), int(img["height"])) == (width, height)
        for candidate in source["srcset"].split(","):
            url, descriptor = candidate.split()
            w, h = image_size(ROOT / "website" / url.lstrip("/"))
            assert descriptor == f"{w}w" and w * height == h * width, url  # same frame, scaled
        assert source["type"] == "image/webp" and source["sizes"].startswith("(max-width: 640px)")
        # The alt text describes the scene, then quotes the subtitle lines the frame shows.
        assert "Parlarr’s subtitle shows the " in img["alt"]
        assert img["alt"].count("“") >= 3 and "translation “" in img["alt"]


def test_a_phone_loads_under_400_kb_of_scene_images() -> None:
    """A phone gets the 1280 px WebPs (the 1920 px ones from about 427 CSS px at 3x): either set
    stays under the budget of the issue."""
    for width in (1280, 1920):
        total = sum(p.stat().st_size for p in FRAMES.glob(f"*-{width}.webp"))
        assert len(list(FRAMES.glob(f"*-{width}.webp"))) == 3
        assert total < 400_000, (width, total)


# Markdown pages that show the scenes (issue #118), with the folder their images come from.
MD_SCENES = {"README.md": "website/img/frames/", "docs/index.md": "/img/frames/"}
MD_SCENE = re.compile(r"\[!\[([^\]]+)\]\(([^)\s]+)\)\]\(([^)\s]+)\)\n\n(.*?)(?:\n\n|$)", re.S)


def md_scenes(name: str) -> str:
    """The section of a Markdown page that shows the scenes."""
    text = (ROOT / name).read_text(encoding="utf-8")
    return text.split("\n## What watching with Parlarr looks like\n", 1)[1].split("\n## ", 1)[0]


def flat(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("name", sorted(MD_SCENES))
def test_readme_and_docs_home_show_the_scenes_with_the_landing_page_credits(name: str) -> None:
    """Issue #118: the README and the docs home show the frames of website/img/frames/ (never a
    copy), each opening its 1920 px frame, with the landing page's alt text and credit."""
    prefix = MD_SCENES[name]
    scenes = MD_SCENE.findall(md_scenes(name))
    landing = SCENE.findall(landing_html())
    assert len(scenes) == len(landing) == 3
    for (alt, src, href, credit), scene in zip(scenes, landing, strict=True):
        page = check_site.Page()
        page.feed(scene)
        (img,) = [a for tag, a in page.tags if tag == "img"]
        assert alt == img["alt"]
        assert src == img["src"].replace("/img/frames/", prefix)
        assert href == page.links[0][0].replace("/img/frames/", prefix)
        caption = html.unescape(re.sub(r"<[^>]+>", "", scene.split("<figcaption>")[1]))
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", credit).replace("*", "")
        assert flat(text) == flat(caption.replace("\xa0", " "))
        assert re.findall(r"\]\(([^)]+)\)", credit) == [h for h, _ in page.links[1:]]


def test_frame_titles_and_authors_appear_only_in_their_credits_and_rights_file() -> None:
    """D18: the works' titles and authors may appear in the credits, captions and alt text of the
    landing page, the docs home and the README and in the rights file, nowhere else."""
    names = [e["Title"] for e in rights_entries()]
    names += [e["Author"].split(" (")[0] for e in rights_entries()]
    found = subprocess.run(
        ["git", "-C", str(ROOT), "grep", "-l", "-F", "--untracked", *(f"-e{n}" for n in names)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    assert sorted(found) == sorted(
        ["website/img/frames/CREDITS.md", "website/index.html", *MD_SCENES]
    )
    for name in names:  # and on each page only inside the scenes
        assert landing_html().count(name) == "".join(SCENE.findall(landing_html())).count(name)
        for md in MD_SCENES:
            assert (
                flat((ROOT / md).read_text(encoding="utf-8")).count(name)
                == flat(md_scenes(md)).count(name)
                > 0
            )


def test_the_narrow_frame_rule_reads_the_same_in_every_place_that_states_it() -> None:
    """Issue #115: the brief, CLAUDE.md, CONTRIBUTING.md and the PR checklist each state the whole
    D18 frame exception, not a looser version of it; issue #118 extended it to the docs pages and
    the README."""
    parts = [
        "on the website, its docs pages and the README",
        "verifiably",
        "commercial reuse and adaptation",
        "website/img/frames/CREDITS.md",
        "titles and authors appear only",
        "alt text",
        "no film-derived text",
    ]
    for name in ("docs/design/00-brief.md", "CLAUDE.md", "CONTRIBUTING.md"):
        text = re.sub(r"\s+", " ", (ROOT / name).read_text(encoding="utf-8"))
        assert [p for p in [*parts, "burned into it"] if p not in text] == [], name
    checklist = re.sub(r"\s+", " ", (ROOT / ".github/pull_request_template.md").read_text())
    assert [p for p in parts if p not in checklist] == []
