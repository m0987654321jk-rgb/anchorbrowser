"""vpn_core.py — встроенный VPN (без Qt): подписка -> sing-box -> локальный прокси для браузера.

Схема: ядро sing-box всегда слушает 127.0.0.1:<порт> (inbound "mixed": SOCKS5 + HTTP).
Браузер (Chromium) и Python-запросы всегда ходят на этот порт.
 • VPN выключен -> ядро работает с outbound "direct";
 • VPN включён  -> ядро перезапускается с outbound на выбранный сервер.
Если ядро упало при включённом VPN, трафик просто не идёт (естественный kill-switch).
"""
import atexit
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import netutil
from database import APP_DIR

CORE_DIR = APP_DIR / "core"
SETTINGS_FILE = APP_DIR / "vpn.json"
EXE = "sing-box.exe" if os.name == "nt" else "sing-box"
DEFAULTS = {"sub_url": "", "servers": [], "selected": 0, "autoconnect": False}


# ====================== разбор ссылок ======================
def _b64(s: str) -> str:
    s = s.strip().replace("-", "+").replace("_", "/")
    return base64.b64decode(s + "=" * (-len(s) % 4)).decode("utf-8", "replace")


def _tls(q, host, default_on=False):
    sec = (q.get("security") or ("tls" if default_on else "none")).lower()
    if sec not in ("tls", "reality"):
        return None
    tls = {"enabled": True, "server_name": q.get("sni") or q.get("peer") or host}
    fp = q.get("fp")
    if fp or sec == "reality":
        tls["utls"] = {"enabled": True, "fingerprint": fp or "chrome"}
    if q.get("alpn"):
        tls["alpn"] = [a for a in q["alpn"].split(",") if a]
    if q.get("allowInsecure") in ("1", "true") or q.get("insecure") in ("1", "true"):
        tls["insecure"] = True
    if sec == "reality":
        tls["reality"] = {"enabled": True, "public_key": q.get("pbk", ""), "short_id": q.get("sid", "")}
    return tls


def _transport(q, host):
    """None — обычный TCP, False — транспорт не поддерживается sing-box (например xhttp)."""
    t = (q.get("type") or "tcp").lower()
    if t in ("tcp", "raw", "none", ""):
        return None
    path = q.get("path") or "/"
    if t == "ws":
        return {"type": "ws", "path": path, "headers": {"Host": q.get("host") or host}}
    if t == "grpc":
        return {"type": "grpc", "service_name": q.get("serviceName") or q.get("path") or ""}
    if t in ("http", "h2"):
        return {"type": "http", "host": [h for h in (q.get("host") or host).split(",") if h], "path": path}
    if t == "httpupgrade":
        return {"type": "httpupgrade", "host": q.get("host") or host, "path": path}
    return False


def _parse_vless_trojan(link, scheme):
    u = urllib.parse.urlsplit(link)
    q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
    host, port = u.hostname, u.port
    if not host or host == "0.0.0.0" or not port:
        return None
    cred = urllib.parse.unquote(u.username or "")
    ob = {"type": scheme, "tag": "proxy", "server": host, "server_port": port}
    if scheme == "vless":
        ob["uuid"] = cred
        if q.get("flow"):
            ob["flow"] = q["flow"]
    else:
        ob["password"] = cred
    tls = _tls(q, host, default_on=(scheme == "trojan"))
    if tls:
        ob["tls"] = tls
    tr = _transport(q, host)
    if tr is False:
        return None
    if tr:
        ob["transport"] = tr
    return {"name": urllib.parse.unquote(u.fragment) or host, "outbound": ob}


def _parse_vmess(link):
    d = json.loads(_b64(link[len("vmess://"):]))
    host, port = d["add"], int(d["port"])
    ob = {"type": "vmess", "tag": "proxy", "server": host, "server_port": port, "uuid": d["id"],
          "security": d.get("scy") or "auto", "alter_id": int(d.get("aid") or 0)}
    q = {"type": d.get("net", "tcp"), "path": d.get("path", "/"), "host": d.get("host", ""),
         "sni": d.get("sni", ""), "alpn": d.get("alpn", ""), "fp": d.get("fp", ""),
         "security": "tls" if d.get("tls") == "tls" else "none", "serviceName": d.get("path", "")}
    tls = _tls(q, host)
    if tls:
        ob["tls"] = tls
    tr = _transport(q, host)
    if tr is False:
        return None
    if tr:
        ob["transport"] = tr
    return {"name": d.get("ps") or host, "outbound": ob}


def _parse_ss(link):
    body = link[len("ss://"):]
    if "plugin=" in body:
        return None
    name = ""
    if "#" in body:
        body, frag = body.split("#", 1)
        name = urllib.parse.unquote(frag)
    body = body.split("?", 1)[0].rstrip("/")
    if "@" in body:
        userinfo, hostport = body.rsplit("@", 1)
        userinfo = _b64(userinfo) if ":" not in userinfo else urllib.parse.unquote(userinfo)
    else:
        userinfo, hostport = _b64(body).rsplit("@", 1)
    method, password = userinfo.split(":", 1)
    host, port = hostport.rsplit(":", 1)
    host = host.strip("[]")
    return {"name": name or host, "outbound": {"type": "shadowsocks", "tag": "proxy", "server": host,
                                               "server_port": int(port), "method": method, "password": password}}


