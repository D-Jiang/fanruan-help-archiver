# -*- coding: utf-8 -*-
"""
帆软帮助平台文档离线化端到端构建器（离线 HTML 单页站 SPA + 合集 PDF）。

用法：
  python archive.py --product dora --base-dir D:\\out --all
  分步： --fetch-toc | --scrape | --html | --pdf （可组合；--all = scrape+html+pdf）
  取树纯 requests、无需浏览器；--scrape 时 toc 缺失会自动取。
  产物落在 <base-dir>/<product>/：cache/（缓存）+ site/（可浏览站点）+ releases/<label>/（交付留底）。
  --refresh 增量跟上官方更新；--label 给留底命名；--keep N 只留最近 N 份自动留底。

依赖：requests beautifulsoup4 pypdf；系统装 ffmpeg/ffprobe（PDF 还需 Edge/Chrome）。
规则细节见 references/build-rules.md，禁止项务必遵守（别 base64 单文件、别初始自动播放；动图压缩后点击播放）。
HTML 为 SPA：index.html 常驻外壳（目录树懒渲染 + 倒排搜索）；正文分片打包成 assets/docs/pack-<k>.js，
点篇载对应 pack、注入 #view，每次只渲染一篇媒体。GIF 两遍法压缩；--jobs N 可并发（成倍吃内存）。
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, time, html as htmllib
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ---------------- 配置 / 工具探测 ----------------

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

# ---------------- 输出目录布局 ----------------
#
# <base-dir>/<product>/          ← 每产品一个独立命名空间（一个 --base-dir 可放多个产品）
# ├── cache/                     ← 抓取缓存：可复用、别手动动
# │   ├── toc.json  articles.json  failures.json
# │   ├── raw/                   原始素材（换 GIF 压缩比率要用）
# │   ├── opt/                   优化后素材 img|gif|poster|pdfimg
# │   ├── files/                 附件/示例数据
# │   └── pdf-pages/             单篇 PDF（续跑复用）
# ├── site/                      ← 最近一次 --html 的可浏览站点（覆盖式；丢了从 zip 解开即可）
# └── releases/<label>/          ← 每次构建的交付留底
#     ├── <product>.zip  <product>_合集[_卷N].pdf
#     └── build-info.json        构建参数/时间/篇数 —— 回答"这是哪次建的"
#
# 为什么每产品要独立一层：曾真实踩过——同一个扁平目录里先建 finedatalink、再建 finebi6.X，
# articles.json/toc.json/site/ 全被静默覆盖，只有按产品命名的 zip 幸存下来，造成"两个包都在"
# 的假象，实则前者的数据已经没了。有了这一层，两个产品在结构上就不可能互相覆盖。
# site/ 与 zip 是同一份内容（finebi6.X 实测 1.1G + 991M），故 site 只留最新一份、不进 releases。

# 自动时间戳留底（含同秒去重后缀 -2/-3…）；--label 命名的不长这样，永不自动清理
AUTO_LABEL = re.compile(r"\d{8}-\d{6}(-\d+)?")

def dir_size(p):
    return sum(f.stat().st_size for f in Path(p).rglob("*") if f.is_file())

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

# ---------------- toc 工具 ----------------

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
DOCS_PER_PACK = 50      # 正文片段分片打包：每个 pack 合并多少篇（减少文件数；点一篇载整个 pack）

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

# ---------------- 媒体优化 ----------------

def run_media(cmd, out_path, timeout=180):
    out_path = Path(out_path)
    if out_path.exists() and out_path.stat().st_size > 0:
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:                                          # 加超时：损坏/异常素材曾能让 ffmpeg 挂住、整个构建卡死
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"ffmpeg 超时（>{timeout}s）")
    if r.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
        # 取 stderr **尾部**——ffmpeg 头部是几百字节的版本 banner，真正的报错在最后
        raise RuntimeError((r.stderr or r.stdout or b"")[-600:].decode("utf-8", "ignore"))

def gif_scale(cfg):
    fps = getattr(cfg, "gif_fps", 10); gw = getattr(cfg, "gif_width", 1000)
    return f"fps={fps},scale='min({gw},iw)':-1:flags=lanczos"

def compress_gif(cfg, raw, optgif):
    """两遍 ffmpeg 压 GIF：先生成调色板（帧只缓冲一遍、产物是张小 PNG），再套用（逐帧流式、内存很低）。
    刻意不用单次 `split[s0][s1]`——那会把每帧缓冲两遍（palettegen + paletteuse），大 GIF 上峰值内存翻倍，
    在内存受限（如 1.5GB agent）里会 OOM。两遍法把峰值砍到约一半，且 ffmpeg 是子进程、帧不进 Python 内存。"""
    optgif = Path(optgif)
    if optgif.exists() and optgif.stat().st_size > 0:
        return                                     # 已压过，跳过（断点续）
    gc = getattr(cfg, "gif_colors", 128); scale = gif_scale(cfg)
    pal = optgif.with_name(optgif.stem + ".pal.png")
    try:
        pal.unlink()                               # 删旧调色板，确保按当前参数重算
    except FileNotFoundError:
        pass
    try:
        run_media([cfg.ffmpeg, "-y", "-i", str(raw), "-vf",
                   f"{scale},palettegen=max_colors={gc}:stats_mode=diff", str(pal)], pal)
        run_media([cfg.ffmpeg, "-y", "-i", str(raw), "-i", str(pal), "-lavfi",
                   f"[0:v]{scale}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5",
                   "-loop", "0", str(optgif)], optgif)
    finally:
        try:
            pal.unlink()
        except FileNotFoundError:
            pass

def sniff_image(head):
    """魔数判断是否为常见图片（png/gif/jpg/webp/bmp/tiff）。官方文章里存在死图链接，
    服务器对其返回 404/『域名已弃用』的 HTML 页——不校验就会把错误页存成 .png 再喂给
    ffmpeg 失败（finebi6.X 实跑 21 例即此因）。head 传文件/响应前 16 字节即可。"""
    return (head.startswith(b"\x89PNG") or head.startswith(b"GIF8") or head.startswith(b"\xff\xd8")
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
            or head.startswith(b"BM") or head[:4] in (b"II*\x00", b"MM\x00*"))

def image_dims(ffprobe, path):
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height", "-of", "json", str(path)],
                       capture_output=True)
    try:
        st = json.loads(r.stdout.decode("utf-8", "ignore"))["streams"][0]
        return int(st["width"]), int(st["height"])
    except Exception:
        return None

# ---------------- 附件 / 示例数据 ----------------

# 正文里带这些后缀的下载链接视为"附件/示例数据"（xlsx 示例数据、模板、压缩包等）
ATT_EXT = re.compile(r"\.(xlsx?|csv|zip|rar|7z|fbi|cpt|frm|fvw|frd|pptx?|docx?|txt|json|sql|fine|dat|tar|gz)(\?|$)", re.I)

# 附件本地化体积上限（写死）：≤ 此值才下到本地随包带走（如示例数据 xlsx/csv）；
# 超过的（大模板、安装包、压缩包等）不下载、只保留官方在线直链，避免成品体积膨胀。
ATTACH_LOCAL_MAX = 2 * 1024 * 1024   # 2 MB

def direct_download_url(full_url):
    """帆软附件链接形如 .../doc-download-/<product>/uploads/file/...，该端点需登录；
    真实文件在去掉 doc-download- 前缀的直链（免登录可下）。"""
    m = re.search(r"doc-download-(/.*)$", full_url)
    return "https://help.fanruan.com" + m.group(1) if m else full_url

def download_capped(sess, url, dest, max_bytes, headers=None):
    """下载到 dest，但**绝不**落地超过 max_bytes 的文件（边读边判，超限即放弃）。
    返回 (saved, error)：saved=True 已存本地；saved=False & error=None 表示超阈值、按直链处理；
    error!=None 表示真失败。"""
    try:
        with sess.get(url, timeout=120, headers=headers or {}, stream=True) as r:
            r.raise_for_status()
            cl = r.headers.get("Content-Length")
            if cl and cl.isdigit() and int(cl) > max_bytes:
                return False, None                       # 服务端已报超阈值，直接放弃，不拉 body
            buf = bytearray()
            for chunk in r.iter_content(65536):
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    return False, None                   # 边读边超阈值，放弃
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(bytes(buf))
        return True, None
    except Exception as e:
        return False, str(e)

# ---------------- 阶段 1：抓取 + 优化 ----------------

def write_json_atomic(path, obj):
    """原子写：先写 .tmp 再 replace，进程被打断也不会留下半截损坏的 JSON。"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)

