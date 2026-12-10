"""scripts/indexnow.py and its step in the release workflow (issue #56). Every request is faked:
no test ever reaches api.indexnow.org or a search engine."""

import http.client
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
KEY = "be6ed76cf1c1a4546a89e29c9a15447f"
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
URLS = ["https://parlarr.app/", "https://parlarr.app/docs/", "https://parlarr.app/docs/faq/"]


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("indexnow", ROOT / "scripts" / "indexnow.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


indexnow = load()


def write_sitemap(site: Path, urls: list[str]) -> Path:
    site.mkdir(parents=True, exist_ok=True)
    entries = "".join(f"  <url><loc>{url}</loc></url>\n" for url in urls)
    head = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="{SITEMAP_NS}">\n'
    (site / "sitemap.xml").write_text(head + entries + "</urlset>\n", encoding="utf-8")
    return site


class Answer(io.BytesIO):
    status = 200


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[urllib.request.Request]:
    """Every request the script makes, answered with Answer.status unless a test says otherwise."""
    requests: list[urllib.request.Request] = []

    def urlopen(req: urllib.request.Request, timeout: float) -> Answer:
        requests.append(req)
        assert timeout == indexnow.TIMEOUT
        return Answer()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return requests


def answer_with(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    def urlopen(req: urllib.request.Request, timeout: float) -> Answer:
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "no", {}, io.BytesIO())  # type: ignore[arg-type]
        answer = Answer()
        answer.status = status
        return answer

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)


def test_posts_every_sitemap_url_in_order_with_the_key_and_its_location(
    tmp_path: Path, sent: list[urllib.request.Request], capsys: pytest.CaptureFixture[str]
) -> None:
    site = write_sitemap(tmp_path / "site", URLS)
    assert indexnow.main([str(site)]) == 0
    [req] = sent
    assert req.full_url == "https://api.indexnow.org/indexnow" and req.get_method() == "POST"
    assert req.get_header("Content-type") == "application/json; charset=utf-8"
    agent = req.get_header("User-agent")
    assert agent == "parlarr-site-indexnow (+https://parlarr.app/)"
    assert isinstance(req.data, bytes)
    assert json.loads(req.data) == {
        "host": "parlarr.app",
        "key": KEY,
        "keyLocation": f"https://parlarr.app/{KEY}.txt",
        "urlList": URLS,
    }
    out = capsys.readouterr().out
    assert "3 URLs sent, HTTP 200" in out and "::warning::" not in out


@pytest.mark.parametrize("status", [200, 202])
def test_200_and_202_succeed_without_a_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: int,
) -> None:
    answer_with(monkeypatch, status)
    assert indexnow.main([str(write_sitemap(tmp_path / "site", URLS))]) == 0
    out = capsys.readouterr().out
    assert f"HTTP {status}" in out and "::warning::" not in out


@pytest.mark.parametrize("status", [403, 429, 204])
def test_any_other_status_warns_and_exits_0(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: int,
) -> None:
    answer_with(monkeypatch, status)
    assert indexnow.main([str(write_sitemap(tmp_path / "site", URLS))]) == 0
    assert f"::warning::IndexNow: HTTP {status}" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (urllib.error.URLError("name resolution failed"), "URLError: name resolution failed"),
        (TimeoutError("timed out"), "TimeoutError: timed out"),
        (http.client.BadStatusLine(""), "BadStatusLine"),
        (http.client.LineTooLong("status line"), "LineTooLong"),
        (http.client.IncompleteRead(b""), "IncompleteRead"),
    ],
)
def test_a_network_error_timeout_or_malformed_answer_warns_and_exits_0(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    shown: str,
) -> None:
    def urlopen(req: urllib.request.Request, timeout: float) -> Answer:
        raise error

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert indexnow.main([str(write_sitemap(tmp_path / "site", URLS))]) == 0
    out = capsys.readouterr().out
    assert f"::warning::IndexNow: request failed: {shown}" in out


@pytest.mark.parametrize(
    "outside", ["https://example.org/page/", "http://parlarr.app/", "https://parlarr.app.example/"]
)
def test_a_url_outside_the_site_is_refused_without_a_request(
    tmp_path: Path,
    sent: list[urllib.request.Request],
    capsys: pytest.CaptureFixture[str],
    outside: str,
) -> None:
    site = write_sitemap(tmp_path / "site", [*URLS, outside])
    assert indexnow.main([str(site)]) == 0
    assert sent == []
    out = capsys.readouterr().out
    assert "::warning::IndexNow: not sent" in out and outside in out


def test_a_missing_or_empty_sitemap_warns_without_a_request(
    tmp_path: Path, sent: list[urllib.request.Request], capsys: pytest.CaptureFixture[str]
) -> None:
    assert indexnow.main([str(tmp_path / "nothing")]) == 0
    assert "::warning::IndexNow: sitemap.xml cannot be read" in capsys.readouterr().out
    assert indexnow.main([str(write_sitemap(tmp_path / "site", []))]) == 0
    assert "::warning::IndexNow: not sent" in capsys.readouterr().out
    assert sent == []


def test_the_command_line_refuses_an_outside_url_and_exits_0(tmp_path: Path) -> None:
    """As the release workflow runs it; the refusal comes before any request is made. The
    autouse network guard covers only this process, so the child gets a dead local proxy: if the
    refusal ever broke, its request would fail on this machine instead of reaching IndexNow."""
    site = write_sitemap(tmp_path / "site", ["https://example.org/"])
    dead_proxy = "http://127.0.0.1:9"
    env = os.environ | {"HTTPS_PROXY": dead_proxy, "https_proxy": dead_proxy}
    env |= {"NO_PROXY": "", "no_proxy": ""}
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "indexnow.py"), str(site)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0
    assert "::warning::IndexNow: not sent" in result.stdout


def test_the_key_lives_only_in_scripts_indexnow_py() -> None:
    assert indexnow.KEY == KEY
    tracked = subprocess.run(
        ["git", "grep", "-l", KEY, "--", ".", ":!tests/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    assert tracked == ["scripts/indexnow.py"]


def test_release_workflow_notifies_after_the_deploy_on_main_only_and_without_secrets() -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    site_job = text[text.index("\n  site:\n") : text.index("\n  usage:\n")]
    steps = re.split(r"\n      - ", site_job)
    names = [s.splitlines()[0] for s in steps]
    deploy = next(i for i, n in enumerate(names) if n == "name: Deploy to Cloudflare Workers")
    step = steps[deploy + 1]
    assert step.splitlines()[0].startswith("name: Tell search engines")
    assert "if: steps.cloudflare.outputs.ready == 'true' && github.ref == 'refs/heads/main'" in step
    assert "python3 scripts/indexnow.py" in step and "continue-on-error: true" in step
    assert "secrets." not in step and "env:" not in step
