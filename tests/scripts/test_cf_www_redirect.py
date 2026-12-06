"""scripts/cf_www_redirect.py against a fake Cloudflare API (no network): www.parlarr.app gets a
proxied DNS record and a Single Redirect rule to https://parlarr.app, idempotently, without
touching any other rule (issue #93)."""

import copy
import importlib.util
import io
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "cf_www_redirect", ROOT / "scripts" / "cf_www_redirect.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


www = _load()
ZONE_ID = "zone-1"
ACCOUNT = "acct-1"
OTHER_RULE = {
    "id": "r-other",
    "description": "old blog paths",
    "expression": '(http.request.uri.path eq "/blog")',
    "action": "redirect",
    "action_parameters": {"from_value": {"status_code": 302, "target_url": {"value": "/docs/"}}},
    "enabled": True,
}


class FakeCloudflare:
    """Just enough of the zones, DNS records and rulesets endpoints, with a request log."""

    def __init__(self, records: list[dict[str, Any]] | None = None, rules: Any = None) -> None:
        self.zones = [{"id": ZONE_ID, "name": "parlarr.app", "account": ACCOUNT}]
        self.records = records or []
        # None: the zone has no http_request_dynamic_redirect entry point ruleset yet
        self.ruleset: dict[str, Any] | None = (
            None if rules is None else {"id": "rs-1", "rules": copy.deepcopy(rules)}
        )
        self.log: list[tuple[str, str]] = []
        self.writes: list[tuple[str, str, Any]] = []

    def __call__(self, method: str, path: str, body: dict[str, Any] | None) -> Any:
        self.log.append((method, path))
        if method != "GET":
            self.writes.append((method, path, body))
        if method == "GET" and (m := re.fullmatch(r"/zones\?name=([\w.]+)&account\.id=(.+)", path)):
            return [z for z in self.zones if (z["name"], z["account"]) == (m[1], m[2])]
        if path.startswith(f"/zones/{ZONE_ID}/dns_records"):
            return self._dns(method, path, body)
        phase = f"/zones/{ZONE_ID}/rulesets/phases/http_request_dynamic_redirect/entrypoint"
        if path == phase and method == "GET":
            if self.ruleset is None:
                raise www.ApiError(404, "could not find entrypoint ruleset")
            return copy.deepcopy(self.ruleset)
        if path == phase and method == "PUT":
            assert body is not None
            self.ruleset = {"id": "rs-1", "rules": [self._stored(r) for r in body["rules"]]}
            return copy.deepcopy(self.ruleset)
        assert self.ruleset is not None
        rules: list[dict[str, Any]] = self.ruleset["rules"]
        if path == f"/zones/{ZONE_ID}/rulesets/rs-1/rules" and method == "POST":
            rules.append(self._stored(body))
            return copy.deepcopy(self.ruleset)
        if (m := re.fullmatch(rf"/zones/{ZONE_ID}/rulesets/rs-1/rules/([\w-]+)", path)) and (
            method == "PATCH"
        ):
            index = next(i for i, r in enumerate(rules) if r["id"] == m[1])
            rules[index] = {**self._stored(body), "id": m[1]}
            return copy.deepcopy(self.ruleset)
        raise AssertionError(f"unexpected call {method} {path}")

    def _dns(self, method: str, path: str, body: Any) -> Any:
        if method == "GET":
            assert "name=www.parlarr.app" in path
            return [r for r in self.records if r["name"] == "www.parlarr.app"]
        if method == "POST":
            self.records.append({**body, "id": f"rec-{len(self.records) + 1}"})
            return self.records[-1]
        record = next(r for r in self.records if path.endswith("/" + r["id"]))
        record.update(body)
        return record

    def _stored(self, rule: Any) -> dict[str, Any]:
        """Cloudflare adds an id, a version and a timestamp to every rule it stores."""
        return {**copy.deepcopy(rule), "id": f"r-{len(self.log)}", "version": "1", "ref": "x"}


def test_creates_the_dns_record_and_the_redirect_rule_in_an_empty_zone() -> None:
    api = FakeCloudflare()
    changes = www.run(api, ACCOUNT)
    assert changes == [
        "DNS: create a proxied AAAA record www.parlarr.app -> 100::",
        "Redirect: create the Single Redirects ruleset with the www rule",
    ]
    assert api.records == [{**www.RECORD, "id": "rec-1"}]
    assert api.records[0]["proxied"] is True
    assert api.ruleset is not None
    [rule] = api.ruleset["rules"]
    assert {k: rule[k] for k in www.RULE} == www.RULE


def test_the_rule_is_a_301_to_the_apex_that_keeps_path_and_query() -> None:
    assert www.RULE["expression"] == '(http.host eq "www.parlarr.app")'
    assert www.RULE["action"] == "redirect" and www.RULE["enabled"] is True
    redirect = www.RULE["action_parameters"]["from_value"]
    assert redirect == {
        "status_code": 301,
        "target_url": {"expression": 'concat("https://parlarr.app", http.request.uri.path)'},
        "preserve_query_string": True,
    }


def test_a_second_run_changes_nothing() -> None:
    api = FakeCloudflare()
    www.run(api, ACCOUNT)
    writes = len(api.writes)
    assert www.run(api, ACCOUNT) == []
    assert len(api.writes) == writes


def test_adds_its_rule_after_the_existing_ones_and_leaves_them_alone() -> None:
    first = {**OTHER_RULE, "id": "r-first", "description": "first"}
    api = FakeCloudflare(rules=[first, OTHER_RULE])
    assert www.run(api, ACCOUNT, zone=ZONE_ID)[-1] == (
        "Redirect: add the www rule after the existing rules"
    )
    assert api.ruleset is not None
    assert api.ruleset["rules"][:2] == [first, OTHER_RULE]
    assert api.ruleset["rules"][2]["description"] == www.DESCRIPTION
    assert [w[0] for w in api.writes if "rulesets" in w[1]] == ["POST"]


