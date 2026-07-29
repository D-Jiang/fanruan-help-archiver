# -*- coding: utf-8 -*-
"""阶段 2：离线 HTML 单页站（SPA）+ ZIP。

产出目录结构：
  site/index.html                         ← 常驻外壳：目录树 + 搜索 + 内容区(#view) + 拖拽手柄
  site/assets/docs/pack-<k>.js            ← 正文片段分片包（每 DOCS_PER_PACK 篇一个，__PACK__[did] 定位）
  site/assets/{img,gif,poster,files}/...  +  site/assets/search-index.js
片段注入根目录文档，故片段内素材用 assets/、内链用 #doc-<id>（SPA 路由）。

外壳的 CSS/JS 是真前端资产 scripts/assets/site.{css,js}（构建时内联进 index.html）；改样式/交互直接改那两个文件。
"""
import json, re, shutil, html as htmllib
from pathlib import Path
from urllib.parse import urljoin, urlparse

from common import dir_size, release_dir, write_build_info, prune_releases, load_articles
from toc import flatten_articles, all_dids

DOCS_PER_PACK = 50      # 正文片段分片打包：每个 pack 合并多少篇（减少文件数；点一篇载整个 pack）

# 外壳的前端资产（构建时内联进 index.html）；改样式/交互改这两个文件即可，Python 侧不用动。
# **惰性读取**：不在 import 期读盘——否则少了 assets/ 连 --fetch-toc、--scrape 这些
# 根本不碰模板的命令都会在启动时崩（且是裸 pathlib 堆栈）。只有真要建站时才读，并报人话。
_ASSETS = Path(__file__).resolve().parent / "assets"

def asset(name):
    p = _ASSETS / name
    if not p.exists():
        raise SystemExit(f"[html] 缺少前端资产 {p} —— 构建 HTML 站需要 scripts/assets/ 下的 "
                         f"site.css/site.js/pdf.css。若是拷贝脚本到别处运行，请把整个 scripts/ 目录（含 assets/）一起拷。")
    return p.read_text(encoding="utf-8")

def build_tree_data(nodes):
    # 目录树「数据」（供前端懒渲染，上千节点不一次性进 DOM）：
    #   category -> {t,c:[...]}；article -> {t,d:did}；separator -> {t,s:1}
    out = []
    for n in nodes:
        typ = n["type"]
        if typ == "article":
            out.append({"t": n["title"], "d": str(n["did"])})
        elif typ == "separator":
            out.append({"t": n["title"], "s": 1})
        else:
            out.append({"t": n["title"], "c": build_tree_data(n.get("children", []))})
    return out

# 分词（构建端 Python 与查询端 JS 必须一致）：ASCII 整词 + CJK 二元（bigram）；单 CJK 字也入索引。
def search_tokens(text):
    text = text.lower()
    toks = set()
    for m in re.finditer(r"[a-z0-9]+", text):
        toks.add(m.group(0))
    for m in re.finditer(r"[一-鿿]+", text):
        run = m.group(0)
        if len(run) == 1:
            toks.add(run)
        else:
            for j in range(len(run) - 1):
                toks.add(run[j:j + 2])
    return toks

def build_search_index(entries):
    """倒排索引（标题/正文分开）+ CJK 二元分词：查询为索引命中（O(查询)）而非全表线性扫，扛上千篇。
    结构：window.__SIDX__ = {D:[[did,title],…], T:{token:[docIdx,…]}, B:{token:[docIdx,…]}}（docIdx 升序）。
    entries: [(did, title, body_text), …]——正文纯文本由调用方在生成片段时一并取，避免二次解析 HTML。"""
    D, T, B = [], {}, {}
    for idx, (did, title, body) in enumerate(entries):
        D.append([str(did), title])
        for tok in search_tokens(title):
            T.setdefault(tok, []).append(idx)
        for tok in search_tokens(body):
            B.setdefault(tok, []).append(idx)
    payload = {"D": D, "T": T, "B": B}
    return "window.__SIDX__=" + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + ";"

def rewrite_links(soup, product, did_set):
    # 站内他篇文章链接 -> SPA 路由 #doc-<id>（点了在右侧切换正文）；他产品链接保留外链
    pat = re.compile(r"/(?:" + re.escape(product) + r"|dataagent)/doc-view-(\d+)\.html$")
    for a in soup.find_all("a", href=True):
        full = urljoin(f"https://help.fanruan.com/{product}/", a["href"].strip())
        pr = urlparse(full); m = pat.search(pr.path)
        if m and m.group(1) in did_set:
            a["href"] = "#doc-" + m.group(1)

