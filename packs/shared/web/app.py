"""The local UI's React app: its shell, built assets, and cached profile-image signing.

Flow: the review server (and the People test server) asks `AppRoutes.get` first.
GET `/install` (installation), `/` (the review flow), `/people`, `/searches`, `/searches/run`, `/accounts`, `/tasks` or `/agent` (any
query) -> `app.html`, a `#root` mount whose asset URLs are absolute so any nested route resolves them; GET `/app/assets/app.js|app.css` -> the build in
the repo's `web/dist/` (see `web/README.md`). POST `/api/profile-image/sign/batch` signs
LinkedIn CDN URLs server-side for the gateway's saved images. POST `/api/linkedin/mutuals` ({url})
looks up one person's mutual connections through this Mac's LinkedIn session (the search drawer's
Get Mutuals). Everything else falls through.

Changelog:
  2026-11-13: POST /api/linkedin/mutuals, the search drawer's Get Mutuals.
  2026-11-09: /companies searches the local index or a selected Powerset set.
  2026-10-13: /settings is an app page.
  2026-10-08: the shell also answers /agent (the desktop app's Codex agent).
  2026-10-08: /sets is an app page.
  2026-10-02: the shell answers /install before project dependencies are ready.
  2026-09-26: created; replaces share/web's People page and /people/assets.
  2026-09-26: the shell also answers /searches and /searches/run (the Searches page).
  2026-09-28: the shell also answers /accounts and /tasks (Accounts, Scheduled tasks; Refresh since 2026-11-03).
  2026-09-30: the shell also answers /review (the Review page).
  2026-10-01: the Review page is `/`; /review is gone with the Jinja page it stood beside.
"""

from __future__ import annotations

import urllib.parse
import urllib.request
import urllib.error
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from packs.shared.web.profile_images import post_profile_images

WEB_DIST = Path(__file__).resolve().parents[3] / "web" / "dist"
APP_HTML = Path(__file__).resolve().parent / "app.html"
ASSET_PREFIX = "/app/assets/"
# The paths the React router owns; the server answers each with the shell page.
PAGE_PATHS = frozenset({"/", "/home", "/install", "/permission", "/people", "/people/logbook", "/logbook", "/logbook/read", "/companies", "/searches", "/searches/run", "/workspaces", "/sets", "/leaderboard", "/accounts", "/tasks", "/agent", "/settings", "/team", "/hillclimb", "/onboarding", "/onboarding/signup", "/onboarding/codex", "/onboarding/linkedin", "/onboarding/setup", "/onboarding/sources", "/onboarding/import"})
ASSETS = {
    "app.js": (WEB_DIST / "app.js", "text/javascript; charset=utf-8"),
    "app.css": (WEB_DIST / "app.css", "text/css; charset=utf-8"),
    "HALMatex-Regular.woff2": (WEB_DIST / "HALMatex-Regular.woff2", "font/woff2"),
}


