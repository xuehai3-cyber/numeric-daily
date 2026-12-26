#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数值日拆 —— 每日数值拆解 + 可复现玩法设计 自动生成管线

流程：按日期轮换选题(游戏 × 数值小点) -> AI 提出候选公开来源 -> 抓取网页正文
     -> AI 严格基于抓到的原文写「今日拆解 + 今日可复现玩法」
     -> 落盘 data/entries/<date>.json -> 重渲染 index.html 与 entries/<date>.html

用法（本地）：
    python scripts/generate.py                     # 生成今天（北京时间）的条目，已存在则跳过
    python scripts/generate.py --date 2026-12-20 --force

云端：.github/workflows/daily.yml 每天自动运行（cron 一天三次，已生成则跳过）。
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
from urllib.parse import quote, unquote, urljoin, urlparse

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

拆解部分的核心要求（专栏的卖点是「分析」，不是抄数字）：
A. 先摆事实和数字；
B. 能归纳的公式或规律一定要捋出来：来源里出现成组数字/表格（每级需求、每档价格、每次概率、每星消耗……）时，尝试归纳公式（等差/等比/分段线性/二次等），写出公式形式，并用来源里至少 2 个数据点代入验证；归纳不出就如实写「只能观察到规律，推不出公式」；
C. 回答「策划为什么用这些数字」：这个数字管着什么、卡点在哪、想让玩家做什么（拉留存 / 卡付费 / 制造锚点 / 平滑前期……），分析要落到具体数字上；推测必须用「推测」标明；
D. 最后一句结论。