def test_updates_its_own_rule_in_place_when_it_differs() -> None:
    stale = copy.deepcopy(www.RULE) | {"id": "r-own"}
    stale["action_parameters"]["from_value"]["status_code"] = 302
    api = FakeCloudflare(rules=[OTHER_RULE, stale, {**OTHER_RULE, "id": "r-last"}])
    assert www.run(api, ACCOUNT, zone=ZONE_ID)[-1] == "Redirect: update the www rule"
    assert api.ruleset is not None
    rules = api.ruleset["rules"]
    assert [r["id"] for r in rules] == ["r-other", "r-own", "r-last"]  # order kept
    assert rules[1]["action_parameters"]["from_value"]["status_code"] == 301
    assert rules[0] == OTHER_RULE
    assert ("PATCH", f"/zones/{ZONE_ID}/rulesets/rs-1/rules/r-own") in api.log


def test_refuses_to_guess_between_two_rules_with_its_description() -> None:
    own = copy.deepcopy(www.RULE)
    api = FakeCloudflare(rules=[{**own, "id": "a"}, {**own, "id": "b"}])
    with pytest.raises(www.ApiError, match="2 rules"):
        www.run(api, ACCOUNT, zone=ZONE_ID)
    assert not [w for w in api.writes if "rulesets" in w[1]]


def test_proxies_an_existing_record_without_changing_where_it_points() -> None:
    record = {
        "id": "rec-9",
        "type": "CNAME",
        "name": "www.parlarr.app",
        "content": "parlarr.app",
        "proxied": False,
    }
    txt = {"id": "rec-8", "type": "TXT", "name": "www.parlarr.app", "content": "x"}
    api = FakeCloudflare(records=[txt, record], rules=[])
    assert www.run(api, ACCOUNT)[0] == "DNS: proxy the CNAME record www.parlarr.app -> parlarr.app"
    assert record["proxied"] is True and record["content"] == "parlarr.app"
    assert txt == {"id": "rec-8", "type": "TXT", "name": "www.parlarr.app", "content": "x"}
    assert not [w for w in api.writes if w[0] == "POST" and "dns_records" in w[1]]


def test_dry_run_reads_but_writes_nothing() -> None:
    api = FakeCloudflare(rules=[OTHER_RULE])
    changes = www.run(api, ACCOUNT, dry_run=True)
    assert len(changes) == 2
    assert api.writes == []
    assert api.records == []


def test_zone_is_looked_up_by_name_in_the_account_unless_given() -> None:
    api = FakeCloudflare(rules=[])
    www.run(api, ACCOUNT)
    assert api.log[0] == ("GET", f"/zones?name=parlarr.app&account.id={ACCOUNT}")
    api = FakeCloudflare(rules=[])
    www.run(api, ACCOUNT, zone=ZONE_ID)
    assert not any(path.startswith("/zones?") for _, path in api.log)
    with pytest.raises(www.ApiError, match=r"zone parlarr\.app not found"):
        www.run(FakeCloudflare(), "another-account")


def test_main_needs_both_secrets(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", ACCOUNT)
    assert www.main([]) == 2
    assert "CLOUDFLARE_API_TOKEN" in capsys.readouterr().err


def test_main_prints_the_changes_and_never_the_token(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    api = FakeCloudflare(rules=[OTHER_RULE])
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "secret-token-value")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setattr(www, "http", lambda token: api)
    assert www.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "dry run, not done: DNS: create" in out and "nothing changed" in out
    assert www.main([]) == 0
    out = capsys.readouterr().out
    assert "done: Redirect: add the www rule" in out
    assert "secret-token-value" not in out


def test_main_reports_an_api_error_without_the_token(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    def refuse(method: str, path: str, body: Any) -> Any:
        raise www.ApiError(403, "Authentication error")

    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "secret-token-value")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", ACCOUNT)
    monkeypatch.setattr(www, "http", lambda token: refuse)
    assert www.main([]) == 1
    captured = capsys.readouterr()
    assert "HTTP 403: Authentication error" in captured.err
    assert "secret-token-value" not in captured.err + captured.out


# --- the HTTP layer, with urlopen replaced ------------------------------------------------------


class Answer(io.BytesIO):
    status = 200

    def __enter__(self) -> Answer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def test_http_sends_the_token_and_returns_the_result(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[urllib.request.Request] = []

    def urlopen(req: urllib.request.Request, timeout: float) -> Answer:
        seen.append(req)
        assert timeout == 30
        return Answer(json.dumps({"success": True, "result": [{"id": "z"}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    api = www.http("tok")
    assert api("POST", "/zones/z/dns_records", {"type": "AAAA"}) == [{"id": "z"}]
    [req] = seen
    assert req.full_url == "https://api.cloudflare.com/client/v4/zones/z/dns_records"
    assert req.get_method() == "POST"
    assert req.get_header("Authorization") == "Bearer tok"
    assert json.loads(req.data or b"") == {"type": "AAAA"}


def test_http_turns_an_error_answer_into_an_api_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def urlopen(req: urllib.request.Request, timeout: float) -> Answer:
        body = io.BytesIO(json.dumps({"success": False, "errors": [{"message": "nope"}]}).encode())
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, body)  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(www.ApiError) as err:
        www.http("tok")("GET", "/zones/z/rulesets/phases/x/entrypoint", None)
    assert err.value.status == 404 and "nope" in str(err.value)
