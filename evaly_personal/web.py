"""Serveur privé en lecture seule. Pas de cookies, de journal d’accès ni de route d’import."""

from base64 import b64encode
from getpass import GetPassWarning, getpass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import secrets
import sys
import time
import warnings

from .codec import Refusal, require

ROOT = Path(__file__).resolve().parent
STATIC = ROOT.parent / "benchmark_web" / "static"
ASSETS = {
    "/preparation/style.css": ("text/css; charset=utf-8", STATIC / "preparation.css"),
    "/decision.css": ("text/css; charset=utf-8", ROOT / "decision.css"),
    "/evaly.svg": ("image/svg+xml", STATIC / "evaly.svg"),
    **{f"/preparation/fonts/{font}.woff2": ("font/woff2", STATIC / "fonts" / f"{font}.woff2")
       for font in ("MonaSans", "GeistMono", "Silkscreen")},
}
CSP = ("default-src 'none'; script-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; "
       "connect-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'")
PAGE = re.compile(r"/(?:revision/([1-9][0-9]{0,5}))?(?:\?filtre=(cibles|pertes|toutes))?")


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, render, password, lifetime):
        require(type(password) is str and 16 <= len(password) <= 128 and password.isascii()
                and password.isprintable(), "invalid_local_password")
        # Identifiant neuf même si le port est réattribué. Le secret n’est jamais imprimé.
        self.user = "evaly-" + secrets.token_hex(6)
        self._expected = b"Basic " + b64encode((self.user + ":" + password).encode("ascii"))
        self.deadline = time.monotonic() + min(lifetime, 900)
        self.owner = os.getpid()
        self.render = render
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host

    def authorized(self, headers):
        values = headers.get_all("Authorization", [])
        return (os.getpid() == self.owner and time.monotonic() < self.deadline
                and len(values) == 1 and secrets.compare_digest(
                    values[0].encode("latin-1"), self._expected))

    def handle_error(self, request, client_address):
        # Fermer le flux défaillant sans imprimer d’en-tête ou de chemin.
        return


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 5

    @property
    def local_server(self) -> LocalServer:
        assert isinstance(self.server, LocalServer)
        return self.server

    def log_message(self, format, *args):
        return

    def send_error(self, code, message=None, explain=None):
        self._reply(405 if code == 501 else code)

    def handle_expect_100(self):
        self._reply(400)
        return False

    def _reply(self, status, content=b"", mime="text/plain; charset=utf-8"):
        self.close_connection = True
        self.send_response_only(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Connection", "close")
        if status == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="Evaly local", charset="UTF-8"')
        self.end_headers()
        if self.command != "HEAD" and content:
            self.wfile.write(content)

    def _local_headers(self):
        h = self.headers
        origin = self.local_server.origin
        refs = h.get_all("Referer", [])
        return (h.get_all("Host", []) == [self.local_server.host]
                and h.get_all("Origin", []) in ([], [origin])
                and h.get_all("Sec-Fetch-Site", []) in ([], ["none"], ["same-origin"])
                and (not refs or (len(refs) == 1 and refs[0].startswith(origin + "/")))
                and not h.get_all("Transfer-Encoding") and h.get_all("Content-Length", []) in ([], ["0"])
                and not h.defects)

    def do_GET(self):
        if not self._local_headers():
            return self._reply(403)
        if not self.local_server.authorized(self.headers):
            return self._reply(401)
        route = PAGE.fullmatch(self.path)
        if self.path not in ASSETS and route is None:
            return self._reply(404)
        try:
            if route is None:
                mime, asset = ASSETS[self.path]
                content = asset.read_bytes()
            else:
                revision, selected = route.groups()
                mime = "text/html; charset=utf-8"
                content = self.local_server.render(int(revision) if revision else None, selected)
        except Exception:
            return self._reply(409, "Rapport indisponible. Contrôlez les pièces locales.".encode())
        if not self.local_server.authorized(self.headers):
            return self._reply(401)
        self._reply(200, content, mime)

    do_HEAD = do_GET


def local_server(render, password, lifetime=900):
    return LocalServer(render, password, lifetime)


def serve(home, dossier):
    from .application import page_for

    require(sys.stdin.isatty() and sys.stderr.isatty(), "interactive_terminal_required")
    page_for(home, dossier)
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            password = getpass("Mot de passe temporaire de votre choix (16 à 128 caractères ASCII) : ")
        except (GetPassWarning, EOFError):
            raise Refusal("interactive_terminal_required") from None
    with local_server(lambda r, f: page_for(home, dossier, r, f), password) as httpd:
        print(f"{httpd.origin}/  ·  Identifiant {httpd.user}  ·  15 minutes  ·  Ctrl+C pour fermer",
              file=sys.stderr, flush=True)
        httpd.timeout = .5
        try:
            while time.monotonic() < httpd.deadline:
                httpd.handle_request()
        except KeyboardInterrupt:
            pass