def scrape_article(cfg, sess, site, did, title, old=None):
    """抓一篇：返回 (record 或 None, failures[])。fetch/parse 失败返回 None（下次重跑会再试）；
    单张图/附件失败只记 failures、不影响整篇。素材已存在则复用（run_media/raw 都按存在跳过）。
    传 old（该篇上次的 record，--refresh 时）：抓到原文后先比 src_hash，没变**原样返回 old**
    （调用方按 `rec is old` 识别未变），变了才走完整处理重建记录。"""
    from bs4 import BeautifulSoup
    fails = []
    url = f"{site}doc-view-{did}.html"
    try:
        html = sess.get(url, timeout=40).content.decode("utf-8", "ignore")
    except Exception as e:
        return None, [{"did": did, "stage": "fetch", "error": str(e)}]
    soup = BeautifulSoup(html, "html.parser")
    title = soup.find("h1").get_text(strip=True) if soup.find("h1") else title
    content = soup.select_one("div.content_1.wordcut") or soup.select_one(".content_1")
    if content is None:
        return None, [{"did": did, "stage": "parse", "error": "no content_1"}]
    for s in content.find_all(["script", "style"]):
        s.decompose()
    # 原文指纹：标题 + 空白归一化后的正文源码（在任何改写之前取，两次抓取间稳定）
    src_hash = hashlib.sha1((title + "\x00" + re.sub(r"\s+", " ", str(content)))
                            .encode("utf-8")).hexdigest()[:16]
    if old is not None and old.get("src_hash") == src_hash:
        return old, fails                                  # 原文没变：整篇跳过（媒体/附件不再看）

    for im_i, im in enumerate(list(content.find_all("img"))):
        real = im.get("data-original") or im.get("src")
        if not real or ((not im.get("data-original")) and real.endswith("lod.png")):
            if not im.get("data-original"):
                im.decompose(); continue
            real = im["data-original"]
        iurl = urljoin(url, real)
        fname = os.path.basename(urlparse(iurl).path) or f"img-{did}-{im_i}"
        stem = os.path.splitext(fname)[0]
        raw = cfg.raw / f"doc-{did}" / fname
        cached = raw.exists() and raw.stat().st_size > 0
        if cached:
            with raw.open("rb") as fh:               # 只读 16 字节验魔数，大图不整读
                cached = sniff_image(fh.read(16))
            if not cached:
                raw.unlink()                          # 旧版本存进来的 HTML 错误页假图，清掉重下
        if not cached:
            try:
                resp = sess.get(iurl, timeout=90)
                body = resp.content
                if resp.status_code != 200 or not sniff_image(body[:16]):
                    snippet = body[:120].decode("utf-8", "ignore").strip()
                    raise RuntimeError(f"非图片响应（HTTP {resp.status_code}，多为官方死链）: {snippet!r}")
                raw.parent.mkdir(parents=True, exist_ok=True)
                raw.write_bytes(body)
            except Exception as e:
                fails.append({"did": did, "img": iurl, "error": str(e)})
                im.decompose(); continue
        if fname.lower().endswith(".gif"):
            optgif = cfg.opt / "gif" / f"doc-{did}" / f"{stem}.gif"
            poster = cfg.opt / "poster" / f"doc-{did}" / f"{stem}.png"
            try:
                # 压缩原始 GIF（降帧率/分辨率 + 限色调色板重编），仍是动图、非视频；HTML 点击播放用。
                # 默认 fps10/宽1000/128色 约为原始一半；可用 --gif-fps/--gif-width/--gif-colors 调更狠。
                compress_gif(cfg, raw, optgif)     # 两遍法，内存受限也不 OOM
                # 静帧：PDF 用静帧 + HTML 点击前的封面
                run_media([cfg.ffmpeg, "-y", "-i", str(raw), "-vf", "thumbnail",
                           "-frames:v", "1", str(poster)], poster)
            except Exception as e:
                fails.append({"did": did, "gif": fname, "error": str(e)}); im.decompose(); continue
            fig = soup.new_tag("figure"); fig["class"] = "art-gif"
            fig["data-gif"] = f"gif/doc-{did}/{stem}.gif"
            fig["data-poster"] = f"poster/doc-{did}/{stem}.png"
            im.replace_with(fig)
        else:
            webp = cfg.opt / "img" / f"doc-{did}" / f"{stem}.webp"
            jpg = cfg.opt / "pdfimg" / f"doc-{did}" / f"{stem}.jpg"
            try:
                run_media([cfg.ffmpeg, "-y", "-i", str(raw), "-vf", "scale='min(1100,iw)':-2",
                           "-c:v", "libwebp", "-quality", "72", str(webp)], webp)
                run_media([cfg.ffmpeg, "-y", "-i", str(raw), "-vf", "scale='min(1600,iw)':-2",
                           "-q:v", "5", str(jpg)], jpg)
            except Exception as e:
                fails.append({"did": did, "img": fname, "error": str(e)}); im.decompose(); continue
            for a in ("data-original", "src", "class", "width", "height"):
                if im.has_attr(a):
                    del im[a]
            im["class"] = "art-img"
            im["data-img"] = f"img/doc-{did}/{stem}.webp"
            im["data-jpg"] = f"pdfimg/doc-{did}/{stem}.jpg"

    # ---- 附件 / 示例数据：正文里带文件后缀的下载链接 ----
    # 规则（写死）：≤ ATTACH_LOCAL_MAX 才下本地随包带走（小示例数据）；超过的只留官方直链。
    # data-attach-url 总是记上（PDF 始终用直链；大附件 HTML 也用直链）；
    # data-attach-local 仅小文件才有（HTML 链本地副本，离线可下）。
    for a in content.find_all("a", href=True):
        full = urljoin(url, a["href"].strip())
        if not ATT_EXT.search(full):
            continue
        durl = direct_download_url(full)
        fname = unquote(os.path.basename(urlparse(durl).path)) or "file"
        a["data-attach-url"] = durl
        if not a.get_text(strip=True):
            a.string = fname
        dest = cfg.files / f"doc-{did}" / fname
        if dest.exists() and dest.stat().st_size > 0:        # 之前下过的小文件，复用
            a["data-attach-local"] = f"files/doc-{did}/{fname}"
            continue
        saved, err = download_capped(sess, durl, dest, ATTACH_LOCAL_MAX, headers={"Referer": url})
        if saved:
            a["data-attach-local"] = f"files/doc-{did}/{fname}"
        elif err:
            fails.append({"did": did, "attach": durl, "error": err})
        else:
            print(f"      · 大附件只留直链（>{ATTACH_LOCAL_MAX // 1048576}MB）: {fname}", flush=True)
    # 注：附件组件 .fj_list 多为 JS 动态加载，curl 通常取不到；如某产品附件只在 fj_list、
    #     正文无下载链接，需在浏览器步骤补抓其直链（见 references/fanruan-platform.md）。
    return {"did": did, "title": title, "html": str(content), "src_hash": src_hash}, fails