写作铁律（违反任何一条都算失败）：
1. 拆解里只写来源原文里能找到依据的数字。凡具体数字（概率、价格、经验值、系数、公式、时间……）必须紧跟标注 [来源n]（n 是来源编号）。来源里没有的数字不许写。
2. 确实需要假设数字才能讲清的推演，必须写明「推演」并说明这是假设、该怎么验证。
3. 来源之间数据冲突时，把冲突如实写出来，不要擅自调和。
4. 来源没写过的机制名、事件名、术语不要臆造；来源没有的解释性推测请写成「推测」语气。
5. 来源里的表格会以「|」分列给出，第一行通常是表头。引用表格数字前先对清表头与行列的对应关系；对不上或拿不准的，宁可不写这个数字。
6. 说人话。不用营销腔、不堆形容词；中文术语第一次出现时用一句大白话解释。
7. Markdown 排版：小标题统一用「###」（不要用 ## 或 #）；列表每项单独一行、以「- 」开头，列表前后各空一行。
8. 玩法是原创新设计，不要照搬来源里提到的现有玩法。玩法里的数字属于「设计值」，不必来自来源，但要在数值框架里标明是设计值，并给出初始值和调整方向。
9. 只输出一个 JSON 对象，不要输出 JSON 以外的任何文字，不要用代码块包起来。字段如下：
{"title": "条目标题，≤24字，具体不夸张", "subtitle": "一句话副标题，说清这篇拆出了什么", "point_name": "今天数值小点的具体名字，如「角色升级经验曲线的分段设计」", "teardown_md": "拆解正文（Markdown），600~1400 字：① 摆事实和数字（带 [来源n]）；② 归纳公式或规律（写出公式并用来源中至少 2 个数据点验证）；③ 分析策划为什么用这些数字（推测要标注）；④ 一句结论。可用小标题/表格/列表", "gameplay": {"name": "玩法名，≤12字", "one_liner": "一句话说清卖点", "core_loop": "核心循环（Markdown）150~300字：玩家反复做什么、为什么还想再做一次", "rules_md": "完整规则（Markdown）400~800字：照这份规则就能开玩，写清玩家动作、资源与限制、胜负条件", "numbers_md": "数值框架（Markdown）300~600字：关键数值与公式，用表格给出初始值/取值范围/调整方向，标明是设计值", "validation_md": "怎么验证可复现（Markdown）150~300字：用纸面/表格/网页最小原型验证哪些问题、跑几局、看什么指标算通过"}}"""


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

    # 重点游戏优先：每天在 focus_games 之间交替，系统池用各自专属的 systems 清单
    focus = q.get("focus_games") or []
    systems = q.get("systems") or {}
    if focus:
        for step in range(0, 400):
            g = focus[step % len(focus)]
            pool = systems.get(g) or types
            t = pool[(step // len(focus)) % len(pool)]
            if (g, t) not in used:
                return g, t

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


def fetch_via_jina(url):
    """直连被反爬挡住（403/429/567）时的兜底：用公共阅读代理 r.jina.ai 抓一次"""
    try:
        r = requests.get("https://r.jina.ai/" + url, headers=UA, timeout=40)
    except Exception:
        return None
    if r.status_code != 200 or len(r.text) < 300:
        return None
    title = ""
    for ln in r.text.splitlines()[:6]:
        if ln.startswith("Title:"):
            title = ln.split(":", 1)[1].strip()[:80]
            break
    return {"title": title or url, "text": r.text[:12000]}


def fetch_page(url):
    try:
        r = requests.get(url, headers=UA, timeout=20, allow_redirects=True)
    except Exception as ex:
        log(f"  [抓取失败] {url[:80]}：{type(ex).__name__} {str(ex)[:70]}")
        j = fetch_via_jina(url)
        if j:
            log(f"  [代理抓到] {url[:70]}（{len(j['text'])}字）")
        return j
    if r.status_code != 200:
        log(f"  [抓取失败] {url[:80]}：HTTP {r.status_code}")
        if r.status_code in (403, 429, 567):
            j = fetch_via_jina(url)
            if j:
                log(f"  [代理抓到] {url[:70]}（{len(j['text'])}字）")
            return j
        return None
    ctype = (r.headers.get("content-type") or "").lower()
    if "html" not in ctype and "text" not in ctype:
        log(f"  [抓取失败] {url[:80]}：不是网页（{ctype[:30]}）")
        return None
    if not r.encoding or r.encoding.lower() in ("iso-8859-1", "ascii"):
        r.encoding = r.apparent_encoding or "utf-8"
    try:
        soup = BeautifulSoup(r.text, "html.parser")
    except Exception as ex:
        log(f"  [抓取失败] {url[:80]}：解析出错 {type(ex).__name__}")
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
    api_text = wiki_api_text(url)
    if api_text and len(api_text) > len(text):
        text = api_text
    if len(text) < 300:
        log(f"  [抓取失败] {url[:80]}：正文太短（{len(text)} 字）")
        return None
    return {"title": title[:80], "text": text[:12000]}


def so_search(query, limit=6):
    """360 搜索（中文查询比 Bing 靠谱）；结果链接是 so.com/link 跳转页，需解析真实 URL。"""
    try:
        r = requests.get("https://www.so.com/s?q=" + quote(query), headers=UA, timeout=25)
    except Exception as ex:
        log(f"  [so] 失败：{type(ex).__name__}")
        return []
    if r.status_code != 200:
        log(f"  [so] 失败：HTTP {r.status_code}")
        return []
    r.encoding = r.apparent_encoding or "utf-8"
    soup = BeautifulSoup(r.text, "html.parser")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        h, t = a["href"], a.get_text(" ", strip=True)
        if not h.startswith("https://www.so.com/link") or len(t) < 6 or h in seen:
            continue
        seen.add(h)
        try:
            rr = requests.get(h, headers=UA, timeout=15)
            m = re.search(r'window\.location\.replace\("([^"]+)"\)', rr.text)
            url = m.group(1) if m else ""
        except Exception:
            url = ""
        if url.startswith("http"):
            out.append({"title": t[:80], "url": url})
        if len(out) >= limit:
            break
    return out


def wiki_api_text(url):
    """wiki.biligame.com 页面用 MediaWiki API 取渲染正文，比抓 HTML 更全。"""
    p = urlparse(url)
    if "wiki.biligame.com" not in p.netloc:
        return None
    parts = [x for x in p.path.split("/") if x]
    if len(parts) < 2:
        return None
    slug, title = parts[0], unquote(parts[1])
    try:
        r = requests.get(f"{p.scheme}://{p.netloc}/{slug}/api.php",
                         params={"action": "parse", "page": title, "prop": "text", "format": "json"},
                         headers=UA, timeout=20)
        html = (r.json().get("parse", {}).get("text", {}) or {}).get("*", "")
    except Exception:
        return None
    if len(html) < 500:
        return None
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return None
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "svg", "iframe", "form"]):
        tag.decompose()
    for tbl in soup.find_all("table"):
        pre = soup.new_tag("pre")
        pre.string = "\n【表格】\n" + serialize_table(tbl) + "\n"
        tbl.replace_with(pre)
    lines = [ln.strip() for ln in soup.get_text("\n").splitlines()]
    lines = [ln for ln in lines if len(ln) >= 6]
    text = re.sub(r"\n{2,}", "\n", "\n".join(lines))
    return text[:12000] if len(text) >= 300 else None


SYN_KEYWORDS = {
    "付费": ["充值", "首充", "礼包", "商城"],
    "定价": ["价格", "礼包", "商城"],
    "抽卡": ["抽卡", "卡池", "保底"],
    "概率": ["概率", "卡池"],
    "成长": ["升级", "等级", "经验"],
    "经济": ["商店", "兑换", "资源"],
    "战斗": ["伤害", "攻击"],
    "体力": ["体力"],
    "奖励": ["奖励"],
    "关卡": ["关卡"],
    "任务": ["任务"],
    "膨胀": ["数值"],
    "掉落": ["掉落"],
    "签到": ["签到"],
    "排行": ["排行"],
    "养成": ["升级", "进阶", "突破", "升星"],
    "扫荡": ["扫荡", "体力"],
    "竞技": ["竞技场"],
    "远征": ["远征"],
    "觉醒": ["觉醒"],
}


def topic_keywords(ptype):
    kw = [t for t in re.split(r"[与和、（）()\s/]+", ptype) if t]
    for trig, words in SYN_KEYWORDS.items():
        if trig in ptype:
            kw.extend(words)
    out = []
    for k in kw:
        if k not in out:
            out.append(k)
    return out[:5]


def wiki_search_links(base_url, keyword, limit=4):
    """MediaWiki 站内搜索（哔哩哔哩 wiki 等）：拿结果页标题链接当候选来源"""
    p = urlparse(base_url)
    for root in (base_url, f"{p.scheme}://{p.netloc}/"):
        u = root.rstrip("/") + "/index.php?search=" + quote(keyword)
        try:
            r = requests.get(u, headers=UA, timeout=20)
        except Exception:
            continue
        if r.status_code != 200:
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        out = []
        for a in soup.select(".mw-search-result-heading a"):
            href = urljoin(u, a.get("href", ""))
            if href.startswith("http"):
                out.append({"title": a.get_text(" ", strip=True), "url": href})
            if len(out) >= limit:
                break
        if out:
            return out
    return []


def wiki_bases(urls):
    """从一批 URL 里提取 wiki 根地址（如 https://wiki.biligame.com/zzz/）"""
    bases = []
    for u in urls:
        p = urlparse(u)
        if ("wiki" in p.netloc or "gamekee" in p.netloc) and not p.query:
            parts = [x for x in p.path.split("/") if x]
            base = f"{p.scheme}://{p.netloc}/" + (parts[0] + "/" if parts else "")
            if base not in bases:
                bases.append(base)
    return bases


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
    # 1) 重点游戏的专属 wiki（queue.json 的 wiki 字段）：站内搜索
    qcfg = json.loads(QUEUE.read_text(encoding="utf-8"))
    wiki_base = (qcfg.get("wiki") or {}).get(game)
    if wiki_base:
        for kw in topic_keywords(ptype)[:3]:
            hits = wiki_search_links(wiki_base, kw)
            log(f"  [wiki搜] {kw} -> {len(hits)} 条")
            candidates.extend(hits)

    # 2) 360 搜索（中文查询比 Bing 靠谱）
    kws = topic_keywords(ptype)
    for q in (f"{game} {' '.join(kws[:2])}", f"{game} {ptype} 攻略", f"{game} {ptype} 数值 公式"):
        candidates.extend(so_search(q, limit=5))

    # 3) AI 提候选 URL
    try:
        arr = ask_json(DISCOVER_SYSTEM, prompt, max_tokens=2600,
                       check=lambda o: isinstance(o, list))
        for it in arr:
            if isinstance(it, dict) and isinstance(it.get("url"), str) and it["url"].startswith("http"):
                candidates.append({"title": str(it.get("title") or ""), "url": it["url"]})
    except SystemExit as ex:
        log(f"  [ai] 来源候选失败，继续用搜索结果：{ex}")

    # 4) Bing 兜底
    for q in (f"{game} {ptype} 数值", f"{game} {ptype} 攻略 数据", f"{game} {ptype} wiki"):
        candidates.extend(bing_search(q, limit=5))

    base_name = re.split(r"[：:（(]", game)[0].strip()
    sources, seen, host_count, tried = [], set(), {}, 0

    def try_candidates(cands, budget):
        nonlocal tried
        for c in cands:
            u = norm_url(c["url"])
            if u in seen:
                continue
            seen.add(u)
            host = urlparse(u).netloc
            if host_count.get(host, 0) >= 2:
                continue
            if tried >= budget or len(sources) >= 5:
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

    try_candidates(candidates, 20)

    if len(sources) < 2:
        log(f"  [补] 第一轮只抓到 {len(sources)} 个来源，换路再试")
        round2 = []
        try:
            tried_urls = [c["url"] for c in candidates[:6]]
            prompt2 = prompt + ("\n\n第一次给的这些 URL 打不开或不存在：" + "、".join(tried_urls)
                                + "。请换一批不同的 URL；尤其请给出该游戏在 wiki.biligame.com 上的 Wiki 首页地址"
                                  "（形如 https://wiki.biligame.com/<代号>/ 的根页面，其它百科站根页面也行），"
                                  "不要猜具体子页面路径。同样只输出 JSON 数组。")
            arr2 = ask_json(DISCOVER_SYSTEM, prompt2, max_tokens=2600,
                            check=lambda o: isinstance(o, list))
            for it in arr2:
                if isinstance(it, dict) and isinstance(it.get("url"), str) and it["url"].startswith("http"):
                    round2.append({"title": str(it.get("title") or ""), "url": it["url"]})
        except SystemExit as ex:
            log(f"  [ai] 第二轮候选失败：{ex}")
        # wiki 站内搜索：从两轮候选里提取 wiki 根地址，用选题关键词搜
        extra = list(round2)
        for base in wiki_bases([c["url"] for c in candidates + round2])[:4]:
            for kw in topic_keywords(ptype)[:3]:
                extra.extend(wiki_search_links(base, kw))
            if len(extra) >= 24:
                break
        try_candidates(extra, 30)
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