def _parse_hy2(link):
    u = urllib.parse.urlsplit(link)
    q = dict(urllib.parse.parse_qsl(u.query, keep_blank_values=True))
    ob = {"type": "hysteria2", "tag": "proxy", "server": u.hostname, "server_port": u.port or 443,
          "password": urllib.parse.unquote(u.username or ""),
          "tls": {"enabled": True, "server_name": q.get("sni") or u.hostname,
                  "insecure": q.get("insecure") in ("1", "true")}}
    if q.get("obfs"):
        ob["obfs"] = {"type": q["obfs"], "password": q.get("obfs-password", "")}
    return {"name": urllib.parse.unquote(u.fragment) or u.hostname, "outbound": ob}


def parse_link(link: str):
    link = link.strip()
    scheme = link.split("://", 1)[0].lower()
    try:
        if scheme in ("vless", "trojan"):
            return _parse_vless_trojan(link, scheme)
        if scheme == "vmess":
            return _parse_vmess(link)
        if scheme == "ss":
            return _parse_ss(link)
        if scheme in ("hysteria2", "hy2"):
            return _parse_hy2(link)
    except Exception:
        return None
    return None


def fetch_subscription(url: str):
    data, _, cs = netutil.fetch(url, timeout=15, headers={"User-Agent": "v2rayN/6.45"})
    text = data.decode(cs, "replace").strip()
    if "://" not in text.split("\n", 1)[0]:
        try:
            text = _b64(text)
        except Exception:
            pass
    servers = []
    for line in text.replace("\r", "").split("\n"):
        s = parse_link(line)
        if s:
            servers.append(s)
    return servers


# ====================== управление ядром ======================
def find_core():
    cands = [CORE_DIR / EXE]
    base = getattr(sys, "_MEIPASS", None)
    if base:
        cands.append(Path(base) / "core" / EXE)
    cands.append(Path(sys.argv[0]).resolve().parent / "core" / EXE)
    cands.append(Path(__file__).resolve().parent / "core" / EXE)
    for c in cands:
        if c.is_file():
            if os.name != "nt" and not os.access(c, os.X_OK):
                try:
                    os.chmod(c, 0o755)
                except OSError:
                    pass
            return str(c)
    return shutil.which("sing-box")


class VpnManager:
    def __init__(self):
        CORE_DIR.mkdir(parents=True, exist_ok=True)
        self.core = find_core()
        self.port = None
        self.proc = None
        self.active = False
        self.current = None
        self.settings = self._load()
        atexit.register(self.shutdown)

    # --- настройки (ссылка подписки хранится только локально) ---
    def _load(self):
        try:
            data = json.loads(SETTINGS_FILE.read_text("utf-8"))
        except Exception:
            data = {}
        return {**DEFAULTS, **data}

    def save(self):
        SETTINGS_FILE.write_text(json.dumps(self.settings, ensure_ascii=False, indent=1), "utf-8")
        try:
            os.chmod(SETTINGS_FILE, 0o600)
        except OSError:
            pass

    # --- процесс ядра ---
    def _config(self, outbound):
        direct = {"type": "direct", "tag": "direct"}
        return {"log": {"level": "warn"},
                "inbounds": [{"type": "mixed", "tag": "in", "listen": "127.0.0.1", "listen_port": self.port}],
                "outbounds": [outbound, direct] if outbound else [direct],
                "route": {"final": "proxy" if outbound else "direct"}}

    def _stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def _wait_port(self):
        for _ in range(50):
            if self.proc and self.proc.poll() is not None:
                return False
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                return True
            except OSError:
                time.sleep(0.1)
        return False

    def _start(self, outbound):
        self._stop()
        cfg = CORE_DIR / "config.json"
        cfg.write_text(json.dumps(self._config(outbound)), "utf-8")
        log = open(CORE_DIR / "core.log", "wb")
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        self.proc = subprocess.Popen([self.core, "run", "-c", str(cfg)], stdout=log, stderr=log,
                                     stdin=subprocess.DEVNULL, creationflags=flags, cwd=str(CORE_DIR))
        return self._wait_port()

    def prepare(self):
        """Запуск ядра в режиме direct. Вернёт порт или None (ядра нет / не стартовало)."""
        if not self.core:
            return None
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        if self._start(None):
            netutil.set_proxy(f"http://127.0.0.1:{self.port}")
            return self.port
        self.port = None
        return None

    def _probe(self):
        t = time.time()
        try:
            netutil.fetch("https://www.gstatic.com/generate_204", timeout=8)
            return True, f"{int((time.time() - t) * 1000)} мс"
        except Exception as e:  # noqa: BLE001
            return False, f"Сервер не отвечает: {e}"

    def connect(self, index):
        servers = self.settings["servers"]
        if not (0 <= index < len(servers)):
            return False, "Сервер не выбран"
        srv = servers[index]
        if not self._start(srv["outbound"]):
            self._start(None)
            self.active = False
            return False, f"Ядро не запустилось — см. {CORE_DIR / 'core.log'}"
        ok, info = self._probe()
        if not ok:
            self._start(None)
            self.active = False
            return False, info
        self.active, self.current = True, srv["name"]
        self.settings["selected"] = index
        self.save()
        return True, f"Подключено: {srv['name']} ({info})"

    def disconnect(self):
        self._start(None)
        self.active, self.current = False, None
        return True, "VPN выключен — прямое соединение"

    def shutdown(self):
        self._stop()
