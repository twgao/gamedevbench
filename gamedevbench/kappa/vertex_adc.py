"""Credentials for Gemini on Vertex AI inside the solver sandbox.

Vertex AI takes Google Cloud credentials, not a Gemini API key. Where service-account key files are not
allowed, the remaining unattended credential is a short-lived access token minted outside the sandbox
(`kappa/vertex_token_push.sh`). The benchmark stages the current token file in the solver's private home;
this module serves it on loopback in the shape of the Compute Engine metadata server, which is the last
step of Application Default Credentials, so the vendor CLI finds it without any file of its own format.

The token file is JSON: {"access_token", "expires_at" (unix seconds), "project", "location"}.
"""

from __future__ import annotations

import http.server
import json
import threading
import time
from pathlib import Path
from typing import Optional

TOKEN_FILE = Path(".config") / "kappa-gdb" / "vertex_token.json"


def load(home: Optional[Path] = None) -> Optional[dict]:
    """The staged token record, or None when this run does not use Vertex AI."""
    path = (home or Path.home()) / TOKEN_FILE
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if record.get("access_token") and record.get("project") else None


def seconds_left(record: dict) -> float:
    return float(record.get("expires_at") or 0) - time.time()


class MetadataStandIn:
    """Answers the three metadata paths a Google auth library asks for; everything else is 404."""

    def __init__(self, record: dict):
        self.record = record
        self._server: Optional[http.server.ThreadingHTTPServer] = None

    def start(self) -> "MetadataStandIn":
        record = self.record

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # keep the solver's output free of request lines
                pass

            def do_GET(self):
                path = self.path.split("?")[0].rstrip("/")
                body, kind = None, "application/text"
                if path.endswith("/service-accounts/default/token"):
                    body = json.dumps({"access_token": record["access_token"], "token_type": "Bearer",
                                       "expires_in": max(1, int(seconds_left(record)))})
                    kind = "application/json"
                elif path.endswith("/project/project-id"):
                    body = str(record["project"])
                elif path.endswith("/service-accounts/default/email"):
                    body = str(record.get("email") or "default")
                data = (body or "").encode()
                self.send_response(200 if body is not None else 404)
                self.send_header("Metadata-Flavor", "Google")
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self._server.server_address[1]}"

    def environment(self) -> dict:
        """Variables that switch the Antigravity CLI to Application Default Credentials on this project."""
        return {"AGY_ADC_AUTH": "true", "GCE_METADATA_HOST": self.host,
                "GOOGLE_CLOUD_QUOTA_PROJECT": str(self.record["project"]),
                "GOOGLE_CLOUD_LOCATION": str(self.record.get("location") or "global"),
                "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
