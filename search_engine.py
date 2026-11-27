"""search_engine.py — схема mysearch:// для QtWebEngine (логика поиска — в mysearch_core.py)."""
import html
import json
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, QUrl, QUrlQuery, pyqtSignal
from PyQt6.QtWebEngineCore import QWebEngineUrlScheme, QWebEngineUrlSchemeHandler

from mysearch_core import SCHEME_MODE, build_results_page, render_home, resolve_bang  # noqa: F401

SCHEME = b"mysearch"
HOME_URL = "mysearch://home"


def register_scheme():
    """Вызывать ДО создания QApplication."""
    scheme = QWebEngineUrlScheme(SCHEME)
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme
                    | QWebEngineUrlScheme.Flag.LocalAccessAllowed
                    | QWebEngineUrlScheme.Flag.CorsEnabled)
    QWebEngineUrlScheme.registerScheme(scheme)


def search_url(query: str) -> str:
    return "mysearch://search?q=" + urllib.parse.quote(query)


class MySearchHandler(QWebEngineUrlSchemeHandler):
    """Отдаёт mysearch://home и mysearch://search?q=… ; сеть — в фоновых потоках."""
    _ready = pyqtSignal(object, bytes)

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self.pool = ThreadPoolExecutor(max_workers=3)
        self._ready.connect(self._reply)

    def requestStarted(self, job):
        url = job.requestUrl()
        if url.host() == "search":
            q = QUrlQuery(url).queryItemValue("q", QUrl.ComponentFormattingOption.FullyDecoded)
            self.pool.submit(self._search_worker, job, q.strip())
        else:
            self._ready.emit(job, render_home(self.db, SCHEME_MODE))

    def _search_worker(self, job, q):
        try:
            target = resolve_bang(q)
            if target:
                data = ("<script>location.replace(%s)</script>" % json.dumps(target)).encode("utf-8")
            else:
                data = build_results_page(q, self.db, SCHEME_MODE)
        except Exception as e:  # noqa: BLE001
            data = ("<body style='background:#0d1017;color:#e7ecf5;font-family:sans-serif;padding:30px'>"
                    f"<h3>Ошибка поиска</h3><pre>{html.escape(str(e))}</pre>").encode("utf-8")
        self._ready.emit(job, data)

    def _reply(self, job, data: bytes):
        try:
            buf = QBuffer(job)
            buf.setData(QByteArray(data))
            buf.open(QIODevice.OpenModeFlag.ReadOnly)
            job.reply(b"text/html", buf)
        except RuntimeError:
            pass  # запрос отменён (вкладку закрыли)
