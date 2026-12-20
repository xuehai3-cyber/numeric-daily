#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数值日拆 —— 每日数值拆解 + 可复现玩法设计 自动生成管线

流程：按日期轮换选题(游戏 × 数值小点) -> AI 提出候选公开来源 -> 抓取网页正文
     -> AI 严格基于抓到的原文写「今日拆解 + 今日可复现玩法」
     -> 落盘 data/entries/<date>.json -> 重渲染 index.html 与 entries/<date>.html

用法（本地）：
    python scripts/generate.py                     # 生成今天（北京时间）的条目，已存在则跳过
    python scripts/generate.py --date 2026-12-20 --force

云端：.github/workflows/daily.yml 每天北京时间 08:10 自动运行。
环境变量：ZHIPU_API_KEY（云端 secret）；本机缺省回退读 ~/.claude/settings.json。
"""
import argparse
import datetime as dt
import html as html_lib
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import markdown as md_lib
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ENTRIES = DATA / "entries"
ENTRY_PAGES = ROOT / "entries"
QUEUE = DATA / "queue.json"
TZ = dt.timezone(dt.timedelta(hours=8))
START_DATE = dt.date(2026, 12, 20)
SITE_NAME = "数值日拆"

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# glm-5.3-flash 强制思考（thinking 块会吃掉 max_tokens，JSON 被截断）；
# glm-4.7 不思考、直接输出，实测干净。
BASE_URL = os.environ.get("ZHIPU_BASE_URL", "https://open.bigmodel.cn/api/anthropic")
MODEL = os.environ.get("ZHIPU_MODEL", "glm-4.7")
API_KEY = ""

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

DISCOVER_SYSTEM = "你是严谨的资料检索助手。只输出合法 JSON，不输出任何其它文字。"

WRITER_SYSTEM = """你是一位资深游戏数值策划，正在为一个叫「数值日拆」的日更专栏写今天的条目。专栏每天做两件事：
① 从公开资料拆解一款游戏的一个数值小点；
② 设计一个可复现的原创玩法——别人照着规则、数值框架和验证方法，就能做出可玩的原型。

