# -*- coding: utf-8 -*-
"""阶段 1：抓取正文 + 图片/GIF/附件优化。断点续抓、--jobs 并发、--refresh 增量。"""
import hashlib, json, os, re, time
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote

from common import UA, write_json_atomic
from toc import flatten_articles
from media import (run_media, compress_gif, sniff_image,
                   ATT_EXT, ATTACH_LOCAL_MAX, direct_download_url, download_capped)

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
