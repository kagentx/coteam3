"""The app's own page, served to this computer only.

    GET  /api/<what>?...     what the page shows (app.App.handle)
    POST /api/<what>         what its owner does on the page; the body is JSON
    GET  /...                the page's files (static/)

It listens on 127.0.0.1. That alone does not keep other pages out: any page open in a browser on this computer can
make the browser ask 127.0.0.1. So a request is only answered when it names this server as its host (a name that
merely resolves here is refused), and one that changes something only when it comes from this server's own page and
carries JSON, which a page from elsewhere cannot send without asking first."""
import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import lang

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
BODY_MAX = 4 * 1024 * 1024


def handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass

        def send(self, status, data, kind='application/json; charset=utf-8'):
            self.send_response(status)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(data)

        def answer(self, status, value):
            self.send(status, json.dumps(value, ensure_ascii=False).encode('utf-8'))

        def mine(self):
            """Is this request for this server, by its own name."""
            port = self.server.server_address[1]
            return (self.headers.get('Host') or '') in ('127.0.0.1:%d' % port, 'localhost:%d' % port)

        def own_page(self):
            """Does it come from this server's own page (or from no page at all: a command on this computer)."""
            origin, port = self.headers.get('Origin'), self.server.server_address[1]
            return origin is None or origin in ('http://127.0.0.1:%d' % port, 'http://localhost:%d' % port)

        def serve(self):
            try:
                url = urlparse(self.path)
                path, query = unquote(url.path), {k: v[0] for k, v in parse_qs(url.query).items()}
                if not self.mine():
                    return self.answer(403, {'error': 'not for this server'})
                if path.startswith('/api/'):
                    body = None
                    if self.command == 'POST':
                        try:
                            size = int(self.headers.get('Content-Length') or 0)
                        except ValueError:
                            size = -1
                        if size < 0:        # read(-1) would read on until the connection closes
                            return self.answer(400, {'error': 'not JSON'})
                        if not self.own_page() or 'application/json' not in (self.headers.get('Content-Type') or '') or size > BODY_MAX:
                            return self.answer(403, {'error': 'only from this page, as JSON'})
                        try:
                            body = json.loads(self.rfile.read(size).decode('utf-8')) if size else {}
                        except ValueError:
                            return self.answer(400, {'error': 'not JSON'})
                    out = app.handle(self.command, path[len('/api/'):], query, body, self.headers.get('Accept-Language') or '')
                    return self.answer(*out) if out else self.answer(404, {'error': 'no such thing'})
                if self.command != 'GET':
                    return self.answer(405, {'error': 'GET or POST'})
                # /quick: the quick question window. (/quick/close and /quick/open are where that page goes to be closed
                # or to bring up the main window: the Mac app sees it and does so; a browser just gets the page again.)
                rel = 'index.html' if path in ('/', '') else 'quick.html' if path == '/quick' or path.startswith('/quick/') else path.lstrip('/')
                full = os.path.realpath(os.path.join(STATIC, rel))
                if not full.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(full):
                    return self.answer(404, {'error': 'no such file'})
                with open(full, 'rb') as f:
                    data = f.read()
                if rel in ('index.html', 'quick.html'):        # with the words of every language (coteam3/lang.py)
                    data = lang.page(data.decode('utf-8')).encode('utf-8')
                kind = mimetypes.guess_type(full)[0] or 'application/octet-stream'
                self.send(200, data, kind + ('; charset=utf-8' if kind.startswith('text/') or kind.endswith(('javascript', 'json')) else ''))
            except (BrokenPipeError, ConnectionResetError):
                pass

        do_GET = do_POST = serve

    return Handler


def serve(app, port=8765):
    server = ThreadingHTTPServer(('127.0.0.1', port), handler(app))
    server.daemon_threads = True
    return server