def stage_scrape(cfg):
    """断点续抓：每抓完一篇就原子写回 articles.json；重跑时已在 articles.json 里的篇目直接跳过
    （不再重新请求/解析），只接着抓没抓的。配合 --limit N 分批、每次都在超时窗口内完成。
    --jobs N（>1）并发抓取+编码：请求全局按 --delay 节流（礼貌），落盘/共享态加锁；
    并发会成倍吃内存（每 worker 可能跑一遍 GIF 两遍压 ~100MB），内存受限就用 1~2。"""
    import requests, threading
    from concurrent.futures import ThreadPoolExecutor
    toc = json.loads(Path(cfg.toc).read_text(encoding="utf-8"))
    articles = flatten_articles(toc)
    sess = requests.Session()
    sess.headers.update({"User-Agent": UA})
    site = f"https://help.fanruan.com/{cfg.product}/"

    art_path = cfg.articles
    done = {}                                   # 已抓的篇（断点续抓的依据）
    if art_path.exists():
        try:
            for r in json.loads(art_path.read_text(encoding="utf-8")):
                done[str(r["did"])] = r
        except Exception:
            done = {}
    limit = int(getattr(cfg, "limit", 0) or 0)  # 本次最多新抓多少篇（0=不限）
    jobs = max(1, int(getattr(cfg, "jobs", 1) or 1))
    refresh = bool(getattr(cfg, "refresh", False))

    # refresh 时已抓篇也进 todo（逐篇比原文哈希，未变只花一次页面请求）；否则只抓缺的
    todo = [(str(d), t) for d, t in articles if refresh or str(d) not in done]   # 按 toc 顺序
    capped = 0
    if limit and len(todo) > limit:
        capped = len(todo) - limit
        todo = todo[:limit]
    print((f"[refresh] 共 {len(articles)} 篇；逐篇比对原文哈希，检查 {len(todo)} 篇" if refresh else
           f"[scrape] 共 {len(articles)} 篇；已有 {len(done)} 篇可复用；本次抓 {len(todo)} 篇")
          + (f"（并发 {jobs}）" if jobs > 1 else "") + "（断点续抓）", flush=True)

    results = dict(done)                         # did -> record（含已 done；最终按 toc 顺序输出）
    failures = []
    new_n = [0]; upd_n = [0]; same_n = [0]
    lock = threading.Lock()
    tlock = threading.Lock(); next_t = [0.0]     # 全局请求节流：任意两次开抓至少隔 --delay
    def throttle():
        if cfg.delay <= 0:
            return
        with tlock:
            w = next_t[0] - time.time()
            if w > 0:
                time.sleep(w)
            next_t[0] = time.time() + cfg.delay
    def ordered():
        return [results[str(d)] for d, _ in articles if str(d) in results]
    def handle(did, title):
        throttle()
        old = done.get(str(did)) if refresh else None
        rec, fails = scrape_article(cfg, sess, site, did, title, old=old)
        with lock:
            failures.extend(fails)
            if rec is None:
                print(f"  doc-{did} 跳过（{(fails[0].get('error') if fails else 'err')}）", flush=True)
            elif rec is old:
                same_n[0] += 1                            # 原文未变，record 原样保留
            else:
                results[str(did)] = rec
                write_json_atomic(art_path, ordered())    # 每篇即落盘（加锁，续跑/并发安全）
                if old is not None:
                    upd_n[0] += 1
                    print(f"  doc-{did} {rec['title']} ↻ 官方有更新，已重建（已落盘）", flush=True)
                else:
                    new_n[0] += 1
                    print(f"  [{new_n[0]}] doc-{did} {rec['title']} ✓（已落盘）", flush=True)

    if jobs == 1:
        for did, title in todo:
            handle(did, title)
    else:
        with ThreadPoolExecutor(max_workers=jobs) as ex:
            list(ex.map(lambda a: handle(*a), todo))

    write_json_atomic(art_path, ordered())      # 末次全量写：refresh 顺带清掉已从 toc 移除的篇目
    write_json_atomic(cfg.failures, failures)
    total = len(ordered()); left = len(articles) - total
    if refresh:
        msg = (f"[refresh] 检查 {len(todo)} 篇：未变 {same_n[0]}、有更新 {upd_n[0]}、新增 {new_n[0]}；"
               f"失败 {len(failures)}；累计 {total}/{len(articles)} 篇")
    else:
        msg = f"[scrape] 本次新抓 {new_n[0]}、复用 {len(done)}；累计 {total}/{len(articles)} 篇，失败 {len(failures)}"
    if left > 0:
        why = "受 --limit 限制" if capped and not failures else "未抓完（超时/失败）"
        msg += f"；还有 {left} 篇{why} —— 再次运行同一命令会自动跳过已抓篇目接着抓"
    print(msg, flush=True)