SITE_DESC = ("每天拆一个游戏数值小点，再设计一个可复现的原创玩法；"
             "拆解里的数字都标了来源，每天更新一期。")

LIST_RE = re.compile(r"^(\s*)([-*+] |\d+[.、] )")


def normalize_lists(text):
    """Python-Markdown 要求列表前有空行，否则整串被当成普通段落；这里自动补空行。"""
    out = []
    for ln in (text or "").splitlines():
        if (LIST_RE.match(ln) and out and out[-1].strip()
                and not LIST_RE.match(out[-1])
                and not out[-1].lstrip().startswith(("#", "|"))):
            out.append("")
        out.append(ln)
    return "\n".join(out)


def md2html(text):
    html_text = md_lib.markdown(normalize_lists(text), extensions=["tables", "fenced_code", "sane_lists"])
    # 正文里的小标题统一降为 h3：模型写 ## 或 ### 都落到同一级，避免和栏目 h2 同级、也避免跳级
    for src in (1, 2, 3, 4, 5):
        html_text = html_text.replace(f"<h{src}>", "<h3>").replace(f"</h{src}>", "</h3>")
    return html_text


def apply_cites(html_text, n_sources, link=True):
    def rep(m):
        n = int(m.group(1))
        if 1 <= n <= n_sources:
            if link:
                return f'<sup class="cite"><a href="#src-{n}">{n}</a></sup>'
            return f'<sup class="cite">{n}</sup>'
        return m.group(0)
    return CITE_RE.sub(rep, html_text)


