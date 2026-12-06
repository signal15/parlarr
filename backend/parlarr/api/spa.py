"""The built frontend (``frontend/dist``) on the same port, under the URL base (brief D8).

Static files are public. Page paths fall back to ``index.html`` with ``<base href>`` set to
the URL base; they need a UI session except the ``/login`` (forms mode only) and ``/setup/*``
shells.
"""

import re
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

import parlarr
from parlarr.api.deps import auth_state, basic_challenge, general_settings, ui_authorized
from parlarr.core.errors import NotFound, Unauthorized
from parlarr.core.paths import PathNotAllowedError, resolve_within

# backend/parlarr/__init__.py -> repository root; the Docker image keeps the same layout.
DIST_DIR = Path(parlarr.__file__).resolve().parents[2] / "frontend" / "dist"
_BASE_TAG = re.compile(r"<base\s[^>]*>", re.IGNORECASE)

router = APIRouter(include_in_schema=False)


def _is_shell(path: str) -> bool:
    return path in ("login", "setup") or path.startswith("setup/")


def _index(url_base: str) -> HTMLResponse:
    index = DIST_DIR / "index.html"
    if not index.is_file():
        raise NotFound("The web interface is not built (frontend/dist is missing)")
    html = index.read_text(encoding="utf-8")
    tag = f'<base href="{url_base}/">'
    html, found = _BASE_TAG.subn(tag, html, count=1)
    if not found:
        html = html.replace("<head>", f"<head>{tag}", 1)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


def _static(path: str) -> FileResponse | None:
    if not path or path == "index.html":
        return None
    try:
        file = resolve_within(DIST_DIR / path, [DIST_DIR])
    except PathNotAllowedError:
        return None
    if not file.is_file():
        return None
    # Vite puts content-hashed bundles in assets/; everything else may change between builds.
    hashed = path.startswith("assets/")
    cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
    return FileResponse(file, headers={"Cache-Control": cache})


@router.get("/{path:path}")
async def spa(path: str, request: Request) -> Response:
    if path == "api" or path.startswith("api/"):
        raise NotFound("Not found")
    static = _static(path)
    if static is not None:
        return static
    # A missing bundle must not get index.html, and dot segments never name a page.
    if path.startswith("assets/") or ".." in path.split("/"):
        raise NotFound("Not found")
    base = request.app.state.config.url_base
    if path == "login" and general_settings().auth_method == "basic":
        # Basic mode has no login page; the page gate of "/" sends the browser's login prompt.
        return RedirectResponse(f"{base}/", status_code=303)
    if _is_shell(path):
        return _index(base)
    return await page_gate(request) or _index(base)


async def page_gate(request: Request) -> Response | None:
    """``None`` when the UI session allows the page; otherwise the redirect to ``/setup`` (no
    user yet) or ``/login?returnUrl=…`` (forms), or the Basic challenge."""
    base = request.app.state.config.url_base
    if auth_state(request).setup_required:
        return RedirectResponse(f"{base}/setup", status_code=303)
    if await ui_authorized(request):
        return None
    challenge = basic_challenge(general_settings())
    if challenge is not None:
        raise Unauthorized("Log in to the web interface first", headers=challenge)
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"{base}/login?returnUrl={quote(target, safe='')}", 303)
