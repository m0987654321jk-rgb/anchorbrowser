# ⚓ AnchorBrowser

Лёгкий десктопный браузер на Python (PyQt6 + QtWebEngine) со своей поисковой системой **MySearch**.

## Возможности
- 🔎 **MySearch** — ваша личная база посещённых страниц + Wikipedia, YouTube, GitHub, Stack Overflow, Hacker News, Archive.org, открытый веб. Команды `!yt`, `!w`, `!gh`, `!so`, `!r`.
- ⚓ **Якорь** — сохраняет страницу целиком (стили, картинки, при желании скрипты) и открывает её без интернета.
- 🛡 Блокировщик рекламы и трекеров, сигналы DNT / Sec-GPC.
- 🌙 Тёмный режим для любых сайтов.
- 🔐 Встроенный VPN: вставьте **свою** ссылку подписки (vless / vmess / trojan / ss / hysteria2) — трафик браузера пойдёт через выбранный сервер.
- 📱 Мобильная версия MySearch (PWA): `server.py`.

## Запуск из исходников
```bash
pip install -r requirements.txt
python main.py
```

## VPN
Скачайте ядро [sing-box](https://github.com/SagerNet/sing-box/releases), положите `sing-box.exe` в папку
`%USERPROFILE%\.anchorbrowser\core\` и перезапустите браузер. Дальше: кнопка «VPN» → вставить ссылку подписки.
Ссылка хранится только на вашем компьютере.

## Мобильная версия
```bash
python server.py
```
Для установки на телефон как приложения нужен HTTPS (см. `render.yaml` — деплой на Render в один клик).

## Лицензия
GPL-3.0 (используется PyQt6).