def page_shell(title, desc, body_html, base=""):
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<meta property="og:type" content="website">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(desc)}">
<meta property="og:image" content="https://xuehai3-cyber.github.io/numeric-daily/share.jpg">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="{base}assets/favicon.svg" type="image/svg+xml">
<meta name="theme-color" content="#191a1d">
<link rel="stylesheet" href="{base}assets/g1.css">
</head>
<body>
{body_html}
</body>
</html>
"""


def nav_html(base, latest_href, active=""):
    def cur(k):
        return ' aria-current="page"' if active == k else ""
    return f"""<header class="top wrap">
  <a class="logo" href="{base}index.html">数值<i>日拆</i></a>
  <nav aria-label="主导航">
    <a href="{base}index.html#issues">往期</a>
    <a href="{base}index.html#how">方法</a>
    <a href="{base}dex.html"{cur('dex')}>图鉴</a>
    <a href="{base}cards.html"{cur('cards')}>卡牌库</a>
  </nav>
  <a class="pill" href="{latest_href}">读最新一期 →</a>
</header>"""


def footer_html(base):
    return f"""<footer>
  <div class="in">
    <span>数值日拆 · 2026</span>
    <span><a href="{base}index.html#issues">往期</a> · <a href="{base}dex.html">图鉴</a> · <a href="{base}cards.html">卡牌库</a> · <a href="https://github.com/xuehai3-cyber/numeric-daily">GitHub 源码</a></span>
    <span>内容由自动管线生成，引用数字请以来源原文为准</span>
  </div>