def stage_recompress_gif(cfg):
    """已抓过之后想换 GIF 压缩比率：不重新抓取，直接从 raw/ 原图按当前 --gif-* 重压 opt/gif/（覆盖）。
    之后再跑 --html 即用新 GIF 重建站点。需要 raw/ 原图还在（抓取时保留、gitignore 不删）。"""
    rawdir = cfg.raw
    raws = sorted(rawdir.rglob("*.gif")) if rawdir.exists() else []
    if not raws:
        print("[recompress-gif] 找不到 raw/ 原始 GIF —— 重压需要原图。若只留了成品，请重新 --scrape。")
        return
    n = fail = 0
    for raw in raws:
        did = raw.parent.name.replace("doc-", "")     # raw/doc-<did>/<name>.gif
        optgif = cfg.opt / "gif" / f"doc-{did}" / f"{raw.stem}.gif"
        try:
            optgif.unlink()                            # 删旧的，强制按新参数重压（run_media 存在即跳过）
        except FileNotFoundError:
            pass
        try:
            compress_gif(cfg, raw, optgif)
            n += 1
        except Exception as e:
            fail += 1; print(f"  {raw.name} 重压失败：{e}")
    fps = getattr(cfg, "gif_fps", 10); gw = getattr(cfg, "gif_width", 1000); gc = getattr(cfg, "gif_colors", 128)
    print(f"[recompress-gif] 用 fps{fps}/宽{gw}/{gc}色 重压 {n} 个 GIF（失败 {fail}）-> opt/gif/。"
          f"接着跑 --html 用新 GIF 重建站点。")

# ---------------- 阶段 2：HTML 站 + ZIP ----------------

