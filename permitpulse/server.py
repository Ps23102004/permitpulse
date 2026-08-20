"""Local stdlib HTTP server for the PermitPulse web app."""

from __future__ import annotations

import json
import mimetypes
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from permitpulse import rollups as rollups_mod
from permitpulse.advisor import ask_advisor, extract_zip
from permitpulse.ai_backend import AIBackendError, OllamaBackend
from permitpulse.cities import CITIES, match_city_by_zip
from permitpulse.sources import PermitDataError, default_city_id, load_snapshot, snapshot_path

DEFAULT_PORT = 8471
WEB_DIR = (Path(__file__).resolve().parent.parent / "web").resolve()
_STATIC_ROUTES = {"/": "app.html", "/app.html": "app.html"}


def _resolve_city_id(query: dict, question: str | None = None) -> str | None:
    """The city a request is about, or None if `?city=` names one we don't have.

    Priority: an explicit `?city=` param, then (for /api/ask) a zip code in
    the question that matches one of our registered cities, then whichever
    city was cached most recently.
    """
    requested = (query.get("city") or [None])[0]
    if requested:
        return requested if requested in CITIES else None
    if question:
        zip_code = extract_zip(question)
        if zip_code:
            matched = match_city_by_zip(zip_code)
            if matched:
                return matched.city_id
    return default_city_id()


class Handler(BaseHTTPRequestHandler):
    server_version = "permitpulse/0.1"

    def _send_json(self, status: HTTPStatus, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_static(self, path: str) -> None:
        relative = _STATIC_ROUTES.get(path, unquote(path).lstrip("/"))
        target = (WEB_DIR / relative).resolve()
        if WEB_DIR not in target.parents or not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        body = target.read_bytes()
        content_type, _ = mimetypes.guess_type(str(target))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._route_get()
        except Exception:
            traceback.print_exc(file=sys.stderr)
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal server error"}
            )

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._route_post()
        except Exception:
            traceback.print_exc(file=sys.stderr)
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal server error"}
            )

    def _route_get(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path == "/api/rollups":
            self._handle_rollups(parse_qs(parsed.query))
        elif parsed.path.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        else:
            self._serve_static(parsed.path)

    def _route_post(self) -> None:
        parsed = urlsplit(self.path)
        if parsed.path == "/api/ask":
            self._handle_ask(parse_qs(parsed.query))
        else:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _handle_ask(self, query: dict) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "request body must be JSON"})
            return
        question = (body.get("question") or "").strip() if isinstance(body, dict) else ""
        if not question:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "'question' is required"})
            return

        city_id = _resolve_city_id(query, question)
        if city_id is None:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Unknown city '{(query.get('city') or [''])[0]}'. Registered: {', '.join(sorted(CITIES))}."},
            )
            return
        city = CITIES[city_id]

        snapshot = None
        if city.has_dataset:
            try:
                snapshot = load_snapshot(snapshot_path(city_id))
            except PermitDataError as exc:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
                return
            if snapshot is None or not snapshot.records:
                self._send_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {
                        "error": f"No permit snapshot cached yet for '{city_id}'. Run "
                        f"`permitpulse fetch --city {city_id}` first."
                    },
                )
                return

        try:
            result = ask_advisor(snapshot, question, OllamaBackend(), city=city)
        except AIBackendError as exc:
            self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            return
        self._send_json(HTTPStatus.OK, result)

    def _handle_rollups(self, query: dict) -> None:
        city_id = _resolve_city_id(query)
        if city_id is None:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Unknown city '{(query.get('city') or [''])[0]}'. Registered: {', '.join(sorted(CITIES))}."},
            )
            return
        city = CITIES[city_id]
        if not city.has_dataset:
            self._send_json(HTTPStatus.OK, rollups_mod.no_dataset_scope(city))
            return
        try:
            # Serving is read-only: building a snapshot means paging through an
            # external API, which does not belong inside a request handler.
            snapshot = load_snapshot(snapshot_path(city_id))
            if snapshot is None or not snapshot.records:
                self._send_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {
                        "error": f"No permit snapshot cached yet for '{city_id}'. Run "
                        f"`permitpulse fetch --city {city_id}` first."
                    },
                )
                return
            payload = rollups_mod.build_rollups(snapshot)
        except PermitDataError as exc:
            self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
            return
        self._send_json(HTTPStatus.OK, payload)

    def log_message(self, fmt: str, *args: object) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main(port: int = DEFAULT_PORT) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Serving on http://127.0.0.1:{port}/  (GET /api/rollups, POST /api/ask)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