</footer>"""


def render_index_page(entries):
    n = len(entries)
    latest = entries[0]["date"] if entries else ""
    cards = "\n".join(
        f'      <a class="card" href="entries/{esc(e["date"])}.html">\n'
        f'        <div class="top"><span class="date">{esc(e["date"])[5:].replace("-", ".")}</span>'
        f'<span class="tags"><span class="tag">《{esc(e["game"])}》</span>'
        f'<span class="tag alt">{esc(e["point_type"])}</span></span></div>\n'
        f'        <h3>{esc(e.get("title"))}</h3>\n'
        f'        <p>{esc(e.get("subtitle"))}</p>\n'
        f'        <div class="go">读这一期 →</div>\n'
        f'      </a>'
        for e in entries)
    body = f"""{nav_html("", f"entries/{latest}.html")}

<main class="wrap">
  <section class="hero">
    <div>
      <h1>游戏数值拆解，<br>每天一个<em>小点</em>和一个可复现玩法</h1>
      <p class="lead">每期先抓公开网页原文再写：拆解里的数字都标了来源，来源没有的不写；玩法是一份照着规则就能做出原型的完整文档。</p>
      <div class="btns"><a class="btn1" href="entries/{latest}.html">读最新一期</a><a class="btn2" href="#issues">看往期目录</a></div>
    </div>
    <div class="no">{n:02d}<small>期 · 每天更新</small></div>
  </section>

  <section id="issues">
    <div class="sechead"><h2>往期目录</h2><span>共 {n} 期，每天加一期</span></div>
    <div class="grid">
{cards}
    </div>
  </section>

  <section class="tools" id="tools">
    <div class="sechead"><h2>工具箱</h2><span>两个可交互的二级页面</span></div>
    <div class="grid">
      <a class="card tool" href="dex.html">
        <span class="tk">DEX · 交互</span>
        <h3>数值图鉴</h3>
        <p>左边列表可搜索、可按游戏和小点类型筛选；右边是选中那期的数据面板：引用来源、角标数、字数条，还有拆解 / 玩法 / 来源三个页签。</p>
        <div class="go">打开图鉴 →</div>
      </a>
      <a class="card tool" href="cards.html">
        <span class="tk">CARDS · 交互</span>
        <h3>玩法卡牌库</h3>
        <p>每期一个「可复现玩法」做成卡牌：核心循环、完整规则、数值框架、验证方法，点开看卡面；可以收藏，下次回来还在。</p>
        <div class="go">打开卡牌库 →</div>
      </a>
    </div>
  </section>

  <section id="how">
    <div class="sechead"><h2>每期怎么做</h2><span>从选题到上线四步，全程无人值守</span></div>
    <div class="steps">
      <div class="step"><b>01 选题轮换</b><p>按日期在「游戏 × 数值小点」题池里轮换，写过的组合不再重复。</p></div>
      <div class="step"><b>02 抓取原文</b><p>模型先提候选来源，搜索补位；抓公开网页正文，表格转成分列文本。</p></div>
      <div class="step"><b>03 写作</b><p>拆解只依据抓到的原文写，数字标出处；玩法另写一份原创规则文档。</p></div>
      <div class="step"><b>04 发布</b><p>写入仓库并自动提交，网页随即更新；抓不到可用来源就放弃当天。</p></div>
    </div>
  </section>

  <section id="rule">
    <div class="band">拆解里的每个数字都标了来源；来源没有的不写，推演必须写明。玩法里的数字是<em>设计值</em>，和真实数据分开。</div>
  </section>
