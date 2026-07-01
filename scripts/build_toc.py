# -*- coding: utf-8 -*-
"""
原始 jstree JSON 文件  ->  嵌套 toc.json（骨架：排序 / 层级 / article|category|separator）。

正常取树直接用 `archive.py --fetch-toc`（纯 requests 从**站点根** /core/data/jstree_<slug>.json 取，
无需浏览器；同一套转换逻辑已内置为 archive.py 的 jstree_to_toc）。本脚本是**退路/独立用**——
手上已有一份原始 jstree JSON 文件时转换。形如：
  [{"text":"更新动态","children":[
      {"text":"更新日志索引","did":"53","href":"doc-view-53.html","leaf":true,"children":[]}, ...]}, ...]

用法:
  python build_toc.py raw_tree.json toc.json
"""
import json, re, sys


def clean(t):
    return re.sub(r"<[^>]+>", "", t or "").strip()


def node_type(href, title):
    if href:
        return "article"
    if re.match(r"^[\s—\-]+", title):   # ————xxx———— 这类分隔
        return "separator"
    return "category"


def main():
    if len(sys.argv) < 3:
        print("用法: python build_toc.py <raw_tree.json> <toc.json>")
        sys.exit(1)
    raw = json.loads(open(sys.argv[1], encoding="utf-8").read())
    # 顶层可能是数组，也可能是 {children:[...]}
    roots = raw if isinstance(raw, list) else raw.get("children", [])

    counter = [0]

    def walk(nodes, level):
        out = []
        for n in nodes:
            title = clean(n.get("text"))
            href = n.get("href") or None
            did = str(n["did"]) if n.get("did") not in (None, "") else None
            node = {
                "order": counter[0],
                "title": title,
                "level": level,
                "did": did,
                "href": href,
                "type": node_type(href, title),
            }
            counter[0] += 1
            kids = walk(n.get("children") or [], level + 1)
            if kids:
                node["children"] = kids
            out.append(node)
        return out

    tree = walk(roots, 1)

    def count(nodes, t):
        c = 0
        for n in nodes:
            if n["type"] == t:
                c += 1
            c += count(n.get("children", []), t)
        return c

    json.dump(tree, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"nodes={counter[0]}  articles={count(tree,'article')}  -> {sys.argv[2]}")


if __name__ == "__main__":
    main()
