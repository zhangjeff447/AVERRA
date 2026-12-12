"""Serve the LOCAL viewers on loopback only. No action endpoints, no writes.

/                -> Anchor Neural Core (anchor-ui/)
/legacy          -> previous ETF Neural Core build (local-dist/)
/api/anchor      -> read-only Anchor records (anchor_adapter)
/api/observations-> previous read-only ETF records (unchanged)
/api/spider      -> guardian status + real events + public news for the guardian spider (spider_feed, news)
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import sys
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import unquote, urlsplit
from adapter import Reader
from anchor_adapter import AnchorReader
from market import MarketFeed
from news import NewsFeed
from spider_feed import SpiderFeed

BASE = Path(__file__).resolve().parents[1]
DIST = BASE / 'local-dist'
ANCHOR_UI = BASE / 'anchor-ui'
PORT = 5180
HEADER = 'read-only-v1'


def static(root, relative):
    file = (root / relative).resolve()
    if not file.is_relative_to(root.resolve()) or not file.is_file():
        return None
    return file


def tail_research():
    reporter = BASE.parent / 'production/etf-duo-reporter'
    if not (reporter / 'config/tail-context.json').is_file():
        return []
    config = json.loads((reporter / 'config/tail-context.json').read_text())
    config['show_short'] = False
    sys.path.insert(0, str(reporter))
    try:
        from research.tail_context import display_lines
    finally:
        sys.path.remove(str(reporter))
    now = datetime.now(ZoneInfo('America/New_York'))
    state, day = reporter / 'state', now.date().isoformat()
    if not any((state / 'tail-m1' / f'{day}{suffix}.json').is_file() for suffix in ('', '-gamma')):
        return []
    return display_lines(state, day, config, as_of=now)


class Handler(BaseHTTPRequestHandler):
    reader = Reader()
    anchor = AnchorReader()
    market = MarketFeed()
    news = NewsFeed(symbols=lambda: Handler.anchor.snapshot().get('basket') or [])
    spider = SpiderFeed(news=news)

    def respond(self, status, body=b'', content_type='text/plain; charset=utf-8'):
        self.send_response(status)
        for k, v in {'Content-Type': content_type, 'Content-Length': str(len(body)), 'Cache-Control': 'no-store',
                     'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
                     'Cross-Origin-Resource-Policy': 'same-origin', 'Referrer-Policy': 'no-referrer',
                     'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def api(self, build):
        if self.headers.get('X-Neural-Local') != HEADER:
            return self.respond(403)
        try:
            body = json.dumps(build(), allow_nan=False).encode()
        except Exception:
            return self.respond(503, b'{"error":"OBSERVER_UNAVAILABLE"}', 'application/json')
        return self.respond(200, body, 'application/json; charset=utf-8')

    def do_GET(self):
        port = self.server.server_port
        origins = {f'http://127.0.0.1:{port}', f'http://localhost:{port}'}
        if self.headers.get('Host') not in {f'127.0.0.1:{port}', f'localhost:{port}'}:
            return self.respond(403)
        if self.headers.get('Origin') not in origins | {None} or self.headers.get('Sec-Fetch-Site') == 'cross-site':
            return self.respond(403)
        path = urlsplit(self.path).path
        if path == '/api/anchor':
            return self.api(lambda: dict(self.anchor.snapshot(), market_quote=self.market.snapshot()))
        if path == '/api/tail':
            return self.api(lambda: {'lines': tail_research()})
        if path == '/api/spider':
            return self.api(self.spider.snapshot)
        if path == '/api/observations':
            def legacy():
                snapshot = self.reader.snapshot()
                snapshot['market_quote'] = self.market.snapshot()
                return snapshot
            return self.api(legacy)
        if path in ('/', '/index.html'):
            file = static(ANCHOR_UI, 'index.html')
        elif path.startswith('/anchor-assets/'):
            file = static(ANCHOR_UI / 'assets', unquote(path)[len('/anchor-assets/'):])
        elif path in ('/legacy', '/legacy/'):
            file = static(DIST, 'local.html')
        elif path.startswith('/assets/'):
            file = static(DIST, unquote(path).lstrip('/'))
        else:
            file = None
        if file is None:
            return self.respond(404)
        return self.respond(200, file.read_bytes(), mimetypes.guess_type(str(file))[0] or 'application/octet-stream')

    def do_POST(self): self.respond(405)
    do_PUT = do_POST
    do_PATCH = do_POST
    do_DELETE = do_POST
    do_OPTIONS = do_POST

    def log_message(self, *_): pass


if __name__ == '__main__':
    if not (ANCHOR_UI / 'index.html').is_file():
        raise SystemExit('anchor-ui/index.html missing')
    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    Handler.market.start()
    Handler.news.start()
    print(f'LOCAL READ-ONLY observer (Anchor): http://127.0.0.1:{PORT}/', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
