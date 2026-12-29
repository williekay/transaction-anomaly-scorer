"""HTTP JSON API (stdlib http.server).

GET /health /metrics /scores /accounts/{id}/summary
POST /score /score/batch /accounts/{id}/reset /accounts/{id}/force-feed
     /seed /evaluate
"""
from __future__ import annotations
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse
from .errors import AppError, NotFoundError, ValidationError
from .service import AnomalyService

def _page(query):
    try:
        return {"limit": int(query.get("limit", ["50"])[0]),
                "offset": int(query.get("offset", ["0"])[0])}
    except ValueError as exc:
        raise ValidationError("limit/offset must be integers") from exc

def make_handler(service: AnomalyService):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *args):
            pass
        def _send(self, status, payload):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > 1048576:
                raise ValidationError("request body too large")
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValidationError("body must be JSON") from exc
            if not isinstance(data, dict):
                raise ValidationError("body must be a JSON object")
            return data
        def _route(self, method):
            parsed = urlparse(self.path)
            parts = [unquote(p) for p in parsed.path.split("/") if p]
            query = parse_qs(parsed.query)
            try:
                if method == "GET" and parts == ["health"]:
                    self._send(200, service.health())
                elif method == "GET" and parts == ["metrics"]:
                    self._send(200, service.metrics_snapshot())
                elif method == "GET" and parts == ["scores"]:
                    flagged = query.get("flagged", [None])[0]
                    self._send(200, service.list_scores(
                        account_id=query.get("account_id", [None])[0],
                        flagged=(flagged == "1") if flagged is not None else None,
                        **_page(query)))
                elif method == "GET" and len(parts) == 3 and parts[0] == "accounts" \
                        and parts[2] == "summary":
                    self._send(200, service.summary(parts[1]))
                elif method == "POST" and parts == ["score"]:
                    self._send(200, service.score(self._body()))
                elif method == "POST" and parts == ["score", "batch"]:
                    self._send(200, service.score_batch(self._body().get("transactions", [])))
                elif method == "POST" and len(parts) == 3 and parts[0] == "accounts" \
                        and parts[2] == "reset":
                    self._body(); self._send(200, service.reset(parts[1]))
                elif method == "POST" and len(parts) == 3 and parts[0] == "accounts" \
                        and parts[2] == "force-feed":
                    d = self._body(); d["account_id"] = parts[1]
                    self._send(200, service.force_feed(d))
                elif method == "POST" and parts == ["seed"]:
                    self._body(); self._send(201, service.seed())
                elif method == "POST" and parts == ["evaluate"]:
                    d = self._body()
                    self._send(200, service.evaluate_synthetic(int(d.get("seed", 42))))
                else:
                    raise NotFoundError(f"no route {method} {parsed.path}")
            except AppError as exc:
                self._send(exc.status, {"error": exc.code, "detail": str(exc)})
            except (ValueError, TypeError) as exc:
                self._send(400, {"error": "validation_error", "detail": str(exc)})
            except Exception as exc:
                self._send(500, {"error": "internal_error", "detail": str(exc)})
        def do_GET(self):
            self._route("GET")
        def do_POST(self):
            self._route("POST")
    return Handler

def create_server(service, host, port):
    return ThreadingHTTPServer((host, port), make_handler(service))

def serve_api(service, host, port):
    server = create_server(service, host, port)
    print(f"HTTP API on http://{host}:{port} (GET /health /scores)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
