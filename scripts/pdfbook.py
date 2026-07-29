# -*- coding: utf-8 -*-
"""阶段 3：合集 PDF（Edge headless print-to-pdf 单篇 → pypdf 合并 + 嵌套书签 + 分卷）。

⚠⚠ 分卷未验证（2026-07-17 v2.9.0）：写完后测试环境 Edge --print-to-pdf 两篇都没出 PDF，
   分卷/书签逻辑一行没跑过。动它之前先拿 examples/dora/toc-demo-2.json 跑小样验证。
"""
import json, shutil, subprocess, html as htmllib
from pathlib import Path

from common import release_dir, write_build_info, prune_releases, load_articles
from media import image_dims
from htmlsite import asset          # 前端资产惰性读取（缺文件时报人话，且不在 import 期崩）

def stage_pdf(cfg):
    from bs4 import BeautifulSoup
    from pypdf import PdfWriter, PdfReader
    if not cfg.edge:
        print("[pdf] 找不到 Edge/Chrome，--edge 指定后重试"); return
    toc = json.loads(Path(cfg.toc).read_text(encoding="utf-8"))
    records = load_articles(cfg)
    build = cfg.pdfpages; build.mkdir(parents=True, exist_ok=True)   # 单篇 PDF 是缓存（续跑复用）
    dist = release_dir(cfg)                                          # 合集 PDF 是交付物 -> 留底目录
    pdf_css = asset("pdf.css")                                       # 惰性读，只在真建 PDF 时才要求文件在

    def fileuri(p):
        return Path(p).resolve().as_uri()

    per_pdf = {}
    for idx, rec in enumerate(records, 1):
        did = rec["did"]
        c = BeautifulSoup(rec["html"], "html.parser")
        for im in c.select("img.art-img"):
            jpg = cfg.opt / im["data-jpg"]
            im["src"] = fileuri(jpg)
            for a in ("data-img", "data-jpg", "class", "loading", "decoding"):
                if im.has_attr(a):
                    del im[a]
        for fig in c.select("figure.art-gif"):
            poster = cfg.opt / fig["data-poster"]
            note = ""
            dims = image_dims(cfg.ffprobe, poster) if cfg.ffprobe else None
            if dims and dims[0]:
                if 680 * (dims[1] / dims[0]) > 960:
                    note = '<p class="longimg-note">（长图较高，已跨页；完整图见 HTML 版）</p>'
            newfig = c.new_tag("figure"); newfig["class"] = "gifframe"
            badge = c.new_tag("span"); badge["class"] = "badge"; badge.string = "动图·静帧"
            img = c.new_tag("img"); img["src"] = fileuri(poster)
            cap = c.new_tag("figcaption")
            cap.string = "⚠ 这是从原 GIF 动图中提取的静帧，完整动画请见 HTML 版"
            newfig.append(badge); newfig.append(img); newfig.append(cap)
            fig.replace_with(newfig)
            if note:
                newfig.insert_after(BeautifulSoup(note, "html.parser"))
        for a in c.select("a[data-attach-url]"):   # 附件 -> 官方直链（PDF 里点开下载）
            a["href"] = a["data-attach-url"]
            del a["data-attach-url"]
            if a.has_attr("data-attach-local"):
                del a["data-attach-local"]
        htmlf = build / f"_pdf_{did}.html"
        htmlf.write_text(f'<!doctype html><meta charset="utf-8"><style>{pdf_css}</style>'
                         f'<h1>{htmllib.escape(rec["title"])}</h1>{c}', encoding="utf-8")
        outpdf = build / f"doc-{did}.pdf"
        if not outpdf.exists():
            subprocess.run([cfg.edge, "--headless=new", "--disable-gpu", "--no-first-run",
                            f"--user-data-dir={build / ('udd-'+did)}", "--print-to-pdf-no-header",
                            f"--print-to-pdf={outpdf}", fileuri(htmlf)], capture_output=True, timeout=180)
        if outpdf.exists():
            per_pdf[did] = outpdf
            print(f"  [{idx}/{len(records)}] doc-{did} -> pdf")
        else:
            print(f"  [{idx}] doc-{did} PDF 渲染失败")
        # 清理该篇临时物（Edge 用户目录 + 临时 HTML）——上千篇会堆上千个 udd-* 目录；保留 doc-<did>.pdf 供续跑
        shutil.rmtree(build / ("udd-" + did), ignore_errors=True)
        try:
            htmlf.unlink()
        except FileNotFoundError:
            pass

    # 合并 + 嵌套书签；超过 --pdf-max-mb 按**顶层分类**分卷（finebi6.X 实跑单体 1.39GB，多数阅读器打不开）。
    # 分卷边界只落在顶层分类之间——卷内书签树完整；单个顶层分类自身超上限则独占一卷（不往下拆）。
    #
    # ⚠⚠ 未验证（2026-07-17 v2.9.0）：写完后测试环境 Edge --print-to-pdf 两篇都没出 PDF，
    #    以下分卷/书签逻辑**一行没跑过**。动它之前先拿 examples/dora/toc-demo-2.json 跑小样验证，
    #    别当它是经过检验的代码。上游 Edge 渲染为何失败也还没查（疑似进程提前返回/需等文件落盘）。
    def avail(node):
        ids = []
        if node.get("type") == "article" and node.get("did") in per_pdf:
            ids.append(node["did"])
        for ch in node.get("children", []):
            ids += avail(ch)
        return ids

    budget = max(0, int(getattr(cfg, "pdf_max_mb", 300) or 0)) * 1048576   # 0 = 不分卷
    groups, cur_roots, cur_bytes = [], [], 0
    for root in toc:
        ids = avail(root)
        if not ids:
            continue
        sz = sum(per_pdf[d].stat().st_size for d in ids)   # 单篇 PDF 体积之和 ≈ 合并后卷体积
        if budget and cur_roots and cur_bytes + sz > budget:
            groups.append(cur_roots); cur_roots, cur_bytes = [], 0
        cur_roots.append(root); cur_bytes += sz
        if budget and sz > budget:
            print(f"  ⚠ 顶层分类「{root['title']}」自身超 {budget // 1048576}MB，独占一卷")
            groups.append(cur_roots); cur_roots, cur_bytes = [], 0
    if cur_roots:
        groups.append(cur_roots)

    multi = len(groups) > 1
    vols = []
    for vi, roots in enumerate(groups, 1):
        writer = PdfWriter(); start = {}; cur = 0        # 每卷独立 writer，峰值内存也只有一卷
        for did in (d for r in roots for d in avail(r)):  # avail 即 toc 深度优先顺序
            start[did] = cur
            rd = PdfReader(str(per_pdf[did]))
            for p in rd.pages:
                writer.add_page(p)
            cur += len(rd.pages)

        def add_bm(node, parent):
            ids = [d for d in avail(node) if d in start]
            if not ids:
                return
            if node.get("type") == "article":
                writer.add_outline_item(node["title"], start[node["did"]], parent=parent)
            else:
                bm = writer.add_outline_item(node["title"], start[ids[0]], parent=parent)
                for ch in node.get("children", []):
                    add_bm(ch, bm)
        for root in roots:
            add_bm(root, None)

        out = dist / (f"{cfg.product}_合集_卷{vi}.pdf" if multi else f"{cfg.product}_合集.pdf")
        with open(out, "wb") as f:
            writer.write(f)
        tag = f"卷{vi}/{len(groups)}: " if multi else ""
        vols.append({"file": out.name, "pages": cur, "mb": round(out.stat().st_size / 1048576, 1)})
        print(f"[pdf] {tag}{cur} 页 -> {out}  ({out.stat().st_size / 1048576:.1f}MB)")
    if multi:
        print(f"[pdf] 共 {len(groups)} 卷（单卷上限 {budget // 1048576}MB；--pdf-max-mb 0 可关分卷出单文件）")
    write_build_info(cfg, pdf={"volumes": vols, "max_mb": getattr(cfg, "pdf_max_mb", 300)})
    prune_releases(cfg)
