"""mysearch_core.py — ядро MySearch без Qt: источники, шаблоны, bang-команды.
Используется и в браузере (search_engine.py), и в мобильной веб-версии (server.py)."""
import html
import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import netutil

PWA_HEAD = ('<link rel="manifest" href="/manifest.json"><meta name="theme-color" content="#0d1017">'
            '<link rel="apple-touch-icon" href="/icon-192.png">'
            '<script>if("serviceWorker"in navigator)navigator.serviceWorker.register("/sw.js")</script>')
SCHEME_MODE = {"search": "mysearch://search?q=", "home": "mysearch://home", "head": ""}
WEB_MODE = {"search": "/search?q=", "home": "/", "head": PWA_HEAD}

BANGS = {
    "yt": "https://www.youtube.com/results?search_query=%s",
    "w": "https://ru.wikipedia.org/w/index.php?search=%s",
    "gh": "https://github.com/search?q=%s",
    "so": "https://stackoverflow.com/search?q=%s",
    "r": "https://www.reddit.com/search/?q=%s",
    "maps": "https://www.openstreetmap.org/search?query=%s",
    "ia": "https://archive.org/search?query=%s",
    "tw": "https://www.twitch.tv/search?term=%s",
    "ddg": "https://duckduckgo.com/?q=%s",
}


def resolve_bang(text):
    """'!yt кошки' -> прямая ссылка на поиск внутри сайта."""
    t = text.strip()
    if not t.startswith("!"):
        return None
    head, _, rest = t[1:].partition(" ")
    tpl = BANGS.get(head.lower())
    if tpl and rest.strip():
        return tpl.replace("%s", urllib.parse.quote(rest.strip()))
    return None


# ====================== источники ======================
def _json(url, headers=None):
    return json.loads(netutil.get_text(url, headers=headers))


def _clean(s):
    return html.unescape(re.sub(r"<.*?>", "", s or "")).strip()


def wiki_search(q, limit=6):
    langs = ["ru", "en"] if re.search(r"[а-яё]", q, re.I) else ["en", "ru"]
    out = []
    for i, lang in enumerate(langs):
        if i == 1 and len(out) >= 3:
            break
        params = {"action": "query", "generator": "search", "gsrsearch": q, "gsrlimit": limit if i == 0 else 3,
                  "prop": "extracts|pageimages|info", "exintro": 1, "explaintext": 1, "exsentences": 2,
                  "exlimit": "max", "piprop": "thumbnail", "pithumbsize": 240, "inprop": "url",
                  "format": "json", "utf8": 1}
        try:
            data = _json(f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params))
        except Exception:
            continue
        pages = (data.get("query") or {}).get("pages") or {}
        for p in sorted(pages.values(), key=lambda x: x.get("index", 99)):
            out.append({"title": p.get("title", ""), "url": p.get("fullurl", ""),
                        "snippet": (p.get("extract") or "").strip(),
                        "thumb": (p.get("thumbnail") or {}).get("source")})
    return out


def youtube_search(q, limit=8):
    """Видео YouTube без API-ключа (разбор страницы выдачи). Может сломаться при смене вёрстки."""
    page = netutil.get_text("https://www.youtube.com/results?" + urllib.parse.urlencode(
        {"search_query": q, "hl": "ru"}), timeout=10, headers={"Cookie": "SOCS=CAI; CONSENT=YES+1"})
    m = re.search(r"var ytInitialData\s*=\s*(\{.*?\});\s*</script>", page, re.S)
    if not m:
        return []
    found = []

    def walk(o):
        if len(found) >= limit:
            return
        if isinstance(o, dict):
            vr = o.get("videoRenderer")
            if isinstance(vr, dict) and vr.get("videoId"):
                found.append(vr)
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(json.loads(m.group(1)))
    out = []
    for vr in found:
        vid = vr["videoId"]
        title = ((vr.get("title") or {}).get("runs") or [{}])[0].get("text", "")
        chan = ((vr.get("ownerText") or {}).get("runs") or [{}])[0].get("text", "")
        views = (vr.get("viewCountText") or {}).get("simpleText", "")
        length = (vr.get("lengthText") or {}).get("simpleText", "")
        out.append({"title": title, "url": f"https://www.youtube.com/watch?v={vid}",
                    "snippet": " · ".join(x for x in (chan, views, length) if x),
                    "thumb": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"})
    return out


def web_search(q, limit=8):
    """Открытый веб-индекс (HTML-версия DuckDuckGo)."""
    page = netutil.get_text("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": q}), timeout=10)
    anchors = list(re.finditer(r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S))
    out = []
    for i, m in enumerate(anchors):
        href = html.unescape(m.group(1))
        if href.startswith("//"):
            href = "https:" + href
        real = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg", [None])[0]
        if not real or not real.startswith("http"):
            continue
        end = anchors[i + 1].start() if i + 1 < len(anchors) else len(page)
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', page[m.end():end], re.S)
        out.append({"title": _clean(m.group(2)), "url": real, "snippet": _clean(sn.group(1) if sn else "")})
        if len(out) >= limit:
            break
    return out


