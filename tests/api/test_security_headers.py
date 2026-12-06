"""Security headers and CSP; the session-only OpenAPI document and Swagger UI."""

import re
from collections import Counter
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.api import public
from tests.plugins.app import PASSWORD, REMOTE_CLIENT, SetupDone, make_client

pytestmark = pytest.mark.anyio

CSP = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self' ws: wss:; frame-ancestors 'none'"
)


async def test_headers_on_api_spa_and_errors(
    anon_client: httpx2.AsyncClient, setup_done: SetupDone, dist_dir: Path
) -> None:
    for path in ("/ping", "/login", "/api/v1/system/status", "/assets/index-abc123.js"):
        response = await anon_client.get(path)
        assert response.headers["x-content-type-options"] == "nosniff", path
        assert response.headers["referrer-policy"] == "no-referrer", path
        assert response.headers["x-frame-options"] == "DENY", path
        assert response.headers["content-security-policy"] == CSP, path


async def test_openapi_and_docs_need_a_session(app: FastAPI, setup_done: SetupDone) -> None:
    """SEC-16: the schema and Swagger UI are session routes; the docs page has no inline
    script, SRI-pinned CDN assets and its own CSP."""
    async with make_client(app, REMOTE_CLIENT, api_key=setup_done.api_key) as client:
        assert (await client.get("/api/openapi.json")).status_code == 401  # the key is not enough
        assert (await client.get("/api/docs/init.js")).status_code == 401
        page = await client.get("/api/docs")
        assert page.status_code == 303
        assert page.headers["location"] == "/login?returnUrl=%2Fapi%2Fdocs"
        await client.post("/login", data={"username": "admin", "password": PASSWORD})
        document = await client.get("/api/openapi.json")
        docs = await client.get("/api/docs")
        init = await client.get("/api/docs/init.js")
    assert document.status_code == 200
    spec = document.json()
    assert spec["info"]["title"] == "Parlarr"
    assert "/api/v1/system/status" in spec["paths"]
    assert "APIKeyHeader" in spec["components"]["securitySchemes"]
    operation_ids = [
        operation["operationId"] for item in spec["paths"].values() for operation in item.values()
    ]
    assert not [name for name, count in Counter(operation_ids).items() if count > 1]
    assert "get_system_status" in operation_ids
    status = spec["paths"]["/api/v1/system/status"]["get"]
    assert status["tags"] == ["system"]
    assert "ErrorResponse" in str(status["responses"]["401"])

    assert docs.status_code == 200
    assert docs.headers["content-security-policy"] == public.DOCS_CSP
    assert docs.headers.get_list("content-security-policy") == [public.DOCS_CSP]
    assert "script-src 'self' https://cdn.jsdelivr.net;" in public.DOCS_CSP
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", docs.text, re.S)
    assert scripts and all(body == "" for body in scripts)  # no inline script
    assert "onload=" not in docs.text and "javascript:" not in docs.text
    cdn = f"https://cdn.jsdelivr.net/npm/swagger-ui-dist@{public.SWAGGER_UI_VERSION}"
    assert re.fullmatch(r"\d+\.\d+\.\d+", public.SWAGGER_UI_VERSION)  # exact, not a range
    for tag in re.findall(r"<(?:script|link)\b[^>]*>", docs.text):
        if "cdn.jsdelivr.net" in tag:
            assert cdn in tag
            assert re.search(r'integrity="sha384-[A-Za-z0-9+/]{64}"', tag), tag
            assert 'crossorigin="anonymous"' in tag
    assert (
        f'<script src="{cdn}/swagger-ui-bundle.js" integrity="{public.SWAGGER_UI_JS_SRI}"'
        in docs.text
    )
    assert f'href="{cdn}/swagger-ui.css" integrity="{public.SWAGGER_UI_CSS_SRI}"' in docs.text
    assert '<script src="/api/docs/init.js"></script>' in docs.text

    assert init.status_code == 200
    assert init.headers["content-type"].startswith("text/javascript")
    assert '"/api/openapi.json"' in init.text