HTML_CSS = """
*{box-sizing:border-box} html,body{margin:0}
html{background:#fff}
body{font-family:'Microsoft YaHei',sans-serif;color:#222;background:#fff}
:root{color-scheme:light;--navw:300px}
#nav{position:fixed;top:0;left:0;width:var(--navw);height:100vh;overflow:auto;background:#f7f8fa;border-right:1px solid #e5e7eb;padding:14px 10px;font-size:13px}
#nav h2{font-size:15px;margin:2px 6px 10px}
#nav h2 a{color:#2563eb;text-decoration:none}
#search-wrap{position:relative;margin:0 6px 12px}
#search-box{width:100%;padding:7px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;outline:none}
#search-box:focus{border-color:#2563eb}
#search-results{position:absolute;left:0;right:0;top:38px;max-height:62vh;overflow:auto;background:#fff;border:1px solid #e5e7eb;border-radius:6px;box-shadow:0 6px 24px rgba(0,0,0,.12);z-index:40;padding:4px}
#search-results .sr{display:block;padding:6px 8px;border-radius:5px;text-decoration:none;color:#222}
#search-results .sr:hover{background:#f1f5f9}
#search-results .sr-t{display:block;color:#2563eb;font-weight:600;font-size:13px}
#search-results .sr-s{display:block;color:#555;font-size:12px;margin-top:2px;line-height:1.4}
#search-results .sr-sep{color:#9ca3af;font-size:11px;padding:6px 8px 2px;border-top:1px dashed #e5e7eb;margin-top:4px}
#search-results .sr-none{color:#9ca3af;font-size:12px;padding:8px}
#search-results mark{background:#fde68a;color:inherit}
#tree details{margin:0}
#tree summary{cursor:pointer;padding:3px 4px;border-radius:4px;font-weight:600;color:#111;user-select:none}
#tree summary:hover{background:#eef2f7}
#tree .kids{padding-left:14px}
#tree a.art{display:block;color:#2563eb;text-decoration:none;padding:3px 6px;border-radius:4px;line-height:1.45}
#tree a.art:hover{background:#eef2f7}
#tree a.art.active{font-weight:700;background:#dbeafe}
#tree .sep{color:#9ca3af;font-size:11px;margin:8px 4px}
#drag{position:fixed;top:0;bottom:0;left:calc(var(--navw) - 3px);width:6px;cursor:col-resize;z-index:50}
#drag:hover,#drag.dragging{background:rgba(37,99,235,.25)}
body.resizing{cursor:col-resize;user-select:none}
main{margin-left:var(--navw);padding:28px 48px;max-width:980px}
main h1{font-size:24px;border-left:4px solid #2563eb;padding-left:10px}
main img{max-width:100%;border:1px solid #eee;border-radius:6px;margin:8px 0}
main mark.hit{background:#fde68a;color:inherit;padding:0 1px;border-radius:2px}
.lead{color:#555;font-size:14px;line-height:1.8}
.alist{columns:2;column-gap:32px;list-style:none;padding:0}
.alist li{margin:5px 0;break-inside:avoid}
.alist a{color:#2563eb;text-decoration:none}.alist a:hover{text-decoration:underline}
.err{color:#b91c1c}
table{border-collapse:collapse;margin:10px 0}td,th{border:1px solid #ccc;padding:4px 8px}
code,pre{background:#f3f4f6;border-radius:4px}pre{padding:12px;overflow:auto}
/* 官网正文里的行内高亮/提示 span（警告红、路径灰、公式绿、SQL青、目录紫、链接蓝）——class 抓取时已保留，还原官网样式 */
.ed_link,.ed_lujing,.ed_gongshi,.ed_jinggao,.ed_sql,.ed_mulu{display:inline-block;text-indent:0;padding:0 4px}
.ed_link{color:#1d7ece;text-decoration:underline}
.ed_lujing{background:#f9f9f9;color:#78828c;font-size:13px}
.ed_gongshi{background:#f9f9f9;color:#35A07A;font-size:13px}
.ed_jinggao{background:#FFF8F8;border:1px solid #FFEBEB;color:#dc4646;font-size:14px}
.ed_sql{background:#f9f9f9;color:#1bc1b5;font-size:13px}
.ed_mulu{color:#7d65ba;font-size:13px}
.vplay{position:relative;display:inline-block;margin:8px 0;max-width:100%}
.vplay .vposter{display:block;max-width:100%;border:1px solid #eee;border-radius:6px}
.vplay-btn{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);background:rgba(17,24,39,.66);color:#fff;border:none;border-radius:40px;padding:9px 18px;font-size:14px;cursor:pointer}
.vplay-btn:hover{background:rgba(17,24,39,.84)}
.vplay.played .vplay-btn{left:auto;right:8px;top:8px;transform:none;padding:5px 12px;font-size:12px}
.vplay::after{content:"GIF 动图";position:absolute;top:8px;right:8px;background:rgba(234,88,12,.92);color:#fff;font-size:11px;padding:1px 8px;border-radius:9px;pointer-events:none}
.vplay.played::after{display:none}.gifvid{display:block;max-width:100%;border:1px solid #eee;border-radius:6px}
"""