写作铁律（违反任何一条都算失败）：
1. 拆解里只写来源原文里能找到依据的数字。凡具体数字（概率、价格、经验值、系数、公式、时间……）必须紧跟标注 [来源n]（n 是来源编号）。来源里没有的数字不许写。
2. 确实需要假设数字才能讲清的推演，必须写明「推演」并说明这是假设、该怎么验证。
3. 来源之间数据冲突时，把冲突如实写出来，不要擅自调和。
4. 来源没写过的机制名、事件名、术语不要臆造；来源没有的解释性推测请写成「推测」语气。
5. 来源里的表格会以「|」分列给出，第一行通常是表头。引用表格数字前先对清表头与行列的对应关系；对不上或拿不准的，宁可不写这个数字。
6. 说人话。不用营销腔、不堆形容词；中文术语第一次出现时用一句大白话解释。
7. 玩法是原创新设计，不要照搬来源里提到的现有玩法。玩法里的数字属于「设计值」，不必来自来源，但要在数值框架里标明是设计值，并给出初始值和调整方向。
8. 只输出一个 JSON 对象，不要输出 JSON 以外的任何文字，不要用代码块包起来。字段如下：
{"title": "条目标题，≤24字，具体不夸张", "subtitle": "一句话副标题，说清这篇拆出了什么", "point_name": "今天数值小点的具体名字，如「角色升级经验曲线的分段设计」", "teardown_md": "拆解正文（Markdown），500~1200 字：先摆事实和数字（带 [来源n]），再分析这样设计的意图与得失，最后一句结论；可用小标题/表格/列表", "gameplay": {"name": "玩法名，≤12字", "one_liner": "一句话说清卖点", "core_loop": "核心循环（Markdown）150~300字：玩家反复做什么、为什么还想再做一次", "rules_md": "完整规则（Markdown）400~800字：照这份规则就能开玩，写清玩家动作、资源与限制、胜负条件", "numbers_md": "数值框架（Markdown）300~600字：关键数值与公式，用表格给出初始值/取值范围/调整方向，标明是设计值", "validation_md": "怎么验证可复现（Markdown）150~300字：用纸面/表格/网页最小原型验证哪些问题、跑几局、看什么指标算通过"}}"""


def log(msg):
    print(msg, flush=True)


def esc(s):
    return html_lib.escape(str(s or ""))


# ---------------------------------------------------------------- 模型调用

def load_api_key():
    k = os.environ.get("ZHIPU_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
    if k:
        return k
    try:
        s = json.loads((Path.home() / ".claude" / "settings.json").read_text(encoding="utf-8"))
        return (s.get("env") or {}).get("ANTHROPIC_AUTH_TOKEN", "")
    except Exception:
        return ""


def ask(system, user, max_tokens=8000):
    r = requests.post(
        BASE_URL.rstrip("/") + "/v1/messages",
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": MODEL,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        },
        timeout=300,
    )
    r.raise_for_status()
    blocks = r.json().get("content", [])
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def parse_json_loose(text):
    t = (text or "").strip().strip("`").strip()
    t = re.sub(r"^json\s*", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    for open_c, close_c in (("{", "}"), ("[", "]")):
        i, j = t.find(open_c), t.rfind(close_c)
        if i >= 0 and j > i:
            try:
                return json.loads(t[i:j + 1])
            except Exception:
                continue
    raise ValueError("不是合法 JSON：" + t[:120])


def ask_json(system, user, max_tokens=8000, check=None, attempts=3):
    last_err = None
    for i in range(attempts):
        tail = "" if i == 0 else "\n\n注意：上一次输出不是合法或完整的 JSON，请严格按要求只输出一个 JSON。"
        text = ask(system, user + tail, max_tokens=max_tokens)
        try:
            obj = parse_json_loose(text)
            if check is None or check(obj):
                return obj
            last_err = "字段不完整"
        except Exception as ex:
            last_err = ex
        log(f"  [json] 第 {i + 1} 次解析失败：{last_err}")
        time.sleep(1)
    raise SystemExit(f"模型输出解析失败：{last_err}")


# ---------------------------------------------------------------- 选题

def pick_topic(d, exclude=None):
    q = json.loads(QUEUE.read_text(encoding="utf-8"))
    games, types = q["games"], q["point_types"]
    used = set()
    for p in ENTRIES.glob("*.json"):
        if exclude and p.stem == exclude:
            continue
        try:
            e = json.loads(p.read_text(encoding="utf-8"))
            used.add((e.get("game"), e.get("point_type")))
        except Exception:
            pass
    n0 = max(0, (d - START_DATE).days)
    total = len(games) * len(types)
    for n in range(n0, n0 + total + 1):
        idx = n % total
        g = games[idx % len(games)]
        t = types[(idx // len(games) + idx) % len(types)]
        if (g, t) not in used:
            return g, t
    raise SystemExit("题库已全部用完，请在 data/queue.json 里补充游戏或小点类型")


# ---------------------------------------------------------------- 采集来源

def norm_url(u):
    try:
        p = urlparse(u.strip())
        query = "&".join(x for x in (p.query or "").split("&")
                         if x and not x.lower().startswith("utm_"))
        path = p.path.rstrip("/") or "/"
        return f"{p.scheme}://{p.netloc.lower()}{path}{'?' + query if query else ''}"
    except Exception:
        return u


def bing_search(query, limit=5):
    try:
        r = requests.get(
            "https://www.bing.com/search",
            params={"q": query, "setlang": "zh-Hans"},
            headers=UA,
            timeout=25,
        )
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        out = []
        for li in soup.select("li.b_algo"):
            a = li.select_one("h2 a")
            if not a or not a.get("href"):
                continue
            href = a["href"]
            if not href.startswith("http") or "bing.com/ck" in href:
                continue
            out.append({"title": a.get_text(" ", strip=True)[:80], "url": href})
            if len(out) >= limit:
                break
        return out
    except Exception as ex:
        log(f"  [bing] 失败：{type(ex).__name__}")
        return []


def serialize_table(tbl):
    rows = []
    for tr in tbl.find_all("tr"):
        cells = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"], recursive=False)]
        if any(cells):
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def fetch_page(url):
    try:
        r = requests.get(url, headers=UA, timeout=20, allow_redirects=True)
    except Exception:
        return None
    if r.status_code != 200:
        return None
    ctype = (r.headers.get("content-type") or "").lower()
    if "html" not in ctype and "text" not in ctype:
        return None
    if not r.encoding or r.encoding.lower() in ("iso-8859-1", "ascii"):
        r.encoding = r.apparent_encoding or "utf-8"
    try:
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception:
        return None
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "svg", "iframe", "form"]):
        tag.decompose()
    for tbl in soup.find_all("table"):
        pre = soup.new_tag("pre")
        pre.string = "\n【表格】\n" + serialize_table(tbl) + "\n"
        tbl.replace_with(pre)
    title = soup.title.get_text(strip=True) if soup.title else ""
    lines = [ln.strip() for ln in soup.get_text("\n").splitlines()]
    lines = [ln for ln in lines if len(ln) >= 6]
    text = re.sub(r"\n{2,}", "\n", "\n".join(lines))
    if len(text) < 300:
        return None
    return {"title": title[:80], "text": text[:12000]}


def discover_sources(game, ptype, date_str):
    prompt = f"""今天是 {date_str}。今天的选题：游戏《{game}》的「{ptype}」。

