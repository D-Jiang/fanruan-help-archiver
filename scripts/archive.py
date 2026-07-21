# -*- coding: utf-8 -*-
"""
帆软帮助平台文档离线化端到端构建器（离线 HTML 单页站 SPA + 合集 PDF）——CLI 入口。

用法：
  python archive.py --product dora --base-dir D:\\out --all
  分步： --fetch-toc | --scrape | --html | --pdf （可组合；--all = scrape+html+pdf）
  取树纯 requests、无需浏览器；--scrape 时 toc 缺失会自动取。
  产物落在 <base-dir>/<product>/：cache/（缓存）+ site/（可浏览站点）+ releases/<label>/（交付留底）。
  --refresh 增量跟上官方更新；--label 给留底命名；--keep N 只留最近 N 份自动留底。

依赖：requests beautifulsoup4 pypdf；系统装 ffmpeg/ffprobe（PDF 还需 Edge/Chrome）。
规则细节见 references/build-rules.md，禁止项务必遵守（别 base64 单文件、别初始自动播放；动图压缩后点击播放）。

模块划分（都在 scripts/ 下，平级同目录、绝对 import，靠 `python scripts/archive.py` 直接跑）：
  common.py    工具探测 + 原子写 + 输出目录布局/留底轮转
  toc.py       取 jstree、转 toc、扁平化
  media.py     ffmpeg 压 GIF/转 webp/静帧/魔数校验 + 附件下载
  scrape.py    阶段1 抓取（断点续 / --jobs / --refresh）
  htmlsite.py  阶段2 HTML SPA + ZIP（外壳前端资产在 assets/site.css|site.js）
  pdfbook.py   阶段3 合集 PDF（打印样式在 assets/pdf.css）
  archive.py   本文件：只做 CLI 解析 + cfg 路径装配 + 按序调各 stage
"""
import argparse, sys, time
from pathlib import Path