HTML_JS = """
<script>
(function(){
  var DOCS = window.__DOCS = window.__DOCS || {};
  var view = document.getElementById('view');
  var tree = document.getElementById('tree');
  var LANDING = view.innerHTML;
  var BASE_TITLE = document.title;

  // ---- 动图：点击播放压缩 GIF；再点停止并移除，释放解码内存（委托，注入新片段后仍生效）----
  document.addEventListener('click', function(e){
    var b = e.target.closest && e.target.closest('.vplay-btn'); if(!b) return;
    var f = b.closest('.vplay'); if(!f) return;
    if(f.dataset.on){
      var g=f.querySelector('.gifvid'); if(g)g.remove();
      var p=f.querySelector('.vposter'); if(p)p.style.display='';
      f.classList.remove('played'); delete f.dataset.on; b.innerHTML='&#9654; 播放动图'; return;
    }
    f.dataset.on='1';
    var img=document.createElement('img'); img.src=f.dataset.gif; img.className='gifvid'; img.decoding='async'; img.alt='动图';
    var p=f.querySelector('.vposter'); if(p)p.style.display='none';
    f.classList.add('played'); b.innerHTML='&#9632; 停止'; f.appendChild(img);
  });

  // ---- 目录树：懒渲染（上千节点不一次性进 DOM；顶层先建，展开分类才建其子）----
  function makeNode(node, depth){
    if(node.s){ var d=document.createElement('div'); d.className='sep'; d.textContent=node.t; return d; }
    if(node.d!=null){ var a=document.createElement('a'); a.className='art'; a.href='#doc-'+node.d; a.setAttribute('data-did',node.d); a.textContent=node.t; return a; }
    var det=document.createElement('details'); det.className='cat'; det._node=node; det._built=false;
    var s=document.createElement('summary'); s.textContent=node.t; det.appendChild(s);
    var kids=document.createElement('div'); kids.className='kids'; det.appendChild(kids);
    det.addEventListener('toggle', function(){ if(det.open && !det._built) populate(det); });
    if(depth===0){ det.open=true; populate(det); }       // 顶层默认展开一层
    return det;
  }
  function populate(det){ det._built=true; var f=document.createDocumentFragment();
    (det._node.c||[]).forEach(function(ch){ f.appendChild(makeNode(ch,1)); }); det.querySelector('.kids').appendChild(f); }
  (function(){ var f=document.createDocumentFragment(); (window.__TREE__||[]).forEach(function(n){ f.appendChild(makeNode(n,0)); }); tree.appendChild(f); })();
  var PATH={}; (function walk(arr, trail){ (arr||[]).forEach(function(n){ if(n.d!=null) PATH[n.d]=trail; else if(n.c) walk(n.c, trail.concat([n])); }); })(window.__TREE__, []);
  function findDet(container, node){ var ch=container.children; for(var i=0;i<ch.length;i++){ if(ch[i].tagName==='DETAILS' && ch[i]._node===node) return ch[i]; } return null; }
  function reveal(did){ var trail=PATH[did]; if(!trail) return null; var container=tree;
    for(var i=0;i<trail.length;i++){ var det=findDet(container, trail[i]); if(!det) return null; det.open=true; if(!det._built) populate(det); container=det.querySelector('.kids'); }
    return container.querySelector('a.art[data-did="'+did+'"]'); }
  function setActive(did){ var prev=tree.querySelector('a.art.active'); if(prev) prev.classList.remove('active');
    var a=reveal(did); if(a){ a.classList.add('active'); a.scrollIntoView({block:'nearest'}); } }

  // ---- 正文片段懒加载（file:// 下用 <script> 而非 fetch）：点一篇才加载，只渲染本篇媒体 ----
  var PACK=window.__PACK__||{}, packState={};    // pk -> 'loaded' | [deliver…]（加载中，排队）
  function ensureDoc(did, cb){
    if(DOCS[did]!=null){ cb(DOCS[did]); return; }
    var pk=PACK[did]; if(pk==null){ cb(null); return; }
    var deliver=function(){ cb(DOCS[did]!=null?DOCS[did]:null); };   // 闭包捕获各自的 did
    var st=packState[pk];
    if(st==='loaded'){ deliver(); return; }
    if(st){ st.push(deliver); return; }            // 同一 pack 正在载 -> 排队，只载一次
    packState[pk]=[deliver];
    var s=document.createElement('script'); s.src='assets/docs/pack-'+pk+'.js';
    s.onload=function(){ var q=packState[pk]; packState[pk]='loaded'; q.forEach(function(f){f();}); };
    s.onerror=function(){ var q=packState[pk]; packState[pk]=null; q.forEach(function(f){f();}); };
    document.head.appendChild(s); }
  function highlight(root, raw){ var ql=raw.toLowerCase(), first=null, w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT,null), ns=[];
    while(w.nextNode()){ var n=w.currentNode, pn=n.parentNode&&n.parentNode.nodeName;
      if(pn!=='SCRIPT'&&pn!=='STYLE'&&pn!=='MARK'&&n.nodeValue.toLowerCase().indexOf(ql)>=0) ns.push(n); }
    ns.forEach(function(n){ var t=n.nodeValue, lt=t.toLowerCase(), i=lt.indexOf(ql); if(i<0)return; var fr=document.createDocumentFragment(), last=0;
      while(i>=0){ fr.appendChild(document.createTextNode(t.slice(last,i))); var m=document.createElement('mark'); m.className='hit'; m.textContent=t.slice(i,i+ql.length); fr.appendChild(m); if(!first)first=m; last=i+ql.length; i=lt.indexOf(ql,last); }
      fr.appendChild(document.createTextNode(t.slice(last))); n.parentNode.replaceChild(fr,n); });
    if(first) first.scrollIntoView({block:'center'}); }
  function showDoc(did, q){ ensureDoc(did, function(html){
      view.innerHTML = html || '<p class="err">未能加载该文章片段（doc-'+did+'）。</p>';
      window.scrollTo(0,0); setActive(did);
      var h1=view.querySelector('h1'); document.title=(h1?h1.textContent+' · ':'')+BASE_TITLE;
      if(q) highlight(view, q); }); }
  function showLanding(){ view.innerHTML=LANDING; window.scrollTo(0,0); var a=tree.querySelector('a.art.active'); if(a)a.classList.remove('active'); document.title=BASE_TITLE; }
  function route(initial){ var h=location.hash.replace(/^#/,''), m=h.match(/^doc-(.+)$/);
    if(m){ showDoc(m[1], window.__pendingQ); window.__pendingQ=null; } else if(initial || h===''){ showLanding(); } }
  window.addEventListener('hashchange', function(){ route(false); });

  // ---- 搜索：倒排索引 + CJK 二元分词（与构建端同一套），查询为命中而非线性扫；标题命中优先 ----
  function tokenize(s){ s=s.toLowerCase(); var toks=[], m, re1=/[a-z0-9]+/g, re2=/[\\u4e00-\\u9fff]+/g;
    while((m=re1.exec(s))) toks.push(m[0]);
    while((m=re2.exec(s))){ var run=m[0]; if(run.length===1) toks.push(run); else for(var i=0;i<run.length-1;i++) toks.push(run.substr(i,2)); }
    return toks; }
  function inter(a,b){ var r=[],i=0,j=0; while(i<a.length&&j<b.length){ if(a[i]===b[j]){r.push(a[i]);i++;j++;} else if(a[i]<b[j])i++; else j++; } return r; }
  function interAll(map, toks){ var lists=[]; for(var i=0;i<toks.length;i++){ var p=map[toks[i]]; if(!p) return []; lists.push(p); }
    if(!lists.length) return []; lists.sort(function(a,b){return a.length-b.length;}); var acc=lists[0]; for(var i=1;i<lists.length&&acc.length;i++) acc=inter(acc, lists[i]); return acc; }
  (function(){
    var box=document.getElementById('search-box'), panel=document.getElementById('search-results'); if(!box)return;
    var loaded=false, loading=false, q=[], timer=null;
    function ensure(cb){ if(loaded){cb();return;} q.push(cb); if(loading)return; loading=true;
      var s=document.createElement('script'); s.src='assets/search-index.js';
      s.onload=function(){loaded=true;q.forEach(function(f){f();});q=[];}; s.onerror=function(){loading=false;}; document.head.appendChild(s); }
    function esc(s){return String(s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
    function render(raw){ var X=window.__SIDX__; if(!X) return; var D=X.D, ql=raw.toLowerCase(), toks=tokenize(raw), T, B, i;
      if(raw.length<2 || !toks.length){ T=[]; for(i=0;i<D.length;i++){ if(D[i][1].toLowerCase().indexOf(ql)>=0){ T.push(i); if(T.length>=50) break; } } B=[]; }
      else { T=interAll(X.T, toks); var b=interAll(X.B, toks), ts={}; for(i=0;i<T.length;i++) ts[T[i]]=1; B=[]; for(i=0;i<b.length;i++){ if(!ts[b[i]]) B.push(b[i]); } }
      var h='', cap=50, shown=0;
      function row(i){ var did=D[i][0]; return '<a class="sr" href="#doc-'+did+'" data-did="'+esc(did)+'" data-q="'+esc(raw)+'"><span class="sr-t">'+esc(D[i][1])+'</span></a>'; }
      for(i=0;i<T.length&&shown<cap;i++,shown++) h+=row(T[i]);
      if(T.length&&B.length&&shown<cap) h+='<div class="sr-sep">正文匹配</div>';
      for(i=0;i<B.length&&shown<cap;i++,shown++) h+=row(B[i]);
      var total=T.length+B.length; if(total>cap) h+='<div class="sr-sep">… 共 '+total+' 条，仅列前 '+cap+'</div>';
      panel.innerHTML = h || '<div class="sr-none">无匹配</div>'; panel.hidden=false; }
    function run(){ var raw=box.value.trim(); if(!raw){ panel.hidden=true; panel.innerHTML=''; return; }
      if(!loaded){ panel.innerHTML='<div class="sr-none">正在加载搜索索引…</div>'; panel.hidden=false; }   // 索引是懒加载的（首次搜索才注入，大产品几 MB）
      ensure(function(){ render(raw); }); }
    box.addEventListener('input', function(){ clearTimeout(timer); timer=setTimeout(run, 120); });   // 防抖
    box.addEventListener('focus', function(){ ensure(function(){}); });
    panel.addEventListener('click', function(e){ var a=e.target.closest('.sr'); if(!a)return; e.preventDefault();
      var did=a.getAttribute('data-did'); window.__pendingQ=a.getAttribute('data-q')||''; panel.hidden=true;
      if(location.hash==='#doc-'+did){ showDoc(did, window.__pendingQ); window.__pendingQ=null; } else location.hash='doc-'+did; });
    document.addEventListener('click', function(e){ if(!e.target.closest('#search-wrap')) panel.hidden=true; });
  })();

  // ---- 侧栏宽度可拖拽 + 记忆（拖右缘手柄；双击复位 300px）----
  (function(){ var drag=document.getElementById('drag'); if(!drag)return; var KEY='fr_navw', MIN=180, MAX=640;
    function setW(w){ document.documentElement.style.setProperty('--navw', Math.max(MIN,Math.min(MAX,w))+'px'); }
    try{ var w=localStorage.getItem(KEY); if(w) setW(parseInt(w,10)); }catch(e){}
    var on=false;
    drag.addEventListener('mousedown', function(e){ on=true; drag.classList.add('dragging'); document.body.classList.add('resizing'); e.preventDefault(); });
    window.addEventListener('mousemove', function(e){ if(on) setW(e.clientX); });
    window.addEventListener('mouseup', function(){ if(!on)return; on=false; drag.classList.remove('dragging'); document.body.classList.remove('resizing');
      try{ localStorage.setItem(KEY, parseInt(getComputedStyle(document.documentElement).getPropertyValue('--navw'),10)); }catch(e){} });
    drag.addEventListener('dblclick', function(){ setW(300); try{localStorage.setItem(KEY,300);}catch(e){} });
  })();

  route(true);
})();
</script>
"""

