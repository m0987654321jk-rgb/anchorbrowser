"""anchor.py — «⚓ Якорь»: офлайн-снимок страницы + боковая панель «Архив Якорей»."""
import base64
import html as htmllib
import mimetypes
import re
import urllib.parse
import urllib.request
from datetime import datetime

import netutil

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDockWidget, QHBoxLayout, QLabel,
                             QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                             QTextEdit, QVBoxLayout, QWidget)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AnchorBrowser/1.0"
MAX_RESOURCE = 3_000_000   # байт на один ресурс
MAX_FETCHES = 150          # всего ресурсов на страницу


# ====================== сборка автономного снимка ======================
class _Fetcher:
    def __init__(self):
        self.cache, self.n = {}, 0

    def get(self, url):
        if url in self.cache:
            return self.cache[url]
        res = None
        if self.n < MAX_FETCHES and url.startswith(("http://", "https://")):
            self.n += 1
            try:
                data, ctype, cs = netutil.fetch(url, timeout=8, headers={"Accept-Encoding": "identity"},
                                                max_bytes=MAX_RESOURCE)
                if len(data) <= MAX_RESOURCE:
                    res = (data, ctype, cs)
            except Exception:
                res = None
        self.cache[url] = res
        return res

    def text(self, url):
        r = self.get(url)
        return r[0].decode(r[2], "replace") if r else None

    def data_uri(self, url):
        r = self.get(url)
        if not r:
            return None
        data, ctype, _ = r
        if ctype in ("", "application/octet-stream"):
            ctype = mimetypes.guess_type(url.split("?")[0])[0] or "application/octet-stream"
        return f"data:{ctype};base64,{base64.b64encode(data).decode()}"


_CSS_URL = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.I)
_CSS_IMPORT = re.compile(r"@import\s+(?:url\(\s*)?(['\"])(.+?)\1\s*\)?[^;]*;", re.I)


def _inline_css(css, base, f, depth=0):
    def imp(m):
        u = urllib.parse.urljoin(base, m.group(2))
        sub = f.text(u) if depth < 2 else None
        return _inline_css(sub, u, f, depth + 1) if sub else ""

    def rep(m):
        ref = m.group(2).strip()
        if not ref or ref.startswith(("data:", "#")):
            return m.group(0)
        d = f.data_uri(urllib.parse.urljoin(base, ref))
        return f'url("{d}")' if d else m.group(0)

    css = _CSS_IMPORT.sub(imp, css)
    return _CSS_URL.sub(rep, css)


def build_snapshot(url: str, source: str, keep_scripts: bool, f: _Fetcher) -> str:
    h = source
    unesc = htmllib.unescape

    # 1) <style> блоки
    h = re.sub(r"(<style\b[^>]*>)(.*?)(</style>)",
               lambda m: m.group(1) + _inline_css(m.group(2), url, f) + m.group(3), h, flags=re.S | re.I)

    # 2) внешние таблицы стилей -> <style>
    def link(m):
        tag = m.group(0)
        if not re.search(r"rel=[\"']?[^\"'>]*stylesheet", tag, re.I):
            return tag
        hm = re.search(r"href=([\"'])(.*?)\1", tag, re.I | re.S)
        if not hm:
            return tag
        u = urllib.parse.urljoin(url, unesc(hm.group(2)))
        css = f.text(u)
        if css is None:
            return tag
        return "<style>" + _inline_css(css, u, f).replace("</style", "<\\/style") + "</style>"
    h = re.sub(r"<link\b[^>]*>", link, h, flags=re.I)

    # 3) картинки -> data:
    def img(m):
        ref = unesc(m.group(3))
        if not ref or ref.startswith(("data:", "#")):
            return m.group(0)
        d = f.data_uri(urllib.parse.urljoin(url, ref))
        return f"{m.group(1)}{m.group(2)}{d}{m.group(2)}" if d else m.group(0)
    h = re.sub(r"(<(?:img|source)\b[^>]*?\ssrc=)([\"'])(.*?)\2", img, h, flags=re.I | re.S)
    h = re.sub(r"\ssrcset=([\"']).*?\1", "", h, flags=re.I | re.S)

    # 4) скрипты
    if keep_scripts:
        def scr(m):
            sm = re.search(r"\ssrc=([\"'])(.*?)\1", m.group(1), re.I | re.S)
            if not sm:
                return m.group(0)
            code = f.text(urllib.parse.urljoin(url, unesc(sm.group(2))))
            if code is None:
                return m.group(0)
            attrs = re.sub(r"\s(src|integrity|crossorigin)=([\"']).*?\2", "", m.group(1), flags=re.I | re.S)
            return f"<script{attrs}>" + code.replace("</script", "<\\/script") + "</script>"
        h = re.sub(r"<script\b([^>]*)>\s*</script>", scr, h, flags=re.I | re.S)
    else:
        h = re.sub(r"<script\b.*?</script>", "", h, flags=re.I | re.S)
        h = re.sub(r"\son[a-z]+=([\"']).*?\1", "", h, flags=re.I | re.S)

    # 5) относительные ссылки <a href> -> абсолютные (клик по ним откроет оригинал)
    def ahref(m):
        ref = unesc(m.group(3))
        if not ref or ref.startswith(("#", "javascript:", "mailto:", "data:")):
            return m.group(0)
        new = htmllib.escape(urllib.parse.urljoin(url, ref), quote=True)
        return f"{m.group(1)}{m.group(2)}{new}{m.group(2)}"
    h = re.sub(r"(<a\b[^>]*?\shref=)([\"'])(.*?)\2", ahref, h, flags=re.I | re.S)

    # 6) оформление: doctype, charset, плашка «Якорь»
    if not re.match(r"\s*<!doctype", h, re.I):
        h = "<!DOCTYPE html>\n" + h
    if re.search(r"<head\b[^>]*>", h, re.I):
        h = re.sub(r"<head\b[^>]*>", lambda m: m.group(0) + '<meta charset="utf-8">', h, count=1, flags=re.I)
    ribbon = ('<div style="position:fixed;right:12px;bottom:12px;z-index:2147483647;background:#0d1017;'
              'color:#e7ecf5;font:12px/1 Segoe UI,sans-serif;padding:8px 12px;border-radius:999px;'
              'border:1px solid #4cc9f0;opacity:.85">⚓ Якорь · офлайн-копия от '
              f'{datetime.now():%Y-%m-%d %H:%M}</div>')
    if re.search(r"</body>", h, re.I):
        h = re.sub(r"</body>", lambda m: ribbon + m.group(0), h, count=1, flags=re.I)
    else:
        h += ribbon
    return h


