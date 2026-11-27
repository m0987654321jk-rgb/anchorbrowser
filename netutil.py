"""netutil.py — общий HTTP-клиент. Если запущен VPN-прокси, все запросы идут через него."""
import gzip
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36 AnchorBrowser/1.0")
_PROXY = {"url": None}


def set_proxy(url):
    """url вида http://127.0.0.1:PORT или None."""
    _PROXY["url"] = url


def _opener():
    if _PROXY["url"]:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": _PROXY["url"], "https": _PROXY["url"]}))
    return urllib.request.build_opener()


def fetch(url, timeout=8, headers=None, max_bytes=None):
    """Возвращает (bytes, content_type, charset)."""
    h = {"User-Agent": UA, "Accept-Encoding": "gzip", "Accept-Language": "ru,en;q=0.8"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with _opener().open(req, timeout=timeout) as r:
        data = r.read(max_bytes + 1) if max_bytes else r.read()
        if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
            data = gzip.decompress(data)
        return data, r.headers.get_content_type(), r.headers.get_content_charset() or "utf-8"


def get_text(url, timeout=8, headers=None):
    data, _, cs = fetch(url, timeout, headers)
    return data.decode(cs, "replace")
