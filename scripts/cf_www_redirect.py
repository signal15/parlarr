#!/usr/bin/env python3
"""Send www.parlarr.app to https://parlarr.app (docs/maintainers/docs-site.md). Stdlib only.

Makes sure that, in the Cloudflare zone parlarr.app:

1. www.parlarr.app has a proxied DNS record (without one, Cloudflare never sees the requests).
   An existing A, AAAA or CNAME record is switched to proxied if needed; otherwise the script
   creates a proxied AAAA record to 100::, the placeholder address for a host that only redirects.
2. The zone's Single Redirects (the entry point ruleset of the http_request_dynamic_redirect
   phase) hold a rule that answers every request to www.parlarr.app with a 301 to
   https://parlarr.app, keeping the path and the query string.

The rule is recognised by its description. The script creates or updates only that rule and
never deletes, disables or reorders another; a new rule goes last. Running it again changes
nothing. It prints every change, and with --dry-run only what it would change.

    export CLOUDFLARE_API_TOKEN=... CLOUDFLARE_ACCOUNT_ID=...
    python3 scripts/cf_www_redirect.py [--dry-run]

CLOUDFLARE_ZONE_ID is optional; without it the zone is looked up by its name in the account.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

API = "https://api.cloudflare.com/client/v4"
ZONE = "parlarr.app"
HOST = "www.parlarr.app"
PHASE = "http_request_dynamic_redirect"
DESCRIPTION = "parlarr-site: www.parlarr.app to https://parlarr.app (scripts/cf_www_redirect.py)"
RULE: dict[str, Any] = {
    "description": DESCRIPTION,
    "expression": f'(http.host eq "{HOST}")',
    "action": "redirect",
    "action_parameters": {
        "from_value": {
            "status_code": 301,
            "target_url": {"expression": f'concat("https://{ZONE}", http.request.uri.path)'},
            "preserve_query_string": True,
        }
    },
    "enabled": True,
}
RECORD = {
    "type": "AAAA",
    "name": HOST,
    "content": "100::",
    "proxied": True,
    "ttl": 1,  # automatic
    "comment": "Redirects to https://parlarr.app (scripts/cf_www_redirect.py)",
}

# (method, path, JSON body or None) -> the "result" of Cloudflare's answer
Request = Callable[[str, str, dict[str, Any] | None], Any]


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


def http(token: str) -> Request:
    """Calls to the Cloudflare API with the token. The token is never printed."""

    def request(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        # The URL is the fixed https:// API base plus a path built here (S310).
        req = urllib.request.Request(  # noqa: S310
            API + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as response:  # noqa: S310
                status, payload = response.status, json.load(response)
        except urllib.error.HTTPError as err:  # Cloudflare explains its 4xx answers in JSON
            with err:
                try:
                    status, payload = err.code, json.load(err)
                except ValueError:
                    status, payload = err.code, {}
        if not payload.get("success"):
            errors = payload.get("errors") or [{"message": "no answer"}]
            raise ApiError(status, "; ".join(str(e.get("message", e)) for e in errors))
        return payload.get("result")

    return request


def zone_id(api: Request, account: str) -> str:
    zones = api("GET", f"/zones?name={ZONE}&account.id={account}", None) or []
    if not zones:
        raise ApiError(404, f"zone {ZONE} not found in the account (has the token Zone Read?)")
    return str(zones[0]["id"])


def ensure_dns(api: Request, zone: str, dry_run: bool) -> list[str]:
    records = api("GET", f"/zones/{zone}/dns_records?name={HOST}&per_page=100", None) or []
    records = [r for r in records if r.get("type") in {"A", "AAAA", "CNAME"}]
    if not records:
        if not dry_run:
            api("POST", f"/zones/{zone}/dns_records", RECORD)
        return [f"DNS: create a proxied AAAA record {HOST} -> 100::"]
    changes = []
    for record in records:
        if not record.get("proxied"):
            if not dry_run:
                api("PATCH", f"/zones/{zone}/dns_records/{record['id']}", {"proxied": True})
            changes.append(f"DNS: proxy the {record['type']} record {HOST} -> {record['content']}")
    return changes


def ensure_rule(api: Request, zone: str, dry_run: bool) -> list[str]:
    try:
        ruleset = api("GET", f"/zones/{zone}/rulesets/phases/{PHASE}/entrypoint", None)
    except ApiError as err:
        if err.status != 404:
            raise
        ruleset = None
    if ruleset is None:  # no Single Redirects yet: the entry point ruleset starts with our rule
        if not dry_run:
            api("PUT", f"/zones/{zone}/rulesets/phases/{PHASE}/entrypoint", {"rules": [RULE]})
        return ["Redirect: create the Single Redirects ruleset with the www rule"]
    own = [r for r in ruleset.get("rules") or [] if r.get("description") == DESCRIPTION]
    if len(own) > 1:
        raise ApiError(409, f"{len(own)} rules are described {DESCRIPTION!r}: delete all but one")
    path = f"/zones/{zone}/rulesets/{ruleset['id']}/rules"
    if not own:
        if not dry_run:
            api("POST", path, RULE)  # appended after the existing rules
        return ["Redirect: add the www rule after the existing rules"]
    if all(own[0].get(key) == value for key, value in RULE.items()):
        return []
    if not dry_run:
        api("PATCH", f"{path}/{own[0]['id']}", RULE)  # keeps its position
    return ["Redirect: update the www rule"]


def run(api: Request, account: str, zone: str = "", dry_run: bool = False) -> list[str]:
    zone = zone or zone_id(api, account)
    return ensure_dns(api, zone, dry_run) + ensure_rule(api, zone, dry_run)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="only print what would change")
    args = parser.parse_args(argv)
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
    if not token or not account:
        missing = "CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID"
        print(f"cf_www_redirect: set {missing} (publish environment)", file=sys.stderr)
        return 2
    try:
        changes = run(http(token), account, os.environ.get("CLOUDFLARE_ZONE_ID", ""), args.dry_run)
    except (ApiError, urllib.error.URLError) as err:
        print(f"cf_www_redirect: Cloudflare API error: {err}", file=sys.stderr)
        return 1
    for change in changes:
        print(f"{'dry run, not done' if args.dry_run else 'done'}: {change}")
    state = "dry run, nothing changed" if args.dry_run else f"{HOST} redirects to https://{ZONE}"
    print(f"cf_www_redirect: {len(changes)} change(s); {state}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
