# -*- coding: utf-8 -*-
"""
帆软帮助平台文档离线化端到端构建器（多文件 HTML 站 + 合集 PDF）。

前置：先用浏览器取目录树 -> build_toc.py 生成 toc.json（见 SKILL.md 步骤①）。

用法：
  python archive.py --product dora --base-dir D:\\out --all
  分步： --scrape | --html | --pdf （可组合；--all = 三者）

依赖：requests beautifulsoup4 pypdf；系统装 ffmpeg/ffprobe 与 Chromium 系浏览器(Edge/Chrome)。
规则细节见 references/build-rules.md，禁止项务必遵守（别 base64 单文件、别初始自动播放；动图压缩后点击播放）。
HTML 为多文件：每篇独立 doc-<did>.html + index 入口 + 同窗口跳转，每页只渲染本页多媒体；含标题/正文搜索。
"""
import argparse, json, os, re, shutil, subprocess, sys, time, html as htmllib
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

# ---------------- toc 工具 ----------------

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

def run_media(cmd, out_path):
    out_path = Path(out_path)
    if out_path.exists() and out_path.stat().st_size > 0:
        return
    out_path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
        raise RuntimeError((r.stderr or r.stdout or b"")[:600].decode("utf-8", "ignore"))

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

def stage_scrape(cfg):
    import requests
    from bs4 import BeautifulSoup
    toc = json.loads(Path(cfg.toc).read_text(encoding="utf-8"))
    articles = flatten_articles(toc)
    print(f"[scrape] {len(articles)} 篇文章")
    sess = requests.Session()
    sess.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/125.0 Safari/537.36"})
    site = f"https://help.fanruan.com/{cfg.product}/"
    records, failures = [], []

    for i, (did, title) in enumerate(articles, 1):
        url = f"{site}doc-view-{did}.html"
        try:
            html = sess.get(url, timeout=40).content.decode("utf-8", "ignore")
        except Exception as e:
            failures.append({"did": did, "stage": "fetch", "error": str(e)})
            print(f"  [{i}] doc-{did} 抓取失败 {e}")
            continue
        soup = BeautifulSoup(html, "html.parser")
        title = soup.find("h1").get_text(strip=True) if soup.find("h1") else title
        content = soup.select_one("div.content_1.wordcut") or soup.select_one(".content_1")
        if content is None:
            failures.append({"did": did, "stage": "parse", "error": "no content_1"})
            continue
        for s in content.find_all(["script", "style"]):
            s.decompose()

        for im in list(content.find_all("img")):
            real = im.get("data-original") or im.get("src")
            if not real or ((not im.get("data-original")) and real.endswith("lod.png")):
                if not im.get("data-original"):
                    im.decompose(); continue
                real = im["data-original"]
            iurl = urljoin(url, real)
            fname = os.path.basename(urlparse(iurl).path) or f"img{len(records)}"
            stem = os.path.splitext(fname)[0]
            raw = cfg.base / "raw" / f"doc-{did}" / fname
            if not raw.exists() or raw.stat().st_size == 0:
                try:
                    raw.parent.mkdir(parents=True, exist_ok=True)
                    raw.write_bytes(sess.get(iurl, timeout=90).content)
                except Exception as e:
                    failures.append({"did": did, "img": iurl, "error": str(e)})
                    im.decompose(); continue
            if fname.lower().endswith(".gif"):
                optgif = cfg.opt / "gif" / f"doc-{did}" / f"{stem}.gif"
                poster = cfg.opt / "poster" / f"doc-{did}" / f"{stem}.png"
                try:
                    # 压缩原始 GIF（降分辨率/帧率 + 调色板重编），仍是动图、非视频；HTML 点击播放用
                    run_media([cfg.ffmpeg, "-y", "-i", str(raw), "-vf",
                               "fps=12,scale='min(1100,iw)':-1:flags=lanczos,"
                               "split[s0][s1];[s0]palettegen=stats_mode=diff[p];"
                               "[s1][p]paletteuse=dither=bayer:bayer_scale=5",
                               "-loop", "0", str(optgif)], optgif)
                    # 静帧：PDF 用静帧 + HTML 点击前的封面
                    run_media([cfg.ffmpeg, "-y", "-i", str(raw), "-vf", "thumbnail",
                               "-frames:v", "1", str(poster)], poster)
                except Exception as e:
                    failures.append({"did": did, "gif": fname, "error": str(e)}); im.decompose(); continue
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
                    failures.append({"did": did, "img": fname, "error": str(e)}); im.decompose(); continue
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
            dest = cfg.base / "files" / f"doc-{did}" / fname
            if dest.exists() and dest.stat().st_size > 0:        # 之前下过的小文件，复用
                a["data-attach-local"] = f"files/doc-{did}/{fname}"
                continue
            saved, err = download_capped(sess, durl, dest, ATTACH_LOCAL_MAX, headers={"Referer": url})
            if saved:
                a["data-attach-local"] = f"files/doc-{did}/{fname}"
            elif err:
                failures.append({"did": did, "attach": durl, "error": err})
            else:
                print(f"      · 大附件只留直链（>{ATTACH_LOCAL_MAX // 1048576}MB）: {fname}")
        # 注：附件组件 .fj_list 多为 JS 动态加载，curl 通常取不到；如某产品附件只在 fj_list、
        #     正文无下载链接，需在浏览器步骤补抓其直链（见 references/fanruan-platform.md）。

        records.append({"did": did, "title": title, "html": str(content)})
        print(f"  [{i}/{len(articles)}] doc-{did} {title} ✓")
        time.sleep(cfg.delay)

    (cfg.base / "articles.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    (cfg.base / "failures.json").write_text(
        json.dumps(failures, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[scrape] 完成 {len(records)} 篇，失败 {len(failures)}（见 failures.json）")

# ---------------- 阶段 2：HTML 站 + ZIP ----------------

HTML_CSS = """
*{box-sizing:border-box} body{margin:0;font-family:'Microsoft YaHei',sans-serif;color:#222}
#nav{position:fixed;top:0;left:0;width:300px;height:100vh;overflow:auto;background:#f7f8fa;border-right:1px solid #e5e7eb;padding:16px 10px;font-size:13px}
#nav h2{font-size:15px;color:#2563eb;margin:4px 8px 10px}
#search-wrap{position:relative;margin:0 6px 12px}
#search-box{width:100%;padding:7px 10px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;outline:none}
#search-box:focus{border-color:#2563eb}
#search-results{position:absolute;left:0;right:0;top:38px;max-height:62vh;overflow:auto;background:#fff;border:1px solid #e5e7eb;border-radius:6px;box-shadow:0 6px 24px rgba(0,0,0,.12);z-index:20;padding:4px}
#search-results .sr{display:block;padding:6px 8px;border-radius:5px;text-decoration:none;color:#222}
#search-results .sr:hover{background:#f1f5f9}
#search-results .sr-t{display:block;color:#2563eb;font-weight:600;font-size:13px}
#search-results .sr-s{display:block;color:#555;font-size:12px;margin-top:2px;line-height:1.4}
#search-results .sr-sep{color:#9ca3af;font-size:11px;padding:6px 8px 2px;border-top:1px dashed #e5e7eb;margin-top:4px}
#search-results .sr-none{color:#9ca3af;font-size:12px;padding:8px}
#search-results mark{background:#fde68a;color:inherit;padding:0 1px;border-radius:2px}
main mark.hit{background:#fde68a;color:inherit;padding:0 1px;border-radius:2px}
#nav ul{list-style:none;margin:0;padding-left:12px}#nav-tree>ul{padding-left:0}
#nav li{margin:3px 0;line-height:1.5}#nav li.cat>span{font-weight:600;color:#111}
#nav li.sep{color:#9ca3af;font-size:11px;margin:8px 0}
#nav a{color:#2563eb;text-decoration:none}#nav a:hover{text-decoration:underline}
#nav a.active{font-weight:700;background:#dbeafe;border-radius:4px;padding:1px 4px}
main{margin-left:300px;padding:28px 48px;max-width:920px}
main h1{font-size:24px;border-left:4px solid #2563eb;padding-left:10px}
main img{max-width:100%;border:1px solid #eee;border-radius:6px;margin:8px 0}
.lead{color:#555;font-size:14px;line-height:1.8}
.alist{columns:2;column-gap:32px;list-style:none;padding:0}
.alist li{margin:5px 0;break-inside:avoid}
.alist a{color:#2563eb;text-decoration:none}.alist a:hover{text-decoration:underline}
table{border-collapse:collapse;margin:10px 0}td,th{border:1px solid #ccc;padding:4px 8px}
code,pre{background:#f3f4f6;border-radius:4px}pre{padding:12px;overflow:auto}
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
// 动图：点击播放原始(压缩)GIF；再次点击停止并从 DOM 移除，释放解码内存、停掉 CPU 循环
document.addEventListener('click',function(e){
  var b=e.target.closest&&e.target.closest('.vplay-btn'); if(!b)return;
  var f=b.closest('.vplay'); if(!f)return;
  if(f.dataset.on){
    var g=f.querySelector('.gifvid'); if(g)g.remove();
    var p=f.querySelector('.vposter'); if(p)p.style.display='';
    f.classList.remove('played'); delete f.dataset.on; b.innerHTML='&#9654; 播放动图'; return;
  }
  f.dataset.on='1';
  var img=document.createElement('img'); img.src=f.dataset.gif; img.className='gifvid';
  img.decoding='async'; img.alt='动图';
  var p=f.querySelector('.vposter'); if(p)p.style.display='none';
  f.classList.add('played'); b.innerHTML='&#9632; 停止'; f.appendChild(img);
});
// 搜索：首次聚焦时用 <script> 懒加载索引（file:// 下 fetch 会被 CORS 拦截，<script> 不会）
(function(){
  var box=document.getElementById('search-box'), panel=document.getElementById('search-results'); if(!box)return;
  var BASE=window.__BASE__||'';                       // 当前页到站点根的相对前缀（页面在 pages/ 下时为 "../"）
  var loaded=false,loading=false,q=[];
  function ensure(cb){ if(loaded){cb();return;} q.push(cb); if(loading)return; loading=true;
    var s=document.createElement('script'); s.src=BASE+'assets/search-index.js';
    s.onload=function(){loaded=true;q.forEach(function(f){f();});q=[];};
    s.onerror=function(){loading=false;}; document.head.appendChild(s); }
  function esc(s){return s.replace(/[&<>]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;'}[c];});}
  function snip(t,ql){var i=t.toLowerCase().indexOf(ql);if(i<0)return'';var a=Math.max(0,i-30),b=Math.min(t.length,i+ql.length+50);
    return (a>0?'…':'')+esc(t.slice(a,i))+'<mark>'+esc(t.slice(i,i+ql.length))+'</mark>'+esc(t.slice(i+ql.length,b))+(b<t.length?'…':'');}
  function run(){ var raw=box.value.trim(), ql=raw.toLowerCase();
    if(!ql){panel.hidden=true;panel.innerHTML='';return;}
    ensure(function(){ var idx=window.__SEARCH__||[], T=[], B=[];
      idx.forEach(function(it){ if(it.t.toLowerCase().indexOf(ql)>=0)T.push(it); else if(it.x.toLowerCase().indexOf(ql)>=0)B.push(it); });
      function row(it,s){ return '<a class="sr" href="'+BASE+it.u+'?q='+encodeURIComponent(raw)+'"><span class="sr-t">'+esc(it.t)+'</span>'+(s?'<span class="sr-s">'+s+'</span>':'')+'</a>'; }
      var h=''; T.forEach(function(it){h+=row(it,'');});                 // 标题匹配优先
      if(T.length&&B.length)h+='<div class="sr-sep">正文匹配</div>';
      B.forEach(function(it){h+=row(it,snip(it.x,ql));});                // 其次正文匹配（带摘要）
      panel.innerHTML=h||'<div class="sr-none">无匹配</div>'; panel.hidden=false; });
  }
  box.addEventListener('input',run);
  box.addEventListener('focus',function(){ensure(function(){});});
  document.addEventListener('click',function(e){ if(!e.target.closest('#search-wrap'))panel.hidden=true; });
})();
// 从搜索结果跳转过来（带 ?q=）时，高亮正文匹配并滚动到首个
(function(){ var raw=new URLSearchParams(location.search).get('q'); if(!raw)return;
  var main=document.querySelector('main'); if(!main)return; var ql=raw.toLowerCase(), first=null;
  var w=document.createTreeWalker(main,NodeFilter.SHOW_TEXT,null), ns=[];
  while(w.nextNode()){ var n=w.currentNode, pn=n.parentNode&&n.parentNode.nodeName;
    if(pn!=='SCRIPT'&&pn!=='STYLE'&&pn!=='MARK'&&n.nodeValue.toLowerCase().indexOf(ql)>=0) ns.push(n); }
  ns.forEach(function(n){ var t=n.nodeValue, lt=t.toLowerCase(), i=lt.indexOf(ql); if(i<0)return;
    var fr=document.createDocumentFragment(), last=0;
    while(i>=0){ fr.appendChild(document.createTextNode(t.slice(last,i)));
      var m=document.createElement('mark'); m.className='hit'; m.textContent=t.slice(i,i+ql.length);
      fr.appendChild(m); if(!first)first=m; last=i+ql.length; i=lt.indexOf(ql,last); }
    fr.appendChild(document.createTextNode(t.slice(last))); n.parentNode.replaceChild(fr,n); });
  if(first)first.scrollIntoView({block:'center'});
})();
</script>
"""

# 目录规范（site/）：根目录只放唯一入口 index.html；文章页收进 pages/；素材全部 assets/。
#   site/index.html
#   site/pages/doc-<did>.html
#   site/assets/{img,gif,poster,files}/doc-<did>/...   +   site/assets/search-index.js
# 页面用 base 表示"本页到站点根的相对前缀"：index.html → ""，pages/*.html → "../"。
# 所有页面/素材链接统一写成 base+"pages/..." 或 base+"assets/..."，避免两套相对路径心智。

def render_nav(nodes, current_did=None, base=""):
    out = ["<ul>"]
    for n in nodes:
        t = htmllib.escape(n["title"]); typ = n["type"]; did = n.get("did")
        if typ == "article":
            cls = ' class="active"' if did is not None and str(did) == str(current_did) else ''
            out.append(f'<li class="art"><a href="{base}pages/doc-{did}.html"{cls}>{t}</a></li>')
        elif typ == "separator":
            out.append(f'<li class="sep">{t}</li>')
        else:
            kids = render_nav(n["children"], current_did, base) if n.get("children") else ""
            out.append(f'<li class="cat"><span>{t}</span>{kids}</li>')
    out.append("</ul>")
    return "".join(out)

def rewrite_links(soup, product, did_set, base=""):
    # 站内他篇文章链接 -> 本地 pages/doc-<id>.html（保留锚点）；他产品链接保留外链
    pat = re.compile(r"/(?:" + re.escape(product) + r"|dataagent)/doc-view-(\d+)\.html$")
    for a in soup.find_all("a", href=True):
        full = urljoin(f"https://help.fanruan.com/{product}/", a["href"].strip())
        pr = urlparse(full); m = pat.search(pr.path)
        if m and m.group(1) in did_set:
            a["href"] = f"{base}pages/doc-{m.group(1)}.html" + (("#" + pr.fragment) if pr.fragment else "")

def page_shell(cfg, nav_html, main_html, base=""):
    return ("<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{htmllib.escape(cfg.product)} 帮助文档</title><style>{HTML_CSS}</style></head><body>"
            f"<div id=\"nav\"><h2><a href=\"{base}index.html\">{htmllib.escape(cfg.product)} · 目录</a></h2>"
            "<div id=\"search-wrap\"><input id=\"search-box\" type=\"search\" "
            "placeholder=\"搜索标题 / 正文…\" autocomplete=\"off\">"
            "<div id=\"search-results\" hidden></div></div>"
            f"<div id=\"nav-tree\">{nav_html}</div></div>"
            f"<main>{main_html}</main>"
            f"<script>window.__BASE__={json.dumps(base)};</script>{HTML_JS}</body></html>")


def article_main(cfg, rec, did_set, base="../"):
    from bs4 import BeautifulSoup
    c = BeautifulSoup(rec["html"], "html.parser")
    for im in c.select("img.art-img"):
        im["src"] = f"{base}assets/" + im["data-img"]
        im["loading"] = "lazy"; im["decoding"] = "async"
        for a in ("data-img", "data-jpg", "class"):
            if im.has_attr(a):
                del im[a]
    for fig in c.select("figure.art-gif"):           # 静帧封面 + 「播放/停止」按钮，点击才加载 GIF
        gif = f"{base}assets/" + fig["data-gif"]; poster = f"{base}assets/" + fig["data-poster"]
        fig.clear()
        fig["class"] = "vplay"; fig["data-gif"] = gif
        if fig.has_attr("data-poster"):
            del fig["data-poster"]
        img = c.new_tag("img"); img["class"] = "vposter"; img["src"] = poster
        img["loading"] = "lazy"; img["decoding"] = "async"; img["alt"] = "动图静帧"
        btn = c.new_tag("button"); btn["type"] = "button"; btn["class"] = "vplay-btn"
        btn.string = "▶ 播放动图"
        fig.append(img); fig.append(btn)
    rewrite_links(c, cfg.product, did_set, base)
    for a in c.select("a[data-attach-local]"):        # 小附件 -> 本地副本，可离线下载
        a["href"] = f"{base}assets/" + a["data-attach-local"]; a["download"] = ""
        del a["data-attach-local"]
        if a.has_attr("data-attach-url"):
            del a["data-attach-url"]
    for a in c.select("a[data-attach-url]"):          # 大附件（未下本地）-> 官方在线直链
        a["href"] = a["data-attach-url"]
        a["target"] = "_blank"; a["rel"] = "noopener"
        del a["data-attach-url"]
    return f'<h1>{htmllib.escape(rec["title"])}</h1>{c}'


def build_landing(cfg, toc, present, base=""):
    arts = flatten_articles(toc)
    items = "".join(
        f'<li><a href="{base}pages/doc-{d}.html">{htmllib.escape(t)}</a></li>'
        for d, t in arts if d in present)
    return (f'<h1>{htmllib.escape(cfg.product)} 帮助文档（离线合集）</h1>'
            f'<p class="lead">共 {len(present)} 篇。左侧目录树可导航，顶部搜索框可搜<strong>标题与正文</strong>'
            f'（标题匹配优先，其次正文）；正文动图<strong>点击播放、再次点击停止并释放</strong>。</p>'
            f'<ul class="alist">{items}</ul>')


def stage_html(cfg):
    from bs4 import BeautifulSoup
    toc = json.loads(Path(cfg.toc).read_text(encoding="utf-8"))
    records = json.loads((cfg.base / "articles.json").read_text(encoding="utf-8"))
    did_set = all_dids(toc)
    site = cfg.base / "site"
    if site.exists():
        shutil.rmtree(site)
    (site / "assets").mkdir(parents=True, exist_ok=True)
    (site / "pages").mkdir(parents=True, exist_ok=True)
    for sub in ("img", "gif", "poster"):              # 不再有 video（已去掉 gif→mp4）
        src = cfg.opt / sub
        if src.exists():
            shutil.copytree(src, site / "assets" / sub, dirs_exist_ok=True)
    if (cfg.base / "files").exists():                 # 附件/示例数据，随站点带走
        shutil.copytree(cfg.base / "files", site / "assets" / "files", dirs_exist_ok=True)

    # 每篇单独成页放进 pages/（index 为入口，同窗口跳转）→ 浏览器每次只渲染一页的多媒体
    present = {r["did"] for r in records}
    search_idx, sizes = [], []
    for rec in records:
        did = rec["did"]
        page = page_shell(cfg, render_nav(toc, did, "../"), article_main(cfg, rec, did_set, "../"), base="../")
        fp = site / "pages" / f"doc-{did}.html"
        fp.write_text(page, encoding="utf-8")
        sizes.append(fp.stat().st_size)
        text = re.sub(r"\s+", " ", BeautifulSoup(rec["html"], "html.parser").get_text(" ", strip=True))
        search_idx.append({"t": rec["title"], "u": f"pages/doc-{did}.html", "x": text})

    # index 入口页（站点根，base=""）：导航 + 搜索 + 全部文章清单
    (site / "index.html").write_text(
        page_shell(cfg, render_nav(toc, None, ""), build_landing(cfg, toc, present, ""), base=""),
        encoding="utf-8")

    # 搜索索引：用 <script> 注入（file:// 下 fetch 会被 CORS 拦截），页面首次聚焦搜索框时才懒加载
    (site / "assets" / "search-index.js").write_text(
        "window.__SEARCH__=" + json.dumps(search_idx, ensure_ascii=False) + ";", encoding="utf-8")

    zip_path = shutil.make_archive(str(cfg.base / cfg.product), "zip", str(site))
    idx_kb = (site / "index.html").stat().st_size / 1024
    avg_kb = (sum(sizes) / len(sizes) / 1024) if sizes else 0
    sidx_kb = (site / "assets" / "search-index.js").stat().st_size / 1024
    print(f"[html] {len(records)} 篇 -> pages/doc-<did>.html（index 入口）；index {idx_kb:.0f}KB，"
          f"单页均 {avg_kb:.0f}KB，搜索索引 {sidx_kb:.0f}KB -> {site}")
    print(f"[html] 打包 -> {zip_path}")
    big = [records[i]["did"] for i, s in enumerate(sizes) if s > 8 * 1048576]
    if big:
        print(f"  ⚠ 这些页 >8MB，检查是否误内嵌了 base64（应外链）: {big}")

# ---------------- 阶段 3：合集 PDF ----------------

PDF_CSS = """
@page{size:A4;margin:1.6cm}
*{box-sizing:border-box}body{font-family:'Microsoft YaHei',sans-serif;color:#222;font-size:13px;line-height:1.7}
h1{font-size:22px;border-left:4px solid #2563eb;padding-left:10px}
img{max-width:100%;border:1px solid #eee;border-radius:4px}
table{border-collapse:collapse;margin:10px 0}td,th{border:1px solid #ccc;padding:4px 8px}
code,pre{background:#f3f4f6;border-radius:4px}pre{padding:10px;white-space:pre-wrap}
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
    records = json.loads((cfg.base / "articles.json").read_text(encoding="utf-8"))
    build = cfg.base / "build"; build.mkdir(parents=True, exist_ok=True)
    dist = cfg.base / "dist"; dist.mkdir(parents=True, exist_ok=True)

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

    # 合并 + 嵌套书签
    writer = PdfWriter(); start = {}; cur = 0
    for rec in records:
        did = rec["did"]
        if did not in per_pdf:
            continue
        start[did] = cur
        r = PdfReader(str(per_pdf[did]))
        for p in r.pages:
            writer.add_page(p)
        cur += len(r.pages)

    def avail(node):
        ids = []
        if node.get("type") == "article" and node.get("did") in start:
            ids.append(node["did"])
        for ch in node.get("children", []):
            ids += avail(ch)
        return ids

    def add_bm(node, parent):
        ids = avail(node)
        if not ids:
            return
        if node.get("type") == "article":
            writer.add_outline_item(node["title"], start[node["did"]], parent=parent)
        else:
            bm = writer.add_outline_item(node["title"], start[ids[0]], parent=parent)
            for ch in node.get("children", []):
                add_bm(ch, bm)
    for root in toc:
        add_bm(root, None)

    out = dist / f"{cfg.product}_合集.pdf"
    with open(out, "wb") as f:
        writer.write(f)
    print(f"[pdf] {cur} 页 -> {out}  ({out.stat().st_size/1048576:.1f}MB)")

# ---------------- main ----------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--product", required=True, help="产品 slug，如 dora/finebi/fineops/finereport")
    ap.add_argument("--base-dir", default=".", help="工作目录（toc.json 所在、产物输出处）")
    ap.add_argument("--toc", default=None, help="toc.json 路径（默认 <base>/toc.json）")
    ap.add_argument("--ffmpeg", default=None); ap.add_argument("--ffprobe", default=None)
    ap.add_argument("--edge", default=None, help="Edge/Chrome 可执行路径")
    ap.add_argument("--delay", type=float, default=0.4, help="每篇抓取间隔秒")
    ap.add_argument("--scrape", action="store_true"); ap.add_argument("--html", action="store_true")
    ap.add_argument("--pdf", action="store_true"); ap.add_argument("--all", action="store_true")
    cfg = ap.parse_args()
    cfg.base = Path(cfg.base_dir).resolve()
    cfg.opt = cfg.base / "opt"
    cfg.toc = cfg.toc or str(cfg.base / "toc.json")
    cfg.ffmpeg = detect(["ffmpeg"], cfg.ffmpeg)
    cfg.ffprobe = detect(["ffprobe"], cfg.ffprobe)
    cfg.edge = find_edge(cfg.edge)
    if cfg.all:
        cfg.scrape = cfg.html = cfg.pdf = True
    if not (cfg.scrape or cfg.html or cfg.pdf):
        print("指定 --scrape / --html / --pdf / --all 之一"); sys.exit(1)
    if (cfg.scrape or cfg.pdf) and not cfg.ffmpeg:
        print("找不到 ffmpeg，--ffmpeg 指定后重试"); sys.exit(1)

    if cfg.scrape:
        stage_scrape(cfg)
    if cfg.html:
        stage_html(cfg)
    if cfg.pdf:
        stage_pdf(cfg)
    print("DONE")

if __name__ == "__main__":
    main()