# HTML 产出 = 单页应用（SPA）。目录结构：
#   site/index.html                         ← 常驻外壳：目录树 + 搜索 + 内容区(#view) + 拖拽手柄
#   site/assets/docs/pack-<k>.js            ← 正文片段分片包（每 DOCS_PER_PACK 篇一个，__PACK__[did] 定位）
#   site/assets/{img,gif,poster,files}/...  +  site/assets/search-index.js
# 片段注入根目录文档，故片段内素材用 assets/、内链用 #doc-<id>（SPA 路由）。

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
    # 目录树以数据形式注入 window.__TREE__，由 HTML_JS 懒渲染（#tree 初始为空）；
    # __PACK__[did]=pack 号，供 ensureDoc 点篇时找对应 pack-<k>.js。
    return ("<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{htmllib.escape(cfg.product)} 帮助文档</title><style>{HTML_CSS}</style></head><body>"
            f"<div id=\"nav\"><h2><a href=\"#\">{htmllib.escape(cfg.product)} · 目录</a></h2>"
            "<div id=\"search-wrap\"><input id=\"search-box\" type=\"search\" "
            "placeholder=\"搜索标题 / 正文…\" autocomplete=\"off\">"
            "<div id=\"search-results\" hidden></div></div>"
            "<div id=\"tree\"></div></div>"
            "<div id=\"drag\" title=\"拖动调整目录树宽度（双击复位）\"></div>"
            f"<main id=\"view\">{view_html}</main>"
            # 内联脚本里 </（如标题含 </script>）会提前闭合 <script>，转义成 <\\/ 防注入/破页
            f"<script>window.__TREE__={tree_json.replace('</', '<\\/')};"
            f"window.__PACK__={pack_json.replace('</', '<\\/')};</script>{HTML_JS}</body></html>")


