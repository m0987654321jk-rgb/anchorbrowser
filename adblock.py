"""adblock.py — блокировщик рекламы и трекеров на QWebEngineUrlRequestInterceptor."""
import re
import threading

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWebEngineCore import QWebEngineUrlRequestInfo, QWebEngineUrlRequestInterceptor

BLOCKED_DOMAINS = set("""
doubleclick.net googlesyndication.com googleadservices.com google-analytics.com googletagmanager.com
googletagservices.com adservice.google.com pagead2.googlesyndication.com 2mdn.net moatads.com
adnxs.com adsrvr.org advertising.com taboola.com outbrain.com criteo.com criteo.net rubiconproject.com
pubmatic.com openx.net casalemedia.com scorecardresearch.com quantserve.com hotjar.com mixpanel.com
segment.io amplitude.com connect.facebook.net pixel.facebook.com adform.net smartadserver.com
amazon-adsystem.com yieldmo.com teads.tv mgid.com marketgid.com revcontent.com zedo.com adcolony.com
applovin.com unityads.unity3d.com ads.yahoo.com analytics.yahoo.com bat.bing.com clarity.ms
mc.yandex.ru an.yandex.ru yandexadexchange.net adfox.ru relap.io counter.yadro.ru top-fwz1.mail.ru
tns-counter.ru adriver.ru begun.ru rtbhouse.com bidswitch.net sharethrough.com indexww.com lijit.com
33across.com contextweb.com serving-sys.com flashtalking.com bluekai.com demdex.net krxd.net
everesttech.net adsymptotic.com ml314.com agkn.com rlcdn.com tapad.com crwdcntrl.net exelator.com
mathtag.com turn.com yieldlab.net nr-data.net fullstory.com mouseflow.com crazyegg.com luckyorange.com
popads.net popcash.net propellerads.com exoclick.com juicyads.com trafficjunky.com adsterra.com
hilltopads.net clickadu.com onclickads.net adskeeper.com mgid.com ad.gt adsafeprotected.com
imasdk.googleapis.com
""".split())

PATH_PATTERN = re.compile(
    r"(/pagead/|/adserver/|/adframe|/ad[-_]?banner|/banners?/ad|/advert(s|isement)s?/|"
    r"/tracking/pixel|/fbevents\.js|/gtag/js|/ads\.js|/adsbygoogle\.js|[/_-]doubleclick[/_.-])",
    re.IGNORECASE,
)


def is_blocked(host: str, path: str = "") -> bool:
    parts = host.lower().split(".")
    for i in range(len(parts) - 1):
        if ".".join(parts[i:]) in BLOCKED_DOMAINS:
            return True
    return bool(PATH_PATTERN.search(path))


class AdBlocker(QWebEngineUrlRequestInterceptor):
    """Блокирует рекламу/трекеры; шлёт DNT и Sec-GPC. Работает в IO-потоке Chromium."""
    countChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.enabled = True
        self.send_dnt = True
        self.count = 0
        self._lock = threading.Lock()

    def interceptRequest(self, info):
        url = info.requestUrl()
        if url.scheme() not in ("http", "https", "ws", "wss"):
            return
        if self.send_dnt:
            info.setHttpHeader(b"DNT", b"1")
            info.setHttpHeader(b"Sec-GPC", b"1")
        if not self.enabled:
            return
        # Саму открываемую страницу никогда не блокируем — только подресурсы
        if info.resourceType() == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeMainFrame:
            return
        if is_blocked(url.host(), url.path()):
            info.block(True)
            with self._lock:
                self.count += 1
                n = self.count
            self.countChanged.emit(n)