def page_shell(cfg, tree_json, pack_json, view_html):
    # 目录树以数据形式注入 window.__TREE__，由 site.js 懒渲染（#tree 初始为空）；
    # __PACK__[did]=pack 号，供 ensureDoc 点篇时找对应 pack-<k>.js。
    return ("<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{htmllib.escape(cfg.product)} 帮助文档</title><style>{asset('site.css')}</style></head><body>"
            f"<div id=\"nav\"><h2><a href=\"#\">{htmllib.escape(cfg.product)} · 目录</a></h2>"
            "<div id=\"search-wrap\"><input id=\"search-box\" type=\"search\" "
            "placeholder=\"搜索标题 / 正文…\" autocomplete=\"off\">"
            "<div id=\"search-results\" hidden></div></div>"
            "<div id=\"tree\"></div></div>"
            "<div id=\"drag\" title=\"拖动调整目录树宽度（双击复位）\"></div>"
            f"<main id=\"view\">{view_html}</main>"
            # 内联脚本里 </（如标题含 </script>）会提前闭合 <script>，转义成 <\\/ 防注入/破页
            f"<script>window.__TREE__={tree_json.replace('</', '<\\/')};"
            f"window.__PACK__={pack_json.replace('</', '<\\/')};</script>"
            f"<script>{asset('site.js')}</script></body></html>")


def article_main(cfg, rec, did_set):
    """生成一篇文章的正文 HTML 片段（注入根目录 index.html 的 #view，故素材用 assets/、内链用 #doc-）。
    返回 (片段 HTML, 正文纯文本)——正文在改写前取，供搜索索引复用，避免二次解析。"""
    from bs4 import BeautifulSoup
    c = BeautifulSoup(rec["html"], "html.parser")
    body_text = re.sub(r"\s+", " ", c.get_text(" ", strip=True))   # 改写前的干净正文（用于搜索）
    for im in c.select("img.art-img"):
        im["src"] = "assets/" + im["data-img"]
        im["loading"] = "lazy"; im["decoding"] = "async"
        for a in ("data-img", "data-jpg"):
            if im.has_attr(a):
                del im[a]
        im["class"] = "art-img"          # 保留 class：供 site.css 画框、site.js lightbox 定位（PDF 另读原始 html，不受影响）
    for fig in c.select("figure.art-gif"):           # 静帧封面 + 「播放/停止」按钮，点击才加载 GIF
        gif = "assets/" + fig["data-gif"]; poster = "assets/" + fig["data-poster"]
        fig.clear()
        fig["class"] = "vplay"; fig["data-gif"] = gif
        if fig.has_attr("data-poster"):
            del fig["data-poster"]
        img = c.new_tag("img"); img["class"] = "vposter"; img["src"] = poster
        img["loading"] = "lazy"; img["decoding"] = "async"; img["alt"] = "动图静帧"
        btn = c.new_tag("button"); btn["type"] = "button"; btn["class"] = "vplay-btn"
        btn.string = "🔍 放大看动图"        # 点动图=打开放大层看动画（site.js），不再内联播放
        fig.append(img); fig.append(btn)
    rewrite_links(c, cfg.product, did_set)
    for a in c.select("a[data-attach-local]"):        # 小附件 -> 本地副本，可离线下载
        a["href"] = "assets/" + a["data-attach-local"]; a["download"] = ""
        del a["data-attach-local"]
        if a.has_attr("data-attach-url"):
            del a["data-attach-url"]
    for a in c.select("a[data-attach-url]"):          # 大附件（未下本地）-> 官方在线直链
        a["href"] = a["data-attach-url"]
        a["target"] = "_blank"; a["rel"] = "noopener"
        del a["data-attach-url"]
    return f'<h1>{htmllib.escape(rec["title"])}</h1>{c}', body_text


def build_landing(cfg, toc, present):
    intro = (f'<h1>{htmllib.escape(cfg.product)} 帮助文档（离线合集）</h1>'
             f'<p class="lead">共 {len(present)} 篇。左侧目录树常驻、可展开折叠（点篇名即在此处切换正文）；'
             f'顶部搜索框可搜<strong>标题与正文</strong>（标题匹配优先，其次正文）；'
             f'正文动图<strong>点击播放、再次点击停止并释放</strong>；目录树右缘可拖拽调宽。</p>')
    if len(present) <= 200:                       # 篇目不多时给出全部清单；大产品上千篇则不堆 DOM
        arts = flatten_articles(toc)
        items = "".join(f'<li><a href="#doc-{d}">{htmllib.escape(t)}</a></li>'
                        for d, t in arts if d in present)
        return intro + f'<ul class="alist">{items}</ul>'
    return intro + '<p class="lead">文章较多，请用左侧目录树或顶部搜索浏览。</p>'


