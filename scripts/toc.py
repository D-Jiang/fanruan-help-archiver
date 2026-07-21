# -*- coding: utf-8 -*-
"""目录树：取 jstree、转 toc、扁平化文章列表。

真实端点在**站点根** /core/data/jstree_<product>.json（不是 /<product>/core/…；后者返回空/404，
这正是过去误以为"必须浏览器"的原因）。普通 requests 直接返回完整 JSON，无需 cookie/浏览器。
"""
import json, re
from pathlib import Path

from common import UA

def jstree_to_toc(raw):
    """原始 jstree JSON -> 嵌套 toc（排序/层级/article|category|separator）。与 build_toc.py 同一套转换。"""
    roots = raw if isinstance(raw, list) else raw.get("children", [])
    counter = [0]
    def clean(t):
        return re.sub(r"<[^>]+>", "", t or "").strip()
    def ntype(href, title):
        if href:
            return "article"
        if re.match(r"^[\s—\-]+", title):     # ————xxx———— 这类分隔
            return "separator"
        return "category"
    def walk(nodes, level):
        out = []
        for n in nodes:
            title = clean(n.get("text")); href = n.get("href") or None
            did = str(n["did"]) if n.get("did") not in (None, "") else None
            node = {"order": counter[0], "title": title, "level": level,
                    "did": did, "href": href, "type": ntype(href, title)}
            counter[0] += 1
            kids = walk(n.get("children") or [], level + 1)
            if kids:
                node["children"] = kids
            out.append(node)
        return out
    return walk(roots, 1)

def fetch_toc(cfg):
    """直接用 requests 取目录树 —— 真实端点在**站点根** /core/data/jstree_<product>.json
    （不是 /<product>/core/...；后者返回空/404，这正是过去误以为"必须浏览器"的原因）。
    该端点对普通 requests 直接返回完整 JSON，无需 cookie/浏览器。"""
    import requests
    url = f"https://help.fanruan.com/core/data/jstree_{cfg.product}.json"
    r = requests.get(url, headers={"User-Agent": UA}, timeout=40)
    body = (r.content or b"").decode("utf-8", "ignore").strip()
    if not body or body[:1] not in "[{":
        raise SystemExit(f"[toc] 取树失败：{url} 返回非 JSON（status={r.status_code}, len={len(body)}）。"
                         f"确认 --product slug 是否正确（如 finebi 7.X=finebi、6.X=finebi6.X）。")
    toc = jstree_to_toc(json.loads(body))
    Path(cfg.toc).write_text(json.dumps(toc, ensure_ascii=False, indent=2), encoding="utf-8")
    arts = flatten_articles(toc)
    print(f"[toc] {url} -> {cfg.toc}（{len(arts)} 篇文章）")
    return toc

def flatten_articles(nodes, out=None):
    if out is None:
        out = []
    for n in nodes:
        if n.get("type") == "article" and n.get("did"):
            out.append((str(n["did"]), n["title"]))
        flatten_articles(n.get("children", []), out)
    return out

def all_dids(nodes, s=None):
    if s is None:
        s = set()
    for n in nodes:
        if n.get("did"):
            s.add(str(n["did"]))
        all_dids(n.get("children", []), s)
    return s