请给出最多 6 个最可能包含这个选题真实公开资料（具体数值、公式、表格、官方说明）的网页 URL。优先级：
1. 官方 Wiki / 游戏百科（如 wiki.biligame.com、huijiwiki.com、zh.wikipedia.org、fandom.com）
2. 游戏官网公告、TapTap 游戏页
3. 带具体数字的攻略或报道

要求：
- 只给你有把握真实存在的 URL，宁可少给也不要编；
- 输出 JSON 数组，每项格式：{{"title": "页面标题", "url": "https://…", "note": "这页能支撑什么数字或事实，一句话"}}"""

    candidates = []
    try:
        arr = ask_json(DISCOVER_SYSTEM, prompt, max_tokens=2000,
                       check=lambda o: isinstance(o, list))
        for it in arr:
            if isinstance(it, dict) and isinstance(it.get("url"), str) and it["url"].startswith("http"):
                candidates.append({"title": str(it.get("title") or ""), "url": it["url"]})
    except SystemExit as ex:
        log(f"  [ai] 来源候选失败，只用 Bing：{ex}")

    for q in (f"{game} {ptype} 数值", f"{game} {ptype} 攻略 数据", f"{game} {ptype} wiki"):
        candidates.extend(bing_search(q, limit=5))

    base_name = re.split(r"[：:（(]", game)[0].strip()
    sources, seen, host_count, tried = [], set(), {}, 0
    for c in candidates:
        u = norm_url(c["url"])
        if u in seen:
            continue
        seen.add(u)
        host = urlparse(u).netloc
        if host_count.get(host, 0) >= 2:
            continue
        if tried >= 14 or len(sources) >= 5:
            break
        tried += 1
        page = fetch_page(u)
        if not page:
            continue
        title = page["title"] or c["title"] or u
        hay = title + "\n" + page["text"]
        if game not in hay and base_name not in hay:
            log(f"  [过滤] 页面不含《{game}》相关内容：{u[:70]}")
            continue
        host_count[host] = host_count.get(host, 0) + 1
        sources.append({"title": title, "url": u, "text": page["text"][:5500]})
        log(f"  [源{len(sources)}] {title[:36]} | {u[:90]}（{len(page['text'])}字）")
        time.sleep(0.3)
    return sources


# ---------------------------------------------------------------- 写作

def write_entry(game, ptype, sources):
    blocks = []
    for i, s in enumerate(sources, 1):
        blocks.append(f"【来源{i}】{s['title']}\nURL: {s['url']}\n正文摘取:\n{s['text']}\n")
    user = (f"【今日选题】\n游戏：《{game}》\n数值小点方向：{ptype}\n\n"
            f"【已抓取的公开来源原文】（共 {len(sources)} 篇，引用时用 [来源n]）\n\n"
            + "\n".join(blocks))

    def check(obj):
        if not isinstance(obj, dict):
            return False
        gp = obj.get("gameplay")
        return bool(obj.get("title") and obj.get("teardown_md") and isinstance(gp, dict)
                    and all(gp.get(k) for k in ("name", "core_loop", "rules_md", "numbers_md", "validation_md")))

    return ask_json(WRITER_SYSTEM, user, max_tokens=10000, check=check)


# ---------------------------------------------------------------- 渲染站点

CITE_RE = re.compile(r"\[来源(\d+)\]")


def md2html(text):
    return md_lib.markdown(text or "", extensions=["tables", "fenced_code", "sane_lists"])


def apply_cites(html_text, n_sources):
    def rep(m):
        n = int(m.group(1))
        if 1 <= n <= n_sources:
            return f'<sup class="cite"><a href="#src-{n}">{n}</a></sup>'
        return m.group(0)
    return CITE_RE.sub(rep, html_text)


def page_shell(title_html, body_html, root="."):
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title_html}</title>
<link rel="icon" href="{root}/assets/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="{root}/assets/style.css">
</head>
<body>
<header class="site-head">
  <a class="brand" href="{root}/index.html">{SITE_NAME}</a>
  <span class="brand-sub">每日一个小点</span>
</header>
{body_html}
</body>
</html>
"""