from common import detect, find_edge
from toc import fetch_toc
from scrape import stage_scrape, stage_recompress_gif
from htmlsite import stage_html
from pdfbook import stage_pdf

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def build_cfg():
    ap = argparse.ArgumentParser()
    ap.add_argument("--product", required=True, help="产品 slug，如 dora/finebi/fineops/finereport")
    ap.add_argument("--base-dir", default=".", help="工作目录；产物落在 <base-dir>/<product>/ 下"
                                                    "（cache/ 缓存 + site/ 可浏览站点 + releases/<label>/ 交付留底）")
    ap.add_argument("--toc", default=None, help="toc.json 路径（默认 <base>/<product>/cache/toc.json）")
    ap.add_argument("--label", default=None,
                    help="本次构建的留底名（默认时间戳如 20260717-143205）。命名的留底不会被 --keep 自动清理，"
                         "适合专题包/不同 GIF 档；分两次跑 --html 和 --pdf 时传同一个 --label 可落进同一份留底")
    ap.add_argument("--keep", type=int, default=3,
                    help="只保留最近 N 份**自动时间戳**留底，多余的删掉（默认 3；0=不清理）。"
                         "--label 命名的留底永不自动清理。每份留底可达数 GB，删除会逐条打印")
    ap.add_argument("--ffmpeg", default=None); ap.add_argument("--ffprobe", default=None)
    ap.add_argument("--edge", default=None, help="Edge/Chrome 可执行路径")
    ap.add_argument("--delay", type=float, default=0.4, help="每篇抓取间隔秒（并发时为全局节流间隔）")
    ap.add_argument("--jobs", type=int, default=1, help="抓取+编码并发数（默认 1 串行；>1 提速但成倍吃内存，内存受限用 1~2）")
    ap.add_argument("--limit", type=int, default=0,
                    help="本次最多新抓 N 篇（0=不限）。抓取可断点续：被超时打断后重跑同一命令会跳过已抓篇目；"
                         "用 --limit 把全量分多次、每次都落在超时窗口内")
    ap.add_argument("--gif-fps", type=int, default=10, dest="gif_fps", help="GIF 压缩帧率（默认 10，越小越小）")
    ap.add_argument("--gif-width", type=int, default=1000, dest="gif_width", help="GIF 限宽像素（默认 1000）")
    ap.add_argument("--gif-colors", type=int, default=128, dest="gif_colors", help="GIF 调色板色数（默认 128，可 96/64 更小）")
    ap.add_argument("--recompress-gif", action="store_true", dest="recompress_gif",
                    help="已抓过后换 GIF 压缩比率：从 raw/ 原图按 --gif-* 重压 opt/gif/（不重抓），之后配 --html 重建")
    ap.add_argument("--pdf-max-mb", type=int, default=300, dest="pdf_max_mb",
                    help="PDF 合集单卷体积上限 MB，超过按顶层分类分卷（默认 300；0=不分卷出单文件。"
                         "finebi6.X 实测不分卷单文件 1.39GB，多数阅读器打不开）")
    ap.add_argument("--fetch-toc", action="store_true", dest="fetch_toc",
                    help="用 requests 直接取目录树写 toc.json（端点在站点根 /core/data/jstree_<slug>.json，无需浏览器）")
    ap.add_argument("--refresh", action="store_true",
                    help="增量更新：重取 toc + 逐篇比对原文哈希，有变化才重建记录（未变篇只花一次页面请求；"
                         "新增篇正常抓，toc 已移除的篇目随之清理）。隐含 --scrape，可配 --html/--pdf 重建产物")
    ap.add_argument("--scrape", action="store_true"); ap.add_argument("--html", action="store_true")
    ap.add_argument("--pdf", action="store_true"); ap.add_argument("--all", action="store_true")
    cfg = ap.parse_args()

    # 目录布局见 common.py 头「输出目录布局」。每产品独立一层，缓存/站点/留底三者分开。
    cfg.root = Path(cfg.base_dir).resolve()      # 用户给的工作目录，可容纳多个产品
    cfg.base = cfg.root / cfg.product            # 每产品独立命名空间（换产品不会互相覆盖）
    cfg.cache = cfg.base / "cache"               # 抓取缓存：可复用、别手动动
    cfg.opt = cfg.cache / "opt"
    cfg.raw = cfg.cache / "raw"
    cfg.files = cfg.cache / "files"
    cfg.pdfpages = cfg.cache / "pdf-pages"
    cfg.articles = cfg.cache / "articles.json"
    cfg.failures = cfg.cache / "failures.json"
    cfg.site = cfg.base / "site"                 # 最近一次构建的可浏览站点（覆盖式）
    cfg.releases = cfg.base / "releases"         # 每次构建的交付留底
    cfg.toc = cfg.toc or str(cfg.cache / "toc.json")
    cfg.cache.mkdir(parents=True, exist_ok=True)
    # 留底标签**整条命令只算一次**：--html 与 --pdf 同跑会落进同一份留底。
    # 时间戳只精确到秒，同秒内跑两次会撞名、把两次构建并进同一份留底（小产品构建不到 1 秒，
    # 实测撞得到）——撞了就加 -2/-3 后缀，保证每次调用各自成一份。
    if not cfg.label:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        cfg.label, n = stamp, 2
        while (cfg.releases / cfg.label).exists():
            cfg.label = f"{stamp}-{n}"; n += 1
    cfg.ffmpeg = detect(["ffmpeg"], cfg.ffmpeg)
    cfg.ffprobe = detect(["ffprobe"], cfg.ffprobe)
    cfg.edge = find_edge(cfg.edge)
    if cfg.all:
        cfg.scrape = cfg.html = cfg.pdf = True
    if cfg.refresh:
        cfg.scrape = True                 # 增量更新是抓取阶段的一种模式
    return cfg


def main():
    cfg = build_cfg()
    if not (cfg.fetch_toc or cfg.scrape or cfg.recompress_gif or cfg.html or cfg.pdf):
        print("指定 --fetch-toc / --scrape / --refresh / --recompress-gif / --html / --pdf / --all 之一"); sys.exit(1)
    if (cfg.scrape or cfg.pdf or cfg.recompress_gif) and not cfg.ffmpeg:
        print("找不到 ffmpeg，--ffmpeg 指定后重试"); sys.exit(1)

    # 目录树：显式 --fetch-toc、--refresh（要发现新增/移除的篇目）、或 scrape 时 toc.json 不存在则自动取
    if cfg.fetch_toc or cfg.refresh or (cfg.scrape and not Path(cfg.toc).exists()):
        fetch_toc(cfg)
    if cfg.scrape:
        stage_scrape(cfg)
    if cfg.recompress_gif:                # 换压缩比率重压（不重抓）；通常再配 --html 重建
        stage_recompress_gif(cfg)
    if cfg.html:
        stage_html(cfg)
    if cfg.pdf:
        stage_pdf(cfg)
    print("DONE")

if __name__ == "__main__":
    main()