</main>

{footer_html("")}"""
    return page_shell(f"{SITE_NAME}：每天拆一个游戏数值小点", SITE_DESC, body)


def _sidebar_bars(stats, max_stats):
    rows = [("引用来源", "n_sources"), ("引用角标", "cites"), ("拆解字数", "teardown_chars"), ("玩法字数", "gameplay_chars")]
    out = []
    for label, key in rows:
        v = stats.get(key, 0) or 0
        mx = (max_stats or {}).get(key) or v or 1
        w = max(3, round(v / mx * 100))
        out.append(
            '<div class="bar-row"><span class="k">' + label + '</span>'
            '<span class="bar-track"><span class="bar-fill" style="width:' + str(w) + '%"></span></span>'
            '<span class="v">' + f"{v:,}" + '</span></div>')
    return "\n".join(out)


def render_entry_page(e, latest_date, payload=None, peers=None, max_stats=None):
    sources = e.get("sources") or []
    n = len(sources)
    gp = e.get("gameplay") or {}
    teardown_html = apply_cites(md2html(e.get("teardown_md")), n)
    src_items = "\n".join(
        f'        <li id="src-{i}"><a href="{esc(s.get("url"))}" target="_blank" rel="noopener">'
        f'{esc(s.get("title") or s.get("url"))}</a>'
        f'<span class="src-host">{esc(urlparse(s.get("url", "")).netloc)}</span></li>'
        for i, s in enumerate(sources, 1))
    meta = e.get("meta") or {}
    generated = esc(meta.get("generated_at", "")[:16].replace("T", " "))
    desc = (e.get("subtitle") or SITE_DESC)[:100]
    base = "../"
    payload = payload or _entry_payload(e)
    bars_html = _sidebar_bars(payload.get("stats") or {}, max_stats)
    peers_html = ""
    if peers:
        links = "\n".join(
            f'<a href="{esc(x.get("date"))}.html"><span class="so-date">{esc(x.get("date"))}</span>'
            f'<span class="so-title">{esc(x.get("title"))}</span></a>'
            for x in peers[:6])
        peers_html = (
            '      <section class="side-card">\n'
            f'        <h2 class="side-h">《{esc(e.get("game"))}》其它期</h2>\n'
            '        <div class="side-others">\n'
            + links + '\n        </div>\n      </section>\n')
    body = f"""{nav_html(base, f"{latest_date}.html")}

<main class="wrap">
  <header class="entry-head">
    <p class="kicker">{esc(e.get("date"))} · 《{esc(e.get("game"))}》 · {esc(e.get("point_type"))}</p>
    <h1 class="entry-title">{esc(e.get("title"))}</h1>
    <p class="entry-sub">{esc(e.get("subtitle"))}</p>
    <p class="chips"><span class="chip pink">今日玩法 · {esc(gp.get("name", ""))}</span><span class="chip cyan">{n} 个来源</span><span class="chip line">自动生成</span></p>
  </header>
  <div class="entry-grid">
    <article class="entry-body">
      <section class="sec" id="sec-1">
        <h2 class="sec-h2"><b>01</b>今日拆解 · {esc(e.get("point_name", ""))}</h2>
        <div class="prose">
{teardown_html}
        </div>
      </section>
      <section class="sec" id="sec-2">
        <h2 class="sec-h2"><b>02</b>今日可复现玩法 · {esc(gp.get("name", ""))}</h2>
        <p class="oneliner">{esc(gp.get("one_liner", ""))}</p>
        <h3 class="sub-h">核心循环</h3>
        <div class="prose">{md2html(gp.get("core_loop"))}</div>
        <h3 class="sub-h">完整规则</h3>
        <div class="prose">{md2html(gp.get("rules_md"))}</div>
        <h3 class="sub-h">数值框架</h3>
        <div class="prose">{md2html(gp.get("numbers_md"))}</div>
        <h3 class="sub-h">怎么验证可复现</h3>
        <div class="prose">{md2html(gp.get("validation_md"))}</div>
      </section>
      <section class="sec" id="sec-3">
        <h2 class="sec-h2"><b>03</b>来源</h2>
        <ol class="sources">
{src_items}
        </ol>
      </section>
      <div class="entry-foot">
        <span>{SITE_NAME} · 自动生成于 {generated}（北京时间） · 模型 {esc(meta.get("model", ""))}</span>
        <span>内容由自动管线基于上列公开来源生成；引自来源的数字请在原文中核对。</span>
      </div>
    </article>
    <aside class="entry-side">
      <section class="side-card">
        <h2 class="side-h">本期数据</h2>
        <div class="bars">
{bars_html}
        </div>
      </section>
      <nav class="side-card side-nav" aria-label="本页目录">
        <h2 class="side-h">本页目录</h2>
        <a href="#sec-1">01 今日拆解</a>
        <a href="#sec-2">02 今日可复现玩法</a>
        <a href="#sec-3">03 来源</a>
      </nav>
{peers_html}    </aside>
  </div>