class SnapshotTask(QThread):
    """Скачивает ресурсы страницы и собирает автономный HTML (в фоне, чтобы не вешать UI)."""
    done = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, url, dom_html, keep_scripts, parent=None):
        super().__init__(parent)
        self.url, self.dom_html, self.keep_scripts = url, dom_html, keep_scripts

    def run(self):
        try:
            f = _Fetcher()
            source = self.dom_html
            if self.keep_scripts:  # для игр нужен исходный HTML, а не уже изменённый DOM
                original = f.text(self.url)
                if original:
                    source = original
            self.done.emit(build_snapshot(self.url, source, self.keep_scripts, f))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


# ====================== диалог «Бросить якорь» ======================
class DropAnchorDialog(QDialog):
    def __init__(self, title, url, parent=None):
        super().__init__(parent)
        self.setWindowTitle("⚓ Бросить якорь")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{htmllib.escape(title)}</b><br><span style='color:#8d99ae'>{htmllib.escape(url)}</span>")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.note_edit = QTextEdit()
        self.note_edit.setPlaceholderText("Заметка к якорю (необязательно): зачем сохранили, что важно…")
        self.note_edit.setFixedHeight(90)
        lay.addWidget(self.note_edit)
        self.scripts_cb = QCheckBox("Сохранить скрипты (для веб-игр и интерактивных страниц)")
        lay.addWidget(self.scripts_cb)
        hint = QLabel("Без галочки страница «замораживается» как статичная копия — лучше для статей.")
        hint.setStyleSheet("color:#8d99ae")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("⚓ Бросить")
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def note(self):
        return self.note_edit.toPlainText().strip()

    def keep_scripts(self):
        return self.scripts_cb.isChecked()


# ====================== боковая панель «Архив Якорей» ======================
class AnchorPanel(QDockWidget):
    openRequested = pyqtSignal(int)

    def __init__(self, db, parent=None):
        super().__init__("⚓ Архив Якорей", parent)
        self.db = db
        self.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea | Qt.DockWidgetArea.LeftDockWidgetArea)
        body = QWidget()
        lay = QVBoxLayout(body)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔎 Поиск по сохранённым страницам…")
        self.search.textChanged.connect(self.refresh)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _i: self._open())
        self.list.currentItemChanged.connect(self._show_info)
        lay.addWidget(self.list, 1)
        self.info = QLabel("Выберите якорь, чтобы увидеть заметку.")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info.setMinimumHeight(80)
        self.info.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.info)
        row = QHBoxLayout()
        b_open = QPushButton("📂 Открыть офлайн")
        b_open.clicked.connect(self._open)
        b_del = QPushButton("🗑 Удалить")
        b_del.clicked.connect(self._delete)
        row.addWidget(b_open)
        row.addWidget(b_del)
        lay.addLayout(row)
        self.setWidget(body)
        self.setMinimumWidth(320)
        self.refresh()

    def refresh(self, *_):
        self.list.clear()
        for a in self.db.list_anchors(self.search.text()):
            host = urllib.parse.urlparse(a["url"]).netloc
            item = QListWidgetItem(f"⚓ {a['title']}\n{host} · {a['created_at']}")
            item.setData(Qt.ItemDataRole.UserRole, a["id"])
            item.setData(Qt.ItemDataRole.UserRole + 1, a)
            self.list.addItem(item)
        if self.list.count() == 0:
            self.info.setText("Якорей пока нет. Нажмите «⚓ Бросить якорь» на любой странице.")

    def _current_id(self):
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _show_info(self, item, _prev=None):
        if not item:
            return
        a = item.data(Qt.ItemDataRole.UserRole + 1)
        note = htmllib.escape(a["note"]) or "<i>без заметки</i>"
        self.info.setText(f"<b>Заметка:</b> {note}<br><br><span style='color:#8d99ae'>"
                          f"{htmllib.escape(a['url'])}<br>Размер: {a['size'] // 1024} КБ</span>")

    def _open(self):
        aid = self._current_id()
        if aid is not None:
            self.openRequested.emit(aid)

    def _delete(self):
        aid = self._current_id()
        if aid is None:
            return
        if QMessageBox.question(self, "Удалить якорь", "Удалить этот якорь безвозвратно?") \
                == QMessageBox.StandardButton.Yes:
            self.db.delete_anchor(aid)
            self.info.setText("Якорь удалён.")
            self.refresh()
