"""vpn_ui.py — окно «🔐 Встроенный VPN»."""
from PyQt6.QtCore import Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                             QPushButton, QVBoxLayout)

from vpn_core import CORE_DIR, fetch_subscription


class Worker(QThread):
    """Выполняет fn() -> (ok, message) в фоне, чтобы окно не зависало."""
    result = pyqtSignal(bool, str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            ok, msg = self.fn()
        except Exception as e:  # noqa: BLE001
            ok, msg = False, str(e)
        self.result.emit(ok, msg)


class VpnDialog(QDialog):
    stateChanged = pyqtSignal()

    def __init__(self, vpn, open_url, parent=None):
        super().__init__(parent)
        self.vpn, self.open_url = vpn, open_url
        self._worker, self._busy = None, False
        self.setWindowTitle("🔐 Встроенный VPN")
        self.setMinimumWidth(540)
        lay = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setStyleSheet("font-size:18px;font-weight:700;padding:4px 0")
        lay.addWidget(self.status)

        if not vpn.port:  # ядро не найдено или не запустилось
            if vpn.core:
                text = f"Ядро sing-box найдено, но не запустилось.\nПодробности: {CORE_DIR / 'core.log'}"
            else:
                text = ("Для VPN нужно ядро sing-box (бесплатное, открытое):\n"
                        "1) Скачайте архив для вашей системы: github.com/SagerNet/sing-box/releases\n"
                        "2) Достаньте из него файл sing-box (на Windows — sing-box.exe)\n"
                        f"3) Положите его в папку:\n{CORE_DIR}\n"
                        "4) Перезапустите браузер.")
            info = QLabel(text)
            info.setWordWrap(True)
            info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lay.addWidget(info)
            b = QPushButton("📂 Открыть папку ядра")
            b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(CORE_DIR))))
            lay.addWidget(b)
            self._refresh_status()
            return

        lay.addWidget(QLabel("Ссылка подписки (хранится только на этом компьютере):"))
        row = QHBoxLayout()
        self.sub = QLineEdit(vpn.settings.get("sub_url", ""))
        self.sub.setEchoMode(QLineEdit.EchoMode.Password)
        self.sub.setPlaceholderText("https://…")
        self.show_cb = QCheckBox("Показать")
        self.show_cb.toggled.connect(lambda v: self.sub.setEchoMode(
            QLineEdit.EchoMode.Normal if v else QLineEdit.EchoMode.Password))
        row.addWidget(self.sub, 1)
        row.addWidget(self.show_cb)
        lay.addLayout(row)
        self.btn_load = QPushButton("⬇ Загрузить серверы из подписки")
        self.btn_load.clicked.connect(self._load)
        lay.addWidget(self.btn_load)

        self.list = QListWidget()
        self.list.setMinimumHeight(160)
        lay.addWidget(self.list)
        self._fill_list()

        row2 = QHBoxLayout()
        self.btn_conn = QPushButton("🔐 Подключить")
        self.btn_disc = QPushButton("🔓 Отключить")
        self.btn_ip = QPushButton("🌍 Проверить IP")
        self.btn_conn.clicked.connect(self._connect)
        self.btn_disc.clicked.connect(self._disconnect)
        self.btn_ip.clicked.connect(self._check_ip)
        for b in (self.btn_conn, self.btn_disc, self.btn_ip):
            row2.addWidget(b)
        lay.addLayout(row2)
        self.auto_cb = QCheckBox("Подключаться автоматически при запуске браузера")
        self.auto_cb.setChecked(bool(vpn.settings.get("autoconnect")))
        self.auto_cb.toggled.connect(self._set_auto)
        lay.addWidget(self.auto_cb)
        self.msg = QLabel()
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        note = QLabel("Защищается трафик этого браузера (страницы, видео, загрузки, поиск MySearch).")
        note.setStyleSheet("color:#8d99ae")
        note.setWordWrap(True)
        lay.addWidget(note)
        self._buttons = [self.btn_load, self.btn_conn, self.btn_disc, self.btn_ip]
        self._refresh_status()

    # ---------- вспомогательное ----------
    def _fill_list(self):
        self.list.clear()
        for s in self.vpn.settings["servers"]:
            self.list.addItem(f"{s['name']}   ·   {s['outbound']['type']}")
        if self.list.count():
            self.list.setCurrentRow(min(self.vpn.settings.get("selected", 0), self.list.count() - 1))

    def _refresh_status(self):
        if self.vpn.active:
            self.status.setText(f"🟢 Подключено · {self.vpn.current}")
            self.status.setStyleSheet("font-size:18px;font-weight:700;color:#43e97b")
        else:
            self.status.setText("⚪ VPN выключен")
            self.status.setStyleSheet("font-size:18px;font-weight:700;color:#8d99ae")

    def _run(self, fn, done=None):
        self._busy = True
        for b in self._buttons:
            b.setEnabled(False)
        self.msg.setText("⏳ Подождите…")
        self._worker = Worker(fn, self)

        def fin(ok, msg):
            self._busy = False
            for b in self._buttons:
                b.setEnabled(True)
            self.msg.setText(("✅ " if ok else "⚠ ") + msg)
            if done:
                done(ok)
            self._refresh_status()
            self.stateChanged.emit()

        self._worker.result.connect(fin)
        self._worker.start()

    def reject(self):  # нельзя закрыть окно, пока идёт операция
        if not self._busy:
            super().reject()

    # ---------- действия ----------
    def _load(self):
        url = self.sub.text().strip()
        if not url.startswith("http"):
            self.msg.setText("⚠ Вставьте ссылку подписки (https://…)")
            return

        def job():
            servers = fetch_subscription(url)
            if not servers:
                return False, ("В подписке нет поддерживаемых серверов "
                               "(vless / vmess / trojan / ss / hysteria2; транспорт xhttp не поддерживается).")
            self.vpn.settings.update(sub_url=url, servers=servers, selected=0)
            self.vpn.save()
            return True, f"Загружено серверов: {len(servers)}"

        self._run(job, lambda ok: self._fill_list())

    def _connect(self):
        idx = self.list.currentRow()
        if idx < 0:
            self.msg.setText("⚠ Сначала загрузите серверы и выберите один из списка")
            return
        self._run(lambda: self.vpn.connect(idx))

    def _disconnect(self):
        self._run(self.vpn.disconnect)

    def _check_ip(self):
        self.open_url("https://ipinfo.io/json")
        self.accept()

    def _set_auto(self, v):
        self.vpn.settings["autoconnect"] = bool(v)
        self.vpn.save()
