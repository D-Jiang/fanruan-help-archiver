# -*- coding: utf-8 -*-
"""媒体优化（ffmpeg 压 GIF / 转 webp / 静帧 / 探尺寸 / 魔数校验）+ 附件下载。"""
import json, re, subprocess
from pathlib import Path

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