def hn_search(q):
    d = _json("https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
        {"query": q, "tags": "story", "hitsPerPage": 5}))
    return [{"title": h["title"], "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
             "snippet": f"▲ {h.get('points', 0)} · 💬 {h.get('num_comments', 0)} · Hacker News"}
            for h in d.get("hits", []) if h.get("title")]


def github_search(q):
    d = _json("https://api.github.com/search/repositories?" + urllib.parse.urlencode({"q": q, "per_page": 5}),
              headers={"Accept": "application/vnd.github+json"})
    return [{"title": r["full_name"], "url": r["html_url"],
             "snippet": f"★ {r.get('stargazers_count', 0)} · {r.get('language') or '—'} · {r.get('description') or ''}"}
            for r in d.get("items", [])]


def so_search(q):
    d = _json("https://api.stackexchange.com/2.3/search/advanced?" + urllib.parse.urlencode(
        {"order": "desc", "sort": "relevance", "q": q, "site": "stackoverflow", "pagesize": 5}))
    return [{"title": html.unescape(i["title"]), "url": i["link"],
             "snippet": f"Stack Overflow · ▲ {i.get('score', 0)} · ответов: {i.get('answer_count', 0)}"
                        + (" · ✔ решён" if i.get("is_answered") else "")}
            for i in d.get("items", [])]


def archive_search(q):
    d = _json("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(
        [("q", q), ("fl[]", "identifier"), ("fl[]", "title"), ("fl[]", "description"),
         ("rows", 5), ("output", "json")]))
    out = []
    for x in (d.get("response") or {}).get("docs", []):
        desc = x.get("description") or ""
        if isinstance(desc, list):
            desc = " ".join(desc)
        out.append({"title": x.get("title") or x["identifier"],
                    "url": f"https://archive.org/details/{x['identifier']}",
                    "snippet": _clean(str(desc))[:220],
                    "thumb": f"https://archive.org/services/img/{x['identifier']}"})
    return out


SOURCES = [("wiki", wiki_search), ("video", youtube_search), ("web", web_search), ("hn", hn_search),
           ("gh", github_search), ("so", so_search), ("archive", archive_search)]


def run_sources(q):
    results, errors = {}, 0
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as ex:
        futs = {name: ex.submit(fn, q) for name, fn in SOURCES}
        for name, fut in futs.items():
            try:
                results[name] = fut.result(timeout=14)
            except Exception:
                results[name] = []
                errors += 1
    return results, errors


# ====================== шаблоны ======================
BASE_CSS = """
:root{--bg:#0d1017;--panel:#151a24;--panel2:#1b2230;--line:#263047;--text:#e7ecf5;--muted:#8d99ae;
--accent:#4cc9f0;--accent2:#7b61ff;--ok:#43e97b}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;min-height:100vh;color:var(--text);font-family:'Segoe UI',system-ui,-apple-system,Roboto,sans-serif;
background:radial-gradient(1100px 560px at 15% -10%,#1b2650 0%,transparent 60%),
radial-gradient(900px 500px at 100% 0%,#2a1b50 0%,transparent 55%),var(--bg);background-attachment:fixed}
a{color:inherit;text-decoration:none}
.logo{font-weight:800;letter-spacing:-1px;background:linear-gradient(90deg,var(--accent),var(--accent2));
-webkit-background-clip:text;background-clip:text;color:transparent}
.sbox{display:flex;gap:8px;background:var(--panel);border:1px solid var(--line);border-radius:18px;
padding:6px 6px 6px 18px;transition:.2s}
.sbox:focus-within{border-color:var(--accent);box-shadow:0 0 0 4px rgba(76,201,240,.12)}
.sbox input{flex:1;background:none;border:0;outline:0;color:var(--text);font-size:18px;min-width:0}
.sbox button{border:0;border-radius:13px;padding:12px 22px;font-weight:700;color:#06121a;cursor:pointer;
background:linear-gradient(90deg,var(--accent),#7ee8fa)}
@media (max-width:640px){
 .wrap{padding:6vh 14px 30px!important}h1.logo{font-size:48px!important}
 .top{flex-wrap:wrap;padding:12px 14px!important;gap:10px!important}.top .sbox{flex:1 1 100%!important;max-width:none!important;order:3}
 .card{padding:12px!important;gap:12px!important}.thumb{flex:0 0 64px!important;height:64px!important;font-size:22px!important}
 .video .thumb{flex:0 0 112px!important}.title{font-size:16px!important}.sbox input{font-size:16px}
 .main{padding:12px 14px 50px!important}.chips{flex-wrap:nowrap!important;overflow-x:auto;padding-bottom:6px}
 #clock{font-size:34px!important}
}
"""