def render_index_page(entries):
    cards = []
    for e in entries:
        cards.append(
            f'<a class="card" href="entries/{esc(e["date"])}.html">\n'
            f'  <div class="card-meta"><time>{esc(e["date"])}</time>'
            f'<span class="tag">《{esc(e["game"])}》 · {esc(e["point_type"])}</span></div>\n'
            f'  <h2 class="card-title">{esc(e.get("title"))}</h2>\n'
            f'  <p class="card-sub">{esc(e.get("subtitle"))}</p>\n'
            f'</a>')
    body = f"""<main class="wrap">
  <section class="hero">
    <p class="hero-mark">每日更新 · 北京时间 08:10</p>
    <h1>{SITE_NAME}</h1>
    <p class="hero-lede">每天拆一个游戏的数值小点，再设计一个当天就能开工验证的新玩法。</p>
    <p class="hero-meta">已更新 {len(entries)} 期</p>
  </section>
  <section class="list">
{"".join(cards)}
  </section>
  <footer class="foot">
    <p>{SITE_NAME} · 内容由自动管线结合公开来源生成，引用数字请以来源原文为准。</p>
  </footer>
</main>"""
    return page_shell(SITE_NAME, body, root=".")


def render_entry_page(e):
    sources = e.get("sources") or []
    n = len(sources)
    gp = e.get("gameplay") or {}
    teardown_html = apply_cites(md2html(e.get("teardown_md")), n)
    src_items = "\n".join(
        f'<li id="src-{i}"><a href="{esc(s.get("url"))}" target="_blank" rel="noopener">'
        f'{esc(s.get("title") or s.get("url"))}</a>'
        f'<span class="src-host">{esc(urlparse(s.get("url", "")).netloc)}</span></li>'
        for i, s in enumerate(sources, 1))
    meta = e.get("meta") or {}
    generated = esc(meta.get("generated_at", "")[:16].replace("T", " "))
    body = f"""<main class="wrap entry">
  <a class="back" href="../index.html">← 返回全部条目</a>
  <p class="kicker">{esc(e.get("date"))} · 《{esc(e.get("game"))}》 · {esc(e.get("point_type"))}</p>
  <h1>{esc(e.get("title"))}</h1>
  <p class="lede">{esc(e.get("subtitle"))}</p>

  <section>
    <h2 class="sec-title"><span class="sec-num">01</span>今日拆解 · {esc(e.get("point_name", ""))}</h2>
    {teardown_html}
  </section>

  <section>
    <h2 class="sec-title"><span class="sec-num">02</span>今日可复现玩法 · {esc(gp.get("name", ""))}</h2>
    <p class="oneliner">{esc(gp.get("one_liner", ""))}</p>
    <h3>核心循环</h3>
    {md2html(gp.get("core_loop"))}
    <h3>完整规则</h3>
    {md2html(gp.get("rules_md"))}
    <h3>数值框架</h3>
    {md2html(gp.get("numbers_md"))}
    <h3>怎么验证可复现</h3>
    {md2html(gp.get("validation_md"))}
  </section>

  <section>
    <h2 class="sec-title"><span class="sec-num">03</span>来源</h2>
    <ol class="source-list">
{src_items}
    </ol>
  </section>

  <footer class="foot">
    <p>{SITE_NAME} · 自动生成于 {generated}（北京时间） · 模型 {esc(meta.get("model", ""))}</p>
    <p>内容由自动管线基于上列公开来源生成；引自来源的数字请在原文中核对。</p>
  </footer>
</main>"""
    return page_shell(f'{e.get("title")} · {SITE_NAME}', body, root="..")


