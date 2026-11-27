"""main.py — AnchorBrowser: главное окно (PyQt6 + QtWebEngine)."""
import os
import re
import sys

# Флаги Chromium: WebGL/GPU и автозапуск звука/видео в играх (до импорта Qt WebEngine!)
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--ignore-gpu-blocklist --enable-gpu-rasterization --enable-zero-copy "
    "--autoplay-policy=no-user-gesture-required")

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QSize, QStandardPaths, Qt, QTimer, QUrl
from PyQt6.QtGui import QAction, QKeySequence, QShortcut
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (QApplication, QDialog, QLabel, QLineEdit, QMainWindow, QMenu,
                             QMessageBox, QProgressBar, QSizePolicy, QTabWidget, QToolBar, QToolButton,
                             QVBoxLayout, QWidget)

from adblock import AdBlocker
from anchor import AnchorPanel, DropAnchorDialog, SnapshotTask
from database import APP_DIR, Database
from search_engine import HOME_URL, MySearchHandler, register_scheme, resolve_bang, search_url
from vpn_core import VpnManager
from vpn_ui import VpnDialog, Worker

SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
URL_RE = re.compile(r"^(localhost|(\d{1,3}\.){3}\d{1,3}|([\w-]+\.)+[a-zA-Z\u0400-\u04FF]{2,})(:\d+)?([/?#].*)?$")

DARK_JS = """(function(on){var id='__anchor_dark',s=document.getElementById(id);
if(on){if(!s){s=document.createElement('style');s.id=id;
s.textContent='html{filter:invert(1) hue-rotate(180deg)!important;background:#fff}'+
'img,video,canvas,picture,iframe{filter:invert(1) hue-rotate(180deg)!important}';
(document.head||document.documentElement).appendChild(s);}}else if(s){s.remove();}})(__ON__);"""

STYLE = """
QMainWindow,QWidget{background:#0d1017;color:#e7ecf5;font-size:13px}
QToolBar{background:#12161f;border:0;padding:6px;spacing:6px}
QToolBar QToolButton,QToolButton{background:transparent;border:1px solid transparent;border-radius:8px;padding:6px 10px;color:#e7ecf5}
QToolBar QToolButton:hover,QToolButton:hover{background:#1b2230}
QToolBar QToolButton:checked{background:#2a3350;border-color:#4cc9f0}
QLineEdit{background:#151a24;border:1px solid #263047;border-radius:10px;padding:8px 12px;selection-background-color:#4cc9f0;selection-color:#06121a}
QLineEdit:focus{border-color:#4cc9f0}
QTabWidget::pane{border:0}
QTabBar::tab{background:#12161f;color:#8d99ae;padding:8px 14px;border-top-left-radius:10px;border-top-right-radius:10px;margin-right:2px;min-width:90px;max-width:220px}
QTabBar::tab:selected{background:#1b2230;color:#e7ecf5}
QTabBar::tab:hover{background:#171d2a}
QListWidget{background:#12161f;border:1px solid #263047;border-radius:10px;outline:0}
QListWidget::item{padding:8px;border-bottom:1px solid #1b2230}
QListWidget::item:selected{background:#2a3350}
QPushButton{background:#1b2230;border:1px solid #263047;border-radius:8px;padding:8px 12px}
QPushButton:hover{background:#232c40;border-color:#4cc9f0}
QDockWidget{font-weight:600}
QDockWidget::title{background:#12161f;padding:8px}
QTextEdit{background:#151a24;border:1px solid #263047;border-radius:8px}
QMenu{background:#151a24;border:1px solid #263047;padding:6px}
QMenu::item{padding:7px 18px;border-radius:6px}QMenu::item:selected{background:#2a3350}
QStatusBar{background:#12161f;color:#8d99ae}
QDialog{background:#0d1017}
"""