SEARCH_JS = """
function go(e){e.preventDefault();var q=document.getElementById('q').value.trim();
if(q){location.href='%%BASE%%'+encodeURIComponent(q);}return false;}
function filt(c){document.querySelectorAll('[data-cat]').forEach(function(e){
e.style.display=(c=='all'||e.dataset.cat==c)?'':'none';});
document.querySelectorAll('.chip').forEach(function(b){b.classList.toggle('on',b.dataset.c==c);});}
"""

HOME_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>MySearch</title>%%HEAD%%
<style>%%CSS%%
.wrap{max-width:900px;margin:0 auto;padding:9vh 22px 40px}
h1.logo{font-size:72px;margin:0 0 6px;text-align:center}
.tag{text-align:center;color:var(--muted);margin-bottom:28px}
.hint{text-align:center;color:var(--muted);font-size:13px;margin-top:12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px;margin-top:30px}
.w{background:rgba(21,26,36,.85);border:1px solid var(--line);border-radius:20px;padding:18px}
.w h3{margin:0 0 10px;font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
#clock{font-size:42px;font-weight:700}#date{color:var(--muted);margin-top:2px}
.calc input{width:100%;background:var(--panel2);border:1px solid var(--line);border-radius:12px;color:var(--text);
padding:11px 12px;font-size:16px;outline:0}
#calcres{margin-top:10px;font-size:26px;font-weight:700;color:var(--ok);min-height:32px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.tile{background:var(--panel2);border-radius:14px;padding:12px 6px;text-align:center;font-size:12px;transition:.15s}
.tile:hover{transform:translateY(-2px);background:#232c40}.tile b{display:block;font-size:22px;margin-bottom:4px}
.row{display:block;padding:7px 0;border-bottom:1px solid var(--line);font-size:14px;overflow:hidden;
text-overflow:ellipsis;white-space:nowrap}.row:last-child{border:0}
.stat{display:flex;justify-content:space-between;padding:5px 0;font-size:14px}.stat b{color:var(--accent)}
.muted{color:var(--muted);font-size:14px}
</style></head><body><div class="wrap">
<h1 class="logo">MySearch</h1><div class="tag">Личный поиск · ваша база + открытый веб · ⚓ якоря для офлайна</div>
<form class="sbox" onsubmit="return go(event)"><input id="q" autofocus autocomplete="off" enterkeyhint="search"
placeholder="Что найти? Видео, статьи, код…"><button>Найти</button></form>
<div class="hint">Быстрые команды: <b>!yt</b> кошки · <b>!w</b> Python · <b>!gh</b> flask · <b>!so</b> ошибка · <b>!r</b> тема</div>
<div class="grid">
<div class="w"><h3>Время</h3><div id="clock">--:--</div><div id="date"></div></div>
<div class="w calc"><h3>Калькулятор</h3><input id="calc" inputmode="decimal" placeholder="например: (12+8)*3.5" oninput="doCalc()">
<div id="calcres"></div></div>
<div class="w"><h3>Быстрые ссылки</h3><div class="tiles">
<a class="tile" href="https://www.youtube.com"><b>▶️</b>YouTube</a>
<a class="tile" href="https://ru.wikipedia.org"><b>📖</b>Wikipedia</a>
<a class="tile" href="https://github.com"><b>💻</b>GitHub</a>
<a class="tile" href="https://www.reddit.com"><b>👽</b>Reddit</a>
<a class="tile" href="https://web.telegram.org"><b>✈️</b>Telegram</a>
<a class="tile" href="https://www.openstreetmap.org"><b>🗺️</b>Карты</a>
<a class="tile" href="https://archive.org"><b>🏛️</b>Archive</a>
<a class="tile" href="https://itch.io/games/html5"><b>🎮</b>Игры</a>
<a class="tile" href="https://www.twitch.tv"><b>🎥</b>Twitch</a></div></div>
<div class="w"><h3>Часто посещаемые</h3>%%TOP%%</div>
<div class="w"><h3>Ваша база</h3>%%STATS%%</div>
</div></div>
<script>%%JS%%
function tick(){var d=new Date();document.getElementById('clock').textContent=d.toLocaleTimeString('ru-RU',
{hour:'2-digit',minute:'2-digit'});document.getElementById('date').textContent=d.toLocaleDateString('ru-RU',
{weekday:'long',day:'numeric',month:'long'});}tick();setInterval(tick,10000);
function doCalc(){var v=document.getElementById('calc').value,o=document.getElementById('calcres');
if(!/^[0-9+\\-*\\/().,%\\s^]+$/.test(v)){o.textContent='';return;}
try{var r=Function('"use strict";return ('+v.replace(/,/g,'.').replace(/\\^/g,'**')+')')();
o.textContent=isFinite(r)?'= '+r:'';}catch(e){o.textContent='';}}
</script></body></html>"""

RESULTS_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><title>%%TITLE%% — MySearch</title>%%HEAD%%
<style>%%CSS%%
.top{display:flex;align-items:center;gap:22px;padding:16px 28px;border-bottom:1px solid var(--line);
background:rgba(13,16,23,.85);position:sticky;top:0;backdrop-filter:blur(10px);z-index:5}
.top .logo{font-size:28px}.top .sbox{flex:1;max-width:720px}
.main{max-width:860px;margin:0 auto;padding:18px 22px 60px}
.meta{color:var(--muted);font-size:13px}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 4px}
.chip{background:var(--panel);border:1px solid var(--line);color:var(--text);padding:8px 14px;border-radius:999px;
cursor:pointer;font-size:13px;white-space:nowrap}
.chip.on{background:linear-gradient(90deg,var(--accent),var(--accent2));color:#06121a;border-color:transparent;font-weight:700}
h2{font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);margin:26px 0 12px}
.card{display:flex;gap:16px;background:rgba(21,26,36,.9);border:1px solid var(--line);border-left:4px solid var(--c);
border-radius:18px;padding:16px;margin-bottom:12px;transition:.15s}
.card:hover{transform:translateX(3px);background:#192031}
.thumb{flex:0 0 84px;height:84px;border-radius:12px;background:var(--panel2);overflow:hidden;display:flex;
align-items:center;justify-content:center;font-size:30px;font-weight:800;color:var(--c)}
.video .thumb{flex:0 0 150px}.thumb img{width:100%;height:100%;object-fit:cover}
.body{min-width:0;flex:1}
.badge{display:inline-block;font-size:11px;font-weight:700;padding:2px 9px;border-radius:999px;margin-bottom:6px;
background:color-mix(in srgb,var(--c) 18%,transparent);color:var(--c)}
.title{display:block;font-size:18px;font-weight:600;margin-bottom:2px}
.url{font-size:12px;color:var(--ok);margin-bottom:6px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.snip{color:#b9c3d6;font-size:14px;line-height:1.5;margin:0}
.local{--c:#ffb86b}.wiki{--c:#4cc9f0}.video{--c:#ff5c7a}.web{--c:#7b61ff}.code{--c:#43e97b}.archive{--c:#f7d154}
.empty{color:var(--muted);padding:6px 2px;font-size:14px}
</style></head><body>
<div class="top"><a class="logo" href="%%HOME%%">MySearch</a>
<form class="sbox" onsubmit="return go(event)"><input id="q" value="%%QVAL%%" autocomplete="off" enterkeyhint="search"><button>Найти</button></form></div>
<div class="main"><div class="meta">%%META%%</div>%%CHIPS%%%%BODY%%</div><script>%%JS%%</script></body></html>"""

KINDS = {"local": ("⚓ Ваша база", "local"), "wiki": ("📖 Wikipedia", "wiki"), "video": ("▶ YouTube", "video"),
         "web": ("🌐 Веб", "web"), "hn": ("🟧 Hacker News", "code"), "gh": ("🐙 GitHub", "code"),
         "so": ("💬 Stack Overflow", "code"), "archive": ("🏛 Archive.org", "archive")}

SECTIONS = [("local", "⚓ База", "⚓ Из вашей базы", ["local"]),
            ("wiki", "📖 Wiki", "📖 Wikipedia", ["wiki"]),
            ("video", "▶ Видео", "▶ Видео YouTube", ["video"]),
            ("web", "🌐 Веб", "🌐 Открытый веб", ["web"]),
            ("code", "💻 Код", "💻 Код и IT", ["gh", "so", "hn"]),
            ("archive", "🏛 Архив", "🏛 Archive.org", ["archive"])]


def _fill(tpl, mode):
    return (tpl.replace("%%CSS%%", BASE_CSS).replace("%%JS%%", SEARCH_JS.replace("%%BASE%%", mode["search"]))
            .replace("%%HEAD%%", mode["head"]).replace("%%HOME%%", mode["home"]))


def _card(kind, title, url, snippet, thumb=None):
    if not url.startswith(("http://", "https://")):
        return ""
    badge, cls = KINDS[kind]
    host = urllib.parse.urlparse(url).netloc.removeprefix("www.")
    letter = html.escape((host or title or "?")[:1].upper())
    pic = f'<img src="{html.escape(thumb, quote=True)}" alt="" loading="lazy">' if thumb else letter
    return (f'<a class="card {cls}" href="{html.escape(url, quote=True)}"><div class="thumb">{pic}</div>'
            f'<div class="body"><span class="badge">{badge}</span><span class="title">{html.escape(title or url)}</span>'
            f'<div class="url">{html.escape(url)}</div><p class="snip">{html.escape(snippet or "")}</p></div></a>')


def render_home(db, mode):
    if db is not None:
        top = db.top_sites(6)
        top_html = "".join(f'<a class="row" href="{html.escape(r["url"], quote=True)}">'
                           f'{html.escape(r["title"] or r["url"])}</a>' for r in top) \
            or '<div class="muted">Пока пусто — начните сёрфить.</div>'
        st = db.stats()
        stats_html = (f'<div class="stat"><span>Страниц в индексе</span><b>{st["indexed"]}</b></div>'
                      f'<div class="stat"><span>⚓ Якорей</span><b>{st["anchors"]}</b></div>'
                      f'<div class="stat"><span>Посещений</span><b>{st["history"]}</b></div>')
    else:
        top_html = '<div class="muted">В веб-версии история не сохраняется.</div>'
        stats_html = '<div class="muted">🔒 Приватный режим: сервер не хранит ваши запросы.</div>'
    return _fill(HOME_HTML, mode).replace("%%TOP%%", top_html).replace("%%STATS%%", stats_html).encode("utf-8")


def render_results(q, data, errors, elapsed, mode, has_local=True):
    chips = ['<button class="chip on" data-c="all" onclick="filt(\'all\')">Все</button>']
    body = []
    empty = '<div class="empty">Ничего не найдено или источник недоступен.</div>'
    for cat, short, heading, kinds in SECTIONS:
        if cat == "local" and not has_local:
            continue
        items = [(k, r) for k in kinds for r in data.get(k, [])]
        chips.append(f'<button class="chip" data-c="{cat}" onclick="filt(\'{cat}\')">{short} · {len(items)}</button>')
        cards = "".join(_card(k, r["title"], r["url"], r.get("snippet", ""), r.get("thumb")) for k, r in items)
        body.append(f'<section data-cat="{cat}"><h2>{heading} ({len(items)})</h2>{cards or empty}</section>')
    meta = f"Найдено за {elapsed:.2f} с" + (" · часть источников недоступна" if errors else "")
    page = (_fill(RESULTS_HTML, mode).replace("%%TITLE%%", html.escape(q))
            .replace("%%QVAL%%", html.escape(q, quote=True)).replace("%%META%%", meta)
            .replace("%%CHIPS%%", '<div class="chips">' + "".join(chips) + "</div>")
            .replace("%%BODY%%", "".join(body)))
    return page.encode("utf-8")


def build_results_page(q, db, mode):
    t0 = time.time()
    data, errors = run_sources(q)
    data["local"] = db.search_local(q, 10) if db is not None else []
    return render_results(q, data, errors, time.time() - t0, mode, has_local=db is not None)