class AppRoutes:
    """The app and avatar routes, mountable in any stdlib handler."""

    def get(self, handler: BaseHTTPRequestHandler, parsed: urllib.parse.ParseResult) -> bool:
        if parsed.path in {"/api/autocomplete/locations", "/api/autocomplete/roles"}:
            from packs.powerset.primitives.pull_runtime_keys.pull_runtime_keys import api_base, bearer_token

            query = urllib.parse.parse_qs(parsed.query).get("q", [""])[0][:100]
            if parsed.path.endswith("/roles"):
                taxonomy = json.loads((WEB_DIST.parents[1] / "packs/search/data/roles/canonical_role_taxonomy.json").read_text())
                roles = sorted({role for department in taxonomy["departments"].values() for role in department["functions"]})
                suggestions = [{"id": role, "display_value": role.replace("_", " ").title()}
                               for role in roles if query.casefold() in role.replace("_", " ").casefold()][:20]
                _send(handler, json.dumps({"suggestions": suggestions}).encode(), "application/json", cache="no-store")
                return True
            env_file = Path.cwd() / ".env"
            try:
                request = urllib.request.Request(
                    api_base(env_file) + parsed.path.replace("/api/", "/v2/", 1)
                    + "?" + urllib.parse.urlencode({"q": query, "limit": 20}),
                    headers={"Authorization": f"Bearer {bearer_token(env_file)}"},
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    _send(handler, response.read(), "application/json", cache="no-store")
            except SystemExit:
                _send(handler, b"Sign in to Powerset to search suggestions.", "text/plain",
                      cache="no-store", status=HTTPStatus.UNAUTHORIZED)
            except urllib.error.HTTPError as error:
                _send(handler, b"Could not load suggestions.", "text/plain", cache="no-store",
                      status=HTTPStatus(error.code))
            except OSError:
                _send(handler, b"Could not reach Powerset.", "text/plain", cache="no-store",
                      status=HTTPStatus.BAD_GATEWAY)
            return True
        if parsed.path in PAGE_PATHS:
            _send(handler, APP_HTML.read_bytes(), "text/html; charset=utf-8", cache="no-store")
            return True
        if not parsed.path.startswith(ASSET_PREFIX):
            return False
        asset = ASSETS.get(parsed.path[len(ASSET_PREFIX):])
        if asset is None:
            _send(handler, b"not found", "text/plain", cache="no-store", status=HTTPStatus.NOT_FOUND)
        else:
            _send(handler, asset[0].read_bytes(), asset[1], cache="no-cache")
        return True

    def post(self, handler: BaseHTTPRequestHandler, parsed: urllib.parse.ParseResult) -> bool:
        if parsed.path in {"/api/companies/search", "/api/companies/attribution"}:
            from packs.shared.web import companies

            def run() -> dict:
                body = json.loads(handler.rfile.read(int(handler.headers.get("Content-Length", 0))))
                if parsed.path == "/api/companies/attribution":
                    return companies.attribution(body)
                return companies.search(body)

            _company_response(handler, run)
            return True
        if parsed.path == "/api/linkedin/mutuals":
            body, status = _mutuals(handler)
            _send(handler, body, "application/json", cache="no-store", status=status)
            return True
        return post_profile_images(handler, parsed)


def _mutuals(handler: BaseHTTPRequestHandler) -> tuple[bytes, HTTPStatus]:
    """The drawer's Get Mutuals: one person through linkedin_session.mutuals (its budget and cache;
    a first-degree connection is looked up too, since the click asks for this person), answered as
    that person's row plus the day's count."""
    from packs.ingestion.primitives.discover.linkedin import linkedin_session

    try:
        url = str(json.loads(handler.rfile.read(int(handler.headers.get("Content-Length", 0))))["url"])
        result = linkedin_session.mutuals([url], skip_connected=False)
    except (ValueError, KeyError) as error:
        return json.dumps({"error": str(error)}).encode(), HTTPStatus.BAD_REQUEST
    except RuntimeError as error:  # signed out, profile in use, no browser
        return json.dumps({"error": str(error)}).encode(), HTTPStatus.CONFLICT
    row = {**result["rows"][0], "requests_today": result["requests_today"], "day_cap": result["day_cap"]}
    if result["status"] != "completed":
        row["error"] = "LinkedIn asked to slow down; try again tomorrow."
    return json.dumps(row).encode(), HTTPStatus.OK


def _company_response(handler: BaseHTTPRequestHandler, read) -> None:
    status = HTTPStatus.OK
    try:
        body = json.dumps(read()).encode()
    except urllib.error.HTTPError as error:
        status = HTTPStatus(error.code)
        body = error.read()
    except FileNotFoundError as error:
        status = HTTPStatus.CONFLICT
        body = json.dumps({"error": str(error)}).encode()
    except SystemExit:
        status = HTTPStatus.UNAUTHORIZED
        body = b'{"error":"Sign in to Powerset to search companies."}'
    except ValueError as error:
        status = HTTPStatus.BAD_REQUEST
        body = json.dumps({"error": str(error)}).encode()
    except OSError:
        status = HTTPStatus.BAD_GATEWAY
        body = b'{"error":"Could not reach Powerset."}'
    _send(handler, body, "application/json", cache="no-store", status=status)


def _send(handler: BaseHTTPRequestHandler, body: bytes, content_type: str, *, cache: str,
          status: HTTPStatus = HTTPStatus.OK) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", cache)
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(body)