def article_main(cfg, rec, did_set):
    """生成一篇文章的正文 HTML 片段（注入根目录 index.html 的 #view，故素材用 assets/、内链用 #doc-）。
    返回 (片段 HTML, 正文纯文本)——正文在改写前取，供搜索索引复用，避免二次解析。"""
    from bs4 import BeautifulSoup
    c = BeautifulSoup(rec["html"], "html.parser")
    body_text = re.sub(r"\s+", " ", c.get_text(" ", strip=True))   # 改写前的干净正文（用于搜索）
    for im in c.select("img.art-img"):
        im["src"] = "assets/" + im["data-img"]
        im["loading"] = "lazy"; im["decoding"] = "async"
        for a in ("data-img", "data-jpg", "class"):
            if im.has_attr(a):
                del im[a]
    for fig in c.select("figure.art-gif"):           # 静帧封面 + 「播放/停止」按钮，点击才加载 GIF
        gif = "assets/" + fig["data-gif"]; poster = "assets/" + fig["data-poster"]
        fig.clear()
        fig["class"] = "vplay"; fig["data-gif"] = gif
        if fig.has_attr("data-poster"):
            del fig["data-poster"]
        img = c.new_tag("img"); img["class"] = "vposter"; img["src"] = poster
        img["loading"] = "lazy"; img["decoding"] = "async"; img["alt"] = "动图静帧"
        btn = c.new_tag("button"); btn["type"] = "button"; btn["class"] = "vplay-btn"
        btn.string = "▶ 播放动图"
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
    from bs4 import BeautifulSoup
    toc = json.loads(Path(cfg.toc).read_text(encoding="utf-8"))
    records = json.loads(cfg.articles.read_text(encoding="utf-8"))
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
    zip_path = shutil.make_archive(str(rel / cfg.product), "zip", str(site))
    idx_kb = (site / "index.html").stat().st_size / 1024
    avg_kb = (sum(psizes) / len(psizes) / 1024) if psizes else 0
    sidx_kb = (site / "assets" / "search-index.js").stat().st_size / 1024
    write_build_info(cfg, articles=len(records), html={
        "packs": len(packs), "site_mb": round(dir_size(site) / 1048576, 1),
        "zip_mb": round(Path(zip_path).stat().st_size / 1048576, 1),
        "search_index_kb": round(sidx_kb),
        "gif": {"fps": getattr(cfg, "gif_fps", 10), "width": getattr(cfg, "gif_width", 1000),
                "colors": getattr(cfg, "gif_colors", 128)}})
    print(f"[html] SPA：index 外壳 {idx_kb:.0f}KB（含目录树+分片映射）+ {len(records)} 篇 → {len(packs)} 个 pack"
          f"(assets/docs/，均 {avg_kb:.0f}KB) + 倒排搜索索引 {sidx_kb:.0f}KB -> {site}")
    print(f"[html] 打包 -> {zip_path}")
    prune_releases(cfg)
    big = [pk for pk, s in zip(packs, psizes) if s > 8 * 1048576]
    if big:
        print(f"  ⚠ 这些 pack >8MB，检查是否误内嵌了 base64（应外链）: {big}")

# ---------------- 阶段 3：合集 PDF ----------------

PDF_CSS = """
@page{size:A4;margin:1.6cm}
*{box-sizing:border-box}body{font-family:'Microsoft YaHei',sans-serif;color:#222;font-size:13px;line-height:1.7}
h1{font-size:22px;border-left:4px solid #2563eb;padding-left:10px}
img{max-width:100%;border:1px solid #eee;border-radius:4px}
table{border-collapse:collapse;margin:10px 0}td,th{border:1px solid #ccc;padding:4px 8px}
code,pre{background:#f3f4f6;border-radius:4px}pre{padding:10px;white-space:pre-wrap}
.ed_link,.ed_lujing,.ed_gongshi,.ed_jinggao,.ed_sql,.ed_mulu{display:inline-block;text-indent:0;padding:0 4px}
.ed_link{color:#1d7ece;text-decoration:underline}
.ed_lujing{background:#f9f9f9;color:#78828c;font-size:13px}
.ed_gongshi{background:#f9f9f9;color:#35A07A;font-size:13px}
.ed_jinggao{background:#FFF8F8;border:1px solid #FFEBEB;color:#dc4646;font-size:14px}
.ed_sql{background:#f9f9f9;color:#1bc1b5;font-size:13px}
.ed_mulu{color:#7d65ba;font-size:13px}
figure.gifframe{position:relative;display:inline-block;margin:10px 0;border:1px solid #fde68a;border-radius:6px;padding:4px}
figure.gifframe .badge{position:absolute;top:8px;right:8px;background:rgba(234,88,12,.92);color:#fff;font-size:11px;padding:2px 8px;border-radius:10px}
figure.gifframe figcaption{color:#b45309;font-size:11px;margin-top:4px}
.longimg-note{color:#6b7280;font-size:11px;margin:2px 0 10px}
"""

def stage_pdf(cfg):
    from bs4 import BeautifulSoup
    from pypdf import PdfWriter, PdfReader
    if not cfg.edge:
        print("[pdf] 找不到 Edge/Chrome，--edge 指定后重试"); return
    toc = json.loads(Path(cfg.toc).read_text(encoding="utf-8"))
    records = json.loads(cfg.articles.read_text(encoding="utf-8"))
    build = cfg.pdfpages; build.mkdir(parents=True, exist_ok=True)   # 单篇 PDF 是缓存（续跑复用）
    dist = release_dir(cfg)                                          # 合集 PDF 是交付物 -> 留底目录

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
        htmlf.write_text(f'<!doctype html><meta charset="utf-8"><style>{PDF_CSS}</style>'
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

# ---------------- main ----------------

def main():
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
    # 目录布局见文件头「输出目录布局」。每产品独立一层，缓存/站点/留底三者分开。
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