STYLE_EXTRA = """
* {font-family:'Segoe UI','Inter',sans-serif}
QToolBar{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #171d2b,stop:1 #10141d);
 border-bottom:1px solid #202a3f;padding:8px;spacing:8px}
QToolBar QToolButton,QToolButton{border-radius:12px;padding:7px 12px;font-weight:600}
QToolBar QToolButton:hover,QToolButton:hover{background:#222c42;border-color:#33415f}
QLineEdit{border-radius:18px;padding:9px 16px;background:#0f131c;border:1px solid #2a3550;font-size:14px}
QLineEdit:focus{border:1px solid #4cc9f0;background:#121827}
QTabBar::tab{border-top-left-radius:12px;border-top-right-radius:12px;padding:9px 16px;margin:4px 2px 0 2px;
 background:#10141d;color:#8d99ae}
QTabBar::tab:selected{background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #26304a,stop:1 #1b2336);
 color:#ffffff;border-bottom:2px solid #4cc9f0}
QTabBar::tab:hover:!selected{background:#171e2d;color:#c8d2e5}
QProgressBar{background:transparent;border:0;max-height:3px;min-height:3px}
QProgressBar::chunk{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #4cc9f0,stop:1 #7b61ff)}
QToolButton#vpn{border:1px solid #33415f;background:#151b29}
QToolButton#vpn[on="true"]{background:#10301d;color:#43e97b;border:1px solid #43e97b}
QLabel#shield{background:#10301d;color:#43e97b;border:1px solid #1d5a35;border-radius:12px;
 padding:6px 12px;font-weight:700}
QDockWidget::title{background:#10141d;padding:10px;border-bottom:1px solid #202a3f}
QPushButton{border-radius:10px;padding:9px 14px;font-weight:600}
QPushButton:disabled{color:#566079}
QScrollBar:vertical{background:#0d1017;width:10px}QScrollBar::handle:vertical{background:#2a3550;border-radius:5px}
"""


def resolve_input(text: str) -> str:
    """Умно различает URL и поисковый запрос для MySearch."""
    t = text.strip()
    if not t:
        return HOME_URL
    bang = resolve_bang(t)  # !yt кошки, !gh flask …
    if bang:
        return bang
    if SCHEME_RE.match(t) or t.startswith(("about:", "data:")):
        return t
    if " " not in t and URL_RE.match(t):
        local = t.startswith(("localhost", "127.", "192.168.", "10."))
        return ("http://" if local else "https://") + t
    return search_url(t)


class BrowserPage(QWebEnginePage):
    pass


class BrowserView(QWebEngineView):
    def __init__(self, window, profile):
        super().__init__()
        self.win = window
        self.setPage(BrowserPage(profile, self))  # страница — дочерняя view, удаляется вместе с ней

    def createWindow(self, wtype):  # target=_blank, window.open и т.п.
        background = wtype == QWebEnginePage.WebWindowType.WebBrowserBackgroundTab
        return self.win.new_tab(None, background=background)


