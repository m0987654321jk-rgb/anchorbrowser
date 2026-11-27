"""server.py — мобильная/публичная версия MySearch (PWA). Только стандартная библиотека.

Запуск:  python server.py            (по умолчанию http://0.0.0.0:8080)
Переменные окружения: HOST, PORT.
Для установки на телефон как приложения нужен HTTPS (Caddy / nginx / хостинг с готовым HTTPS).
"""
import json
import os
import struct
import time
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import mysearch_core as core

MANIFEST = {
    "name": "MySearch", "short_name": "MySearch", "start_url": "/", "display": "standalone",
    "background_color": "#0d1017", "theme_color": "#0d1017",
    "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
              {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
}
SW = "self.addEventListener('fetch',function(){});"
RATE, LIMIT, WINDOW = {}, 20, 60  # не больше 20 поисков в минуту с одного IP


def make_png(size):
    """Градиентная иконка-заглушка (замените на свою)."""
    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            t = (x + y) / (2 * size)
            rows.extend((int(76 + 47 * t), int(201 - 104 * t), int(240 + 15 * t)))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


ICONS = {"/icon-192.png": make_png(192), "/icon-512.png": make_png(512)}


class Handler(BaseHTTPRequestHandler):
    server_version = "MySearch"

    def _send(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _limited(self):
        ip = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()
        now = time.time()
        hits = [t for t in RATE.get(ip, []) if now - t < WINDOW]
        hits.append(now)
        RATE[ip] = hits
        return len(hits) > LIMIT

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            self._send(200, core.render_home(None, core.WEB_MODE), "text/html; charset=utf-8")
        elif u.path == "/search":
            q = urllib.parse.parse_qs(u.query).get("q", [""])[0].strip()[:200]
            if not q:
                self._send(302, b"", "text/plain", {"Location": "/"})
                return
            bang = core.resolve_bang(q)
            if bang:
                self._send(302, b"", "text/plain", {"Location": bang})
            elif self._limited():
                self._send(429, "Слишком много запросов, подождите минуту.".encode("utf-8"),
                           "text/plain; charset=utf-8")
            else:
                self._send(200, core.build_results_page(q, None, core.WEB_MODE), "text/html; charset=utf-8")
        elif u.path == "/manifest.json":
            self._send(200, json.dumps(MANIFEST).encode(), "application/manifest+json")
        elif u.path == "/sw.js":
            self._send(200, SW.encode(), "application/javascript")
        elif u.path in ICONS:
            self._send(200, ICONS[u.path], "image/png", {"Cache-Control": "public, max-age=86400"})
        elif u.path == "/healthz":
            self._send(200, b"ok", "text/plain")
        else:
            self._send(404, b"Not found", "text/plain")

    def log_message(self, *args):  # не пишем запросы пользователей в лог
        pass


if __name__ == "__main__":
    host, port = os.environ.get("HOST", "0.0.0.0"), int(os.environ.get("PORT", "8080"))
    print(f"MySearch: http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