def stage_html(cfg):
    toc = json.loads(Path(cfg.toc).read_text(encoding="utf-8"))
    records = load_articles(cfg)
    did_set = all_dids(toc)
    site = cfg.site                                   # 覆盖式：只留最新一份可浏览站点（留底看 releases/）
    if site.exists():
        shutil.rmtree(site)
    (site / "assets" / "docs").mkdir(parents=True, exist_ok=True)
    for sub in ("img", "gif", "poster"):              # 不再有 video（已去掉 gif→mp4）
        src = cfg.opt / sub
        if src.exists():
            shutil.copytree(src, site / "assets" / sub, dirs_exist_ok=True)
    if cfg.files.exists():                            # 附件/示例数据，随站点带走
        shutil.copytree(cfg.files, site / "assets" / "files", dirs_exist_ok=True)

    # SPA：index.html 是常驻外壳；正文片段**分片打包**——不再一篇一文件（上千个 doc-*.js），
    # 按 toc 顺序每 DOCS_PER_PACK 篇合并成一个 pack-<k>.js。__PACK__[did]=k 告诉前端某篇在哪个 pack；
    # 点篇时只载该 pack（含相邻几十篇、缓存进 __DOCS），仍只把点开那篇渲染进 #view。
    present = {r["did"] for r in records}
    entries, pack_map, packs = [], {}, {}
    for i, rec in enumerate(records):
        did = str(rec["did"])
        frag, body_text = article_main(cfg, rec, did_set)   # 一次解析，正文纯文本一并取
        pk = i // DOCS_PER_PACK
        pack_map[did] = pk
        packs.setdefault(pk, []).append("window.__DOCS[" + json.dumps(did) + "]="
                                        + json.dumps(frag, ensure_ascii=False) + ";")
        entries.append((did, rec["title"], body_text))
    psizes = []
    for pk, snips in packs.items():
        fp = site / "assets" / "docs" / f"pack-{pk}.js"
        fp.write_text("window.__DOCS=window.__DOCS||{};" + "".join(snips), encoding="utf-8")
        psizes.append(fp.stat().st_size)

    tree_json = json.dumps(build_tree_data(toc), ensure_ascii=False, separators=(",", ":"))
    pack_json = json.dumps(pack_map, ensure_ascii=False, separators=(",", ":"))
    (site / "index.html").write_text(
        page_shell(cfg, tree_json, pack_json, build_landing(cfg, toc, present)), encoding="utf-8")
    (site / "assets" / "search-index.js").write_text(build_search_index(entries), encoding="utf-8")  # 倒排索引

    rel = release_dir(cfg)
    # zip 名带上 label（时间戳或 --label）——拷出 releases/ 后文件名仍自描述、不同构建不撞名
    zip_path = shutil.make_archive(str(rel / f"{cfg.product}_{cfg.label}"), "zip", str(site))
    idx_kb = (site / "index.html").stat().st_size / 1024
    avg_kb = (sum(psizes) / len(psizes) / 1024) if psizes else 0
    sidx_kb = (site / "assets" / "search-index.js").stat().st_size / 1024
    write_build_info(cfg, articles=len(records), html={
        "packs": len(packs), "zip": Path(zip_path).name,
        "site_mb": round(dir_size(site) / 1048576, 1),
        "zip_mb": round(Path(zip_path).stat().st_size / 1048576, 1),
        "search_index_kb": round(sidx_kb),
        "gif": {"fps": getattr(cfg, "gif_fps", 10), "width": getattr(cfg, "gif_width", 1000),
                "colors": getattr(cfg, "gif_colors", 128)}})
    print(f"[html] SPA：index 外壳 {idx_kb:.0f}KB（含目录树+分片映射）+ {len(records)} 篇 → {len(packs)} 个 pack"
          f"(assets/docs/，均 {avg_kb:.0f}KB) + 倒排搜索索引 {sidx_kb:.0f}KB -> {site}")
    print(f"[html] 打包 -> {zip_path}")
    # 体积守卫：片段本该只是文本（素材一律外链）。某个 pack >8MB 几乎必然是误把素材 base64 内嵌了，
    # 那正是 build-rules 的禁止项（单文件 base64 版实测会卡死弱机）。这是验收标准之一，别删。
    big = [pk for pk, s in zip(packs, psizes) if s > 8 * 1048576]
    if big:
        print(f"  ⚠ 这些 pack >8MB，检查是否误内嵌了 base64（应外链）: {big}")
    prune_releases(cfg)