def render_site():
    entries = []
    for p in sorted(ENTRIES.glob("*.json")):
        try:
            entries.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception as ex:
            log(f"[warn] 跳过 {p.name}：{ex}")
    entries.sort(key=lambda e: e.get("date", ""), reverse=True)
    ENTRY_PAGES.mkdir(parents=True, exist_ok=True)
    for e in entries:
        (ENTRY_PAGES / f"{e['date']}.html").write_text(render_entry_page(e), encoding="utf-8")
    (ROOT / "index.html").write_text(render_index_page(entries), encoding="utf-8")
    log(f"[site] index.html + {len(entries)} 篇条目页已渲染")


# ---------------------------------------------------------------- 主流程

def main():
    global API_KEY
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=os.environ.get("ENTRY_DATE") or None,
                    help="指定日期 YYYY-MM-DD（默认北京时间今天，也可用环境变量 ENTRY_DATE）")
    ap.add_argument("--force", action="store_true", help="当天条目已存在也重新生成")
    args = ap.parse_args()
    ENTRIES.mkdir(parents=True, exist_ok=True)

    d = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(TZ).date()
    date_str = d.isoformat()
    out = ENTRIES / f"{date_str}.json"
    if out.exists() and not args.force:
        log(f"[skip] {date_str} 条目已存在")
        render_site()
        return

    API_KEY = load_api_key()
    if not API_KEY:
        sys.exit("缺少 ZHIPU_API_KEY（环境变量或 ~/.claude/settings.json）")

    game, ptype = pick_topic(d, exclude=date_str)
    log(f"[{date_str}] 今日选题：《{game}》 · {ptype}")

    sources = discover_sources(game, ptype, date_str)
    if not sources:
        sys.exit("没有抓到任何可用来源，放弃生成（不编造）")

    written = write_entry(game, ptype, sources)
    gp = written["gameplay"]
    entry = {
        "date": date_str,
        "game": game,
        "point_type": ptype,
        "point_name": written.get("point_name", ""),
        "title": written["title"],
        "subtitle": written.get("subtitle", ""),
        "teardown_md": written["teardown_md"],
        "gameplay": {k: gp.get(k, "") for k in
                     ("name", "one_liner", "core_loop", "rules_md", "numbers_md", "validation_md")},
        "sources": [{"title": s["title"], "url": s["url"]} for s in sources],
        "meta": {
            "model": MODEL,
            "generated_at": dt.datetime.now(TZ).isoformat(timespec="seconds"),
            "n_sources": len(sources),
        },
    }
    out.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"[保存] {out.relative_to(ROOT)}")
    render_site()
    log("[done]")


if __name__ == "__main__":
    main()