</main>

{footer_html(base)}"""
    return page_shell(f'{e.get("title")} · {SITE_NAME}', desc, body, base)


def _entry_payload(e):
    sources = e.get("sources") or []
    n = len(sources)
    gp = e.get("gameplay") or {}
    fields = ("core_loop", "rules_md", "numbers_md", "validation_md")
    mds = [e.get("teardown_md", "")] + [gp.get(k, "") for k in fields]
    all_md = "\n".join(mds)
    cites = len(CITE_RE.findall(all_md))
    strip_ws = lambda s: len(re.sub(r"\s+", "", s or ""))
    table_re = re.compile(r"^\s*\|.*\|\s*$", re.M)
    return {
        "date": e.get("date", ""),
        "no": e.get("_no", ""),
        "game": e.get("game", ""),
        "point_type": e.get("point_type", ""),
        "point_name": e.get("point_name", ""),
        "title": e.get("title", ""),
        "subtitle": e.get("subtitle", ""),
        "teardown_html": apply_cites(md2html(e.get("teardown_md")), n, link=False),
        "gameplay": {
            "name": gp.get("name", ""),
            "one_liner": gp.get("one_liner", ""),
            "core_loop_html": apply_cites(md2html(gp.get("core_loop")), n, link=False),
            "rules_html": apply_cites(md2html(gp.get("rules_md")), n, link=False),
            "numbers_html": apply_cites(md2html(gp.get("numbers_md")), n, link=False),
            "validation_html": apply_cites(md2html(gp.get("validation_md")), n, link=False),
        },
        "sources": [{"title": s.get("title", ""), "url": s.get("url", ""),
                     "host": urlparse(s.get("url", "")).netloc} for s in sources],
        "stats": {
            "n_sources": n,
            "cites": cites,
            "teardown_chars": strip_ws(e.get("teardown_md")),
            "gameplay_chars": sum(strip_ws(gp.get(k)) for k in fields),
        },
        "flags": {
            "table": any(table_re.search(m or "") for m in mds),
            "infer": "推演" in all_md,
            "design": "设计值" in all_md,
        },
    }


def render_dex_page(payload, data_json, latest):
    body = f"""{nav_html("", f"entries/{latest}.html", active="dex")}

