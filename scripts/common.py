# -*- coding: utf-8 -*-
"""跨模块公用：工具探测（ffmpeg/Edge）、原子写、输出目录布局与留底轮转。

输出目录布局（每产品独立命名空间，换产品不会互相覆盖）：

  <base-dir>/<product>/          ← 一个 --base-dir 可放多个产品
  ├── cache/                     ← 抓取缓存：可复用、别手动动
  │   ├── toc.json  articles.json  failures.json
  │   ├── raw/                   原始素材（换 GIF 压缩比率要用）
  │   ├── opt/                   优化后素材 img|gif|poster|pdfimg
  │   ├── files/                 附件/示例数据
  │   └── pdf-pages/             单篇 PDF（续跑复用）
  ├── site/                      ← 最近一次 --html 的可浏览站点（覆盖式；丢了从 zip 解开即可）
  └── releases/<label>/          ← 每次构建的交付留底
      ├── <product>.zip  <product>_合集[_卷N].pdf
      └── build-info.json        构建参数/时间/篇数 —— 回答"这是哪次建的"

为什么每产品要独立一层：曾真实踩过——同一个扁平目录里先建 finedatalink、再建 finebi6.X，
articles.json/toc.json/site/ 全被静默覆盖，只有按产品命名的 zip 幸存下来，造成"两个包都在"
的假象，实则前者的数据已经没了。有了这一层，两个产品在结构上就不可能互相覆盖。
site/ 与 zip 是同一份内容（finebi6.X 实测 1.1G + 991M），故 site 只留最新一份、不进 releases。
"""
import json, os, re, shutil, time
from pathlib import Path

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"

# 自动时间戳留底（含同秒去重后缀 -2/-3…）；--label 命名的不长这样，永不自动清理
AUTO_LABEL = re.compile(r"\d{8}-\d{6}(-\d+)?")

# ---------------- 工具探测 ----------------

def detect(candidates, override=None):
    if override:
        return override
    for c in candidates:
        p = shutil.which(c) if os.sep not in c else (c if os.path.exists(c) else None)
        if p:
            return p
    return None

def find_edge(override=None):
    cands = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        "msedge", "chrome", "chromium", "google-chrome",
    ]
    return detect(cands, override)

# ---------------- 原子写 ----------------

def write_json_atomic(path, obj):
    """原子写：先写 .tmp 再 replace，进程被打断也不会留下半截损坏的 JSON。"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)

# ---------------- 输出目录布局 / 留底 ----------------

def dir_size(p):
    return sum(f.stat().st_size for f in Path(p).rglob("*") if f.is_file())

def load_articles(cfg):
    """读 articles.json；没有就报人话（而不是裸 FileNotFoundError 堆栈）。
    --html/--pdf 都依赖抓取产物，忘了先 --scrape 是最常见的误用。"""
    if not cfg.articles.exists():
        raise SystemExit(f"[build] 找不到 {cfg.articles} —— 请先抓取：\n"
                         f"  python scripts/archive.py --product {cfg.product} "
                         f"--base-dir <工作目录> --scrape")
    return json.loads(cfg.articles.read_text(encoding="utf-8"))

def release_dir(cfg):
    """本次构建的留底目录。label 在 main() 里**每次调用只算一次**，所以同一条命令里
    --html 与 --pdf 会落进同一个留底；分两次跑则各自成一份（要合并就显式传同一个 --label）。"""
    d = cfg.releases / cfg.label
    d.mkdir(parents=True, exist_ok=True)
    return d

def write_build_info(cfg, **kw):
    """构建留痕：同一留底里各阶段增量合并（--html 写 html 段、--pdf 写 pdf 段，互不覆盖）。"""
    p = release_dir(cfg) / "build-info.json"
    info = {}
    if p.exists():
        try:
            info = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            info = {}
    info.update({"product": cfg.product, "label": cfg.label,
                 "built_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    info.update(kw)
    write_json_atomic(p, info)

def prune_releases(cfg):
    """按 --keep N 只保留最近 N 份**自动时间戳**留底。--label 命名的（专题包等）视为你在乎的，
    永不自动清理。删除会逐条打印名字和体积——每份留底可达数 GB，不静默删。"""
    keep = int(getattr(cfg, "keep", 0) or 0)
    if keep <= 0 or not cfg.releases.exists():
        return
    auto = sorted(d for d in cfg.releases.iterdir() if d.is_dir() and AUTO_LABEL.fullmatch(d.name))
    for d in auto[:-keep]:
        mb = dir_size(d) / 1048576
        shutil.rmtree(d, ignore_errors=True)
        print(f"  · 清理旧留底 {d.name}（{mb:.0f}MB）—— --keep {keep}", flush=True)