class MainWindow(QMainWindow):
    def __init__(self, vpn):
        super().__init__()
        self.vpn = vpn
        self.setWindowTitle("AnchorBrowser")
        self.resize(1360, 860)
        self.db = Database()
        self.dark = False
        self.no_index = False
        self._threads = set()
        self.cache_dir = APP_DIR / "anchor_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._setup_profile()
        self._build_ui()
        self.new_tab(QUrl(HOME_URL))
        QTimer.singleShot(800, self._auto_vpn)

    # ---------------- профиль, блокировщик, схема ----------------
    def _setup_profile(self):
        self.profile = QWebEngineProfile("AnchorBrowser", self)
        self.profile.setPersistentStoragePath(str(APP_DIR / "profile"))
        self.profile.setCachePath(str(APP_DIR / "cache"))
        self.adblock = AdBlocker(self)
        self.profile.setUrlRequestInterceptor(self.adblock)
        self.search_handler = MySearchHandler(self.db, self)
        self.profile.installUrlSchemeHandler(b"mysearch", self.search_handler)
        self.profile.downloadRequested.connect(self.on_download)
        A = QWebEngineSettings.WebAttribute
        s = self.profile.settings()
        for attr, val in [(A.WebGLEnabled, True), (A.Accelerated2dCanvasEnabled, True),
                          (A.PlaybackRequiresUserGesture, False), (A.FullScreenSupportEnabled, True),
                          (A.JavascriptCanOpenWindows, True), (A.LocalStorageEnabled, True),
                          (A.ScrollAnimatorEnabled, True), (A.PluginsEnabled, True),
                          (A.JavascriptCanAccessClipboard, True)]:
            s.setAttribute(attr, val)

    # ---------------- интерфейс ----------------
    def _build_ui(self):
        self.setStyleSheet(STYLE + STYLE_EXTRA)
        self.toolbar = QToolBar("Навигация")
        self.toolbar.setMovable(False)
        self.toolbar.setIconSize(QSize(18, 18))
        self.addToolBar(self.toolbar)

        def act(text, tip, slot, checkable=False):
            a = QAction(text, self)
            a.setToolTip(tip)
            a.setCheckable(checkable)
            (a.toggled if checkable else a.triggered).connect(slot)
            self.toolbar.addAction(a)
            return a

        act("◀", "Назад (Alt+←)", lambda _=False: self._nav("back"))
        act("▶", "Вперёд (Alt+→)", lambda _=False: self._nav("forward"))
        act("⟳", "Обновить (F5)", lambda _=False: self._nav("reload"))
        act("🏠", "Домой — MySearch", lambda _=False: self.navigate_to(HOME_URL))

        self.urlbar = QLineEdit()
        self.urlbar.setPlaceholderText("Введите адрес или запрос для MySearch…")
        self.urlbar.setClearButtonEnabled(True)
        self.urlbar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.urlbar.returnPressed.connect(lambda: self.navigate_to(self.urlbar.text()))
        self.toolbar.addWidget(self.urlbar)

        self.dark_act = act("🌙 Тёмный режим", "🌙 Тёмный режим для всех сайтов", self.set_dark, checkable=True)

        self.vpn_btn = QToolButton()
        self.vpn_btn.setObjectName("vpn")
        self.vpn_btn.setToolTip("Встроенный VPN")
        self.vpn_btn.clicked.connect(self.open_vpn)
        self.toolbar.addWidget(self.vpn_btn)
        self.update_vpn_btn()

        self.shield = QLabel("🛡 Заблокировано: 0")
        self.shield.setObjectName("shield")
        self.shield.setToolTip("Рекламные и трекерные запросы, заблокированные за сессию")
        self.toolbar.addWidget(self.shield)
        self.adblock.countChanged.connect(lambda n: self.shield.setText(f"🛡 Заблокировано: {n}"))

        act("⚓ Бросить якорь", "Сохранить страницу для работы без интернета", lambda _=False: self.drop_anchor())
        self.archive_act = act("📚 Архив", "Архив Якорей", lambda _=False: self.toggle_panel())

        priv = QToolButton()
        priv.setText("🔒 Приватность")
        priv.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(priv)
        a1 = menu.addAction("Блокировать рекламу и трекеры")
        a1.setCheckable(True)
        a1.setChecked(True)
        a1.toggled.connect(lambda v: setattr(self.adblock, "enabled", v))
        a2 = menu.addAction("Отправлять сигналы DNT / Sec-GPC")
        a2.setCheckable(True)
        a2.setChecked(True)
        a2.toggled.connect(lambda v: setattr(self.adblock, "send_dnt", v))
        a3 = menu.addAction("Не индексировать и не записывать посещения")
        a3.setCheckable(True)
        a3.toggled.connect(lambda v: setattr(self, "no_index", v))
        menu.addSeparator()
        menu.addAction("Очистить историю и поисковый индекс").triggered.connect(self.clear_history)
        menu.addAction("Очистить cookies и кэш").triggered.connect(self.clear_cookies)
        priv.setMenu(menu)
        self.toolbar.addWidget(priv)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self.on_tab_changed)
        plus = QToolButton()
        plus.setText("＋")
        plus.setToolTip("Новая вкладка (Ctrl+T)")
        plus.clicked.connect(lambda: self.new_tab(QUrl(HOME_URL)))
        self.tabs.setCornerWidget(plus, Qt.Corner.TopRightCorner)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 100)
        central = QWidget()
        box = QVBoxLayout(central)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self.progress)
        box.addWidget(self.tabs, 1)
        self.setCentralWidget(central)

        self.panel = AnchorPanel(self.db, self)
        self.panel.openRequested.connect(self.open_anchor)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.panel)
        self.panel.hide()

        for keys, fn in [("Ctrl+T", lambda: self.new_tab(QUrl(HOME_URL))),
                         ("Ctrl+W", lambda: self.close_tab(self.tabs.currentIndex())),
                         ("Ctrl+L", lambda: (self.urlbar.setFocus(), self.urlbar.selectAll())),
                         ("F5", lambda: self._nav("reload")),
                         ("Alt+Left", lambda: self._nav("back")),
                         ("Alt+Right", lambda: self._nav("forward")),
                         ("Ctrl+D", self.drop_anchor)]:
            QShortcut(QKeySequence(keys), self).activated.connect(fn)

    # ---------------- вкладки ----------------
    def cur(self):
        return self.tabs.currentWidget()

    def new_tab(self, url=None, background=False):
        view = BrowserView(self, self.profile)
        idx = self.tabs.addTab(view, "Новая вкладка")
        if not background:
            self.tabs.setCurrentIndex(idx)
        view.titleChanged.connect(lambda t, v=view: self.on_title(v, t))
        view.urlChanged.connect(lambda u, v=view: self.on_url(v, u))
        view.iconChanged.connect(lambda ic, v=view: self.on_icon(v, ic))
        view.loadFinished.connect(lambda ok, v=view: self.on_load_finished(v, ok))
        view.page().fullScreenRequested.connect(self.on_fullscreen)
        view.loadProgress.connect(lambda p, v=view: self.on_progress(v, p))
        if url is not None:
            view.setUrl(url)
        return view

    def close_tab(self, index):
        if index < 0:
            return
        if self.tabs.count() <= 1:
            self.close()
            return
        view = self.tabs.widget(index)
        self.tabs.removeTab(index)
        view.deleteLater()

    def on_tab_changed(self, _i):
        v = self.cur()
        if v:
            self._sync_urlbar(v.url())
            self.setWindowTitle(f"{v.title() or 'Новая вкладка'} — AnchorBrowser")

    def on_title(self, v, title):
        i = self.tabs.indexOf(v)
        if i >= 0:
            self.tabs.setTabText(i, (title or "Новая вкладка")[:26])
            self.tabs.setTabToolTip(i, title)
        if v is self.cur():
            self.setWindowTitle(f"{title or 'Новая вкладка'} — AnchorBrowser")

    def on_icon(self, v, icon):
        i = self.tabs.indexOf(v)
        if i >= 0:
            self.tabs.setTabIcon(i, icon)

    def on_url(self, v, url):
        if v is self.cur():
            self._sync_urlbar(url)

    def _sync_urlbar(self, url):
        s = url.toString()
        self.urlbar.setText("" if s == HOME_URL else s)

    # ---------------- навигация ----------------
    def _nav(self, name):
        v = self.cur()
        if v:
            getattr(v, name)()

    def navigate_to(self, text):
        target = resolve_input(text)
        v = self.cur() or self.new_tab()
        v.setUrl(QUrl(target))
        v.setFocus()

    def on_fullscreen(self, request):
        request.accept()
        on = request.toggleOn()
        self.toolbar.setVisible(not on)
        self.tabs.tabBar().setVisible(not on)
        self.showFullScreen() if on else self.showNormal()

    def on_download(self, item):
        item.setDownloadDirectory(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation))
        item.accept()
        name = item.downloadFileName()
        self.statusBar().showMessage(f"⬇ Загрузка: {name}", 4000)
        item.isFinishedChanged.connect(lambda: self.statusBar().showMessage(f"✅ Загружено: {name}", 6000))

    # ---------------- загрузка страницы: тёмный режим + индекс ----------------
    def on_load_finished(self, v, ok):
        self.apply_dark(v)
        if ok and not self.no_index:
            url = v.url()
            if url.scheme() in ("http", "https"):
                u, t = url.toString(), v.title()
                v.page().runJavaScript(
                    "(document.body&&document.body.innerText||'').slice(0,30000)",
                    lambda text, u=u, t=t: self._store_page(u, t, text))

    def _store_page(self, url, title, text):
        if self.no_index:
            return
        self.db.add_history(url, title)
        self.db.index_page(url, title, text or "")

    def set_dark(self, on):
        self.dark = bool(on)
        for i in range(self.tabs.count()):
            self.apply_dark(self.tabs.widget(i))

    def apply_dark(self, v):
        if v.url().scheme() == "mysearch":
            return  # наша страница уже тёмная
        v.page().runJavaScript(DARK_JS.replace("__ON__", "true" if self.dark else "false"))

    # ---------------- ⚓ Якорь ----------------
    def toggle_panel(self):
        self.panel.setVisible(not self.panel.isVisible())

    def drop_anchor(self):
        v = self.cur()
        if not v:
            return
        url = v.url()
        if url.scheme() not in ("http", "https"):
            QMessageBox.information(self, "⚓ Якорь", "Якорь можно бросить на обычную веб-страницу (http/https).")
            return
        u, title = url.toString(), v.title() or url.toString()
        dlg = DropAnchorDialog(title, u, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        note, keep = dlg.note(), dlg.keep_scripts()
        self.statusBar().showMessage("⚓ Бросаю якорь: сохраняю страницу и ресурсы…")
        v.page().toHtml(lambda dom: self._start_snapshot(u, title, note, keep, dom))

    def _start_snapshot(self, url, title, note, keep, dom):
        task = SnapshotTask(url, dom, keep, self)
        self._threads.add(task)
        task.done.connect(lambda html: self._anchor_done(url, title, note, html))
        task.failed.connect(lambda err: self.statusBar().showMessage(f"❌ Не удалось бросить якорь: {err}", 8000))
        task.finished.connect(lambda t=task: self._threads.discard(t))
        task.start()

    def _anchor_done(self, url, title, note, html):
        self.db.add_anchor(url, title, html, note)
        self.panel.refresh()
        self.statusBar().showMessage(f"⚓ Якорь брошен: {title} ({len(html) // 1024} КБ) — доступен без интернета", 8000)

    def open_anchor(self, anchor_id):
        row = self.db.get_anchor(anchor_id)
        if not row:
            return
        path = self.cache_dir / f"anchor_{anchor_id}.html"
        path.write_text(row["html"], encoding="utf-8")
        self.new_tab(QUrl.fromLocalFile(str(path)))

    # ---------------- прогресс и VPN ----------------
    def on_progress(self, v, p):
        if v is self.cur():
            self.progress.setValue(p if p < 100 else 0)

    def update_vpn_btn(self):
        on = self.vpn.active
        self.vpn_btn.setText("🔐 VPN: вкл" if on else "🔓 VPN: выкл")
        self.vpn_btn.setProperty("on", on)
        self.vpn_btn.style().unpolish(self.vpn_btn)
        self.vpn_btn.style().polish(self.vpn_btn)

    def open_vpn(self):
        dlg = VpnDialog(self.vpn, lambda u: self.new_tab(QUrl(u)), self)
        dlg.stateChanged.connect(self.update_vpn_btn)
        dlg.exec()
        self.update_vpn_btn()

    def _auto_vpn(self):
        s = self.vpn.settings
        servers = s.get("servers") or []
        if self.vpn.port and s.get("autoconnect") and servers:
            idx = min(int(s.get("selected", 0)), len(servers) - 1)
            self._vpn_worker = Worker(lambda: self.vpn.connect(idx), self)
            self._vpn_worker.result.connect(lambda ok, msg: (
                self.update_vpn_btn(), self.statusBar().showMessage(("🔐 " if ok else "⚠ ") + msg, 7000)))
            self._vpn_worker.start()

    # ---------------- приватность ----------------
    def clear_history(self):
        if QMessageBox.question(self, "Очистка", "Удалить историю и поисковый индекс? Якоря сохранятся.") \
                == QMessageBox.StandardButton.Yes:
            self.db.clear_history_and_index()
            self.statusBar().showMessage("История и индекс очищены", 5000)

    def clear_cookies(self):
        self.profile.cookieStore().deleteAllCookies()
        self.profile.clearHttpCache()
        self.statusBar().showMessage("Cookies и кэш очищены", 5000)

    def closeEvent(self, event):
        # Сначала удаляем вкладки (и их страницы), потом профиль — иначе Qt ругается при выходе
        for i in range(self.tabs.count() - 1, -1, -1):
            v = self.tabs.widget(i)
            self.tabs.removeTab(i)
            sip.delete(v)
        super().closeEvent(event)


def main():
    register_scheme()  # строго до создания QApplication
    vpn = VpnManager()
    port = vpn.prepare()  # запускает sing-box (режим direct), если ядро лежит в папке core/
    if port:  # весь трафик Chromium идёт через локальный порт ядра -> VPN включается без перезапуска
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
            os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "") + f" --proxy-server=socks5://127.0.0.1:{port}")
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName("AnchorBrowser")
    win = MainWindow(vpn)
    win.show()
    code = app.exec()
    vpn.shutdown()
    sys.exit(code)


if __name__ == "__main__":
    main()