<main class="wrap" id="dex-app">
  <div class="tool-head"><h1>数值图鉴</h1><span class="stat">共 {len(payload)} 期 · 每天 +1</span></div>
  <p class="tool-sub">左边挑一期，右边是这一期的数据面板：引用来源、角标数、字数条，以及拆解 / 玩法 / 来源三个页签。</p>
  <div class="tool-bar">
    <input id="dex-q" type="search" placeholder="搜索：游戏、小点类型、标题…" aria-label="搜索期数">
    <select id="dex-game" aria-label="按游戏筛选"></select>
    <select id="dex-type" aria-label="按小点类型筛选"></select>
    <span class="tool-count" id="dex-count"></span>
  </div>
  <div class="dex">
    <div class="dex-list" id="dex-list" role="listbox" aria-label="期数列表"></div>
    <div class="dex-detail" aria-live="polite">
      <div class="dx-top">
        <div>
          <p class="dx-kicker" id="dx-kicker"></p>
          <h2 class="dx-title" id="dx-title"></h2>
          <p class="dx-sub" id="dx-sub"></p>
          <div class="chips" id="dx-chips"></div>
        </div>
        <a class="btn2 dx-open" id="dx-open" href="#">读完整一期 →</a>
      </div>
      <div class="bars" id="dx-bars" aria-label="本期数据"></div>
      <div class="tabs" role="tablist" aria-label="内容页签">
        <button class="tab" type="button" role="tab" aria-selected="true" aria-controls="tab-teardown">今日拆解</button>
        <button class="tab" type="button" role="tab" aria-selected="false" aria-controls="tab-gameplay">可复现玩法</button>
        <button class="tab" type="button" role="tab" aria-selected="false" aria-controls="tab-sources">来源</button>
      </div>
      <div class="tab-panel" id="tab-teardown" role="tabpanel"></div>
      <div class="tab-panel" id="tab-gameplay" role="tabpanel" hidden></div>
      <div class="tab-panel" id="tab-sources" role="tabpanel" hidden></div>
    </div>
  </div>
</main>

{footer_html("")}
<script id="app-data" type="application/json">{data_json}</script>
<script src="assets/app.js" defer></script>"""
    return page_shell("数值图鉴 · 数值日拆",
                      "数值日拆的交互图鉴：按期查看拆解数据面板、玩法与来源。", body)


def render_cards_page(data_json, latest):
    body = f"""{nav_html("", f"entries/{latest}.html", active="cards")}

<main class="wrap" id="cards-app">
  <div class="tool-head"><h1>玩法卡牌库</h1><span class="stat">每期一张 · 每天 +1</span></div>
  <p class="tool-sub">每期设计的「可复现玩法」做成卡牌：核心循环、完整规则、数值框架、验证方法。点卡面看详情，右上角可以收藏。</p>
  <div class="tool-bar">
    <input id="cards-q" type="search" placeholder="搜索：玩法名、游戏、卖点…" aria-label="搜索玩法卡">
    <span class="tool-count"><span id="cards-count"></span> · <span id="cards-saved"></span></span>
  </div>
  <div class="cards-grid" id="cards-grid"></div>
</main>

{footer_html("")}
<div class="modal" id="gmodal" role="dialog" aria-modal="true" aria-label="玩法卡详情"><div class="modal-box" id="gmodal-box"></div></div>
<script id="app-data" type="application/json">{data_json}</script>
<script src="assets/app.js" defer></script>"""
    return page_shell("玩法卡牌库 · 数值日拆",
                      "数值日拆的玩法卡牌库：每期一个可复现玩法的规则、数值与验证方法。", body)


def render_site():
    entries = []
    for p in sorted(ENTRIES.glob("*.json")):
        try:
            entries.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception as ex:
            log(f"[warn] 跳过 {p.name}：{ex}")
    entries.sort(key=lambda e: e.get("date", ""), reverse=True)
    asc = sorted(entries, key=lambda e: e.get("date", ""))
    for i, e in enumerate(asc):
        e["_no"] = f"{i + 1:03d}"
    latest = entries[0]["date"] if entries else ""
    ENTRY_PAGES.mkdir(parents=True, exist_ok=True)
    payload = [_entry_payload(e) for e in entries]
    payload_by_date = {x["date"]: x for x in payload}
    max_stats = {}
    for k in ("n_sources", "cites", "teardown_chars", "gameplay_chars"):
        max_stats[k] = max([(x["stats"].get(k) or 0) for x in payload] or [0])
    for e in entries:
        peers = [x for x in entries if x.get("game") == e.get("game") and x.get("date") != e.get("date")]
        (ENTRY_PAGES / f"{e['date']}.html").write_text(
            render_entry_page(e, latest, payload_by_date.get(e.get("date")), peers, max_stats), encoding="utf-8")
    (ROOT / "index.html").write_text(render_index_page(entries), encoding="utf-8")
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    (ROOT / "dex.html").write_text(render_dex_page(payload, data_json, latest), encoding="utf-8")
    (ROOT / "cards.html").write_text(render_cards_page(data_json, latest), encoding="utf-8")
    log(f"[site] index.html + {len(entries)} 篇条目页 + dex.html + cards.html 已渲染")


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
