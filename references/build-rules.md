# 构建规则（权威 · HTML 与 PDF）

> 改动构建行为前先读本文件。所有规则都来自多轮真机验收，禁止项是踩过的坑。

## 实测性能基线（为什么是这套设计）

"多文件外链 + 懒加载 + 点击播放"这套形态，是从一次单文件全量版本的实测里得来的经验。当时把 51 篇全塞进一个 base64 单页、325 张图零懒加载、69 个 GIF 用 `<img>`/`autoplay` 同时播放，本地磁盘打开就出现：

| 指标 | 实测 | 说明 |
|---|---|---|
| 完整加载 | 5.06s | localhost 都要 5 秒，真实网络更糟 |
| 单页传输 | 252MB | 一次性全下 |
| 图片解码内存 | ≈3.5GB | 低配机崩标签页、真机前台直接卡死 |
| 懒加载 | 325 张 / 0 张 | 全部首屏加载 |
| GIF | 69 个 / 180MB / 最大 21.9MB | 同时解码持续吃 CPU |
| JS 堆 | 30.7MB | DOM 本身没问题——瓶颈全在图片 |

理解了"瓶颈在图片、不在代码"之后，三个设计选择就很自然，本规则已全部落实：

1. **图片外链 + `loading="lazy"`**：只加载视口附近的图，首屏从 252MB 降到几 MB、内存降一个数量级——这是消除卡顿最关键的一步。
2. **GIF 用静帧封面 + 点击播放外部 mp4**：开局不下载、不解码任何视频，用户点了才加载那一个，自然避开"几十个动图同时解码"。
3. **滚动高亮用 `IntersectionObserver`**：替代每次滚动对所有 section 调 `getBoundingClientRect()` 的强制重排。

为什么必须外链、不能图省事 base64 合单文件：单文件的字节全在文件里，浏览器没法"用到才加载"，即便去掉 autoplay，光解析+持有几十 MB 单页在弱机上仍偏重；外链才能让浏览器真正按需取用。多文件 + ZIP 就是这套思路的落地形态。

## 共享资源优化流水线（ffmpeg）

对每张原图生成外部变体

- GIF → **MP4**（HTML 用）：`-movflags +faststart -pix_fmt yuv420p -crf 30 -vf scale=trunc(iw/2)*2:trunc(ih/2)*2 -an`（H.264，全平台可播，体积比 GIF 小 ~10 倍）
- GIF → **静帧 PNG**：`-vf thumbnail -frames:v 1`（自动挑代表帧；HTML 当封面 poster + PDF 当静帧）
- 静态图 → **WebP**（HTML，限宽 1100 q72）/ **JPEG**（PDF，限宽 1600 q82）；不放大、保宽高比

## 附件 / 示例数据（可下载文件）

正文里带文件后缀的下载链接（`.xlsx` 示例数据、模板、压缩包等）按附件处理（识别与免登录直链规则见 `fanruan-platform.md`）：

- **抓取**：下载到本地 `files/doc-<did>/`，链接标记 `data-attach-local`（本地）+ `data-attach-url`（官方直链）。
- **HTML 版**：改成 `assets/files/...` 本地副本 + `download` 属性 → 离线点击即下载（HTML 能做，所以存本地）。
- **PDF 版**：改成官方直链外链 → 点开去官方服务器下载（PDF 装不下文件，只能跳转）。

单个 `index.html`：左侧目录树导航 + 右侧每篇一个 `<section id="doc-<did>">`，顺序按 `toc.json`。**纯文字+结构，~1–3MB，零 base64。**

1. **静态图**：`<img src="assets/img/doc-<did>/<n>.webp" loading="lazy" decoding="async" alt="">`（外链 + 真懒加载是消除卡顿的关键）
2. **动图 = 静帧封面 + 播放按钮 + 外部 mp4**：
   ```html
   <figure class="vplay" data-mp4="assets/video/doc-<did>/<n>.mp4">
     <img class="vposter" src="assets/poster/doc-<did>-<n>.png" loading="lazy" decoding="async" alt="动图静帧">
     <button type="button" class="vplay-btn">&#9654; 播放动图</button>
   </figure>
   ```
   点击委托 JS（外部 mp4 直接当 src，支持 range，无需 Blob）：
   ```html
   <script>
   document.addEventListener('click',function(e){
     var b=e.target.closest&&e.target.closest('.vplay-btn'); if(!b)return;
     var f=b.closest('.vplay'); if(!f||f.dataset.on)return; f.dataset.on='1';
     var v=document.createElement('video');
     v.src=f.dataset.mp4; v.controls=v.loop=v.muted=v.playsInline=v.autoplay=true; v.className='gifvid';
     var p=f.querySelector('.vposter'); if(p)p.style.display='none';
     b.remove(); f.classList.add('played'); f.appendChild(v); v.play().catch(function(){});
   });
   </script>
   ```
3. **导航高亮**：用 `IntersectionObserver` 观察各 `<section>`，进视口即高亮对应导航项。**只做高亮，不碰视频。**
4. **内链改写**：正文里 `https://help.fanruan.com/(<product>|dataagent)/doc-view-<id>.html(#锚点)?` 且该 id 在本套 → 改本地 `#doc-<id>`（保留锚点）；指向**其它产品**（finebi/fineops/finereport…，与本次 product 不同）的链接**保留外链**。注意有的产品文档里站内链接会用 `dataagent` 作为 `dora` 的别名路径，需一并识别。
5. **打包**：`shutil.make_archive("<product>", "zip", "site")` → 对外只发这一个 zip。

CSS（内联）：见 `scripts/archive.py` 里的 `HTML_CSS`。

## B. 合集 PDF

1. **渲染**：Edge/Chrome headless：`--headless=new --disable-gpu --no-first-run --user-data-dir=<独立临时> --print-to-pdf-no-header --print-to-pdf=<out> <file-uri>`；页边距用 CSS `@page{size:A4;margin:1.6cm}`。→ 无页眉页脚、无 `file:///` 本地路径泄露。
2. **静态图**：用 JPEG 压缩版（限宽 1600 q82）。
3. **动图**：静帧 + 右上「动图·静帧」角标 + 图注「⚠ 这是从原 GIF 动图中提取的静帧，完整动画请见 HTML 版」。
4. **超长图**：显示高 > 单页可用高（≈960px@96dpi，用 ffprobe 读尺寸估算 `内容宽680px × h/w`）时，图下加「长图较高，已跨页；完整图见 HTML 版」。**保持切开**（这类图可达 2–3 页高，缩进一页会糊）。
5. **合并书签**：pypdf 按 `toc.json` 顺序合并单篇 PDF + **嵌套书签大纲**：遍历 toc，`add_outline_item(title, 起始页, parent=父书签)`；分类/分隔节点也建书签，指向其下首篇文章起始页。
6. **目标**：~30–40MB。

## 验收标准

**HTML**
- `index.html` **1–3MB**（几十 MB＝又内嵌 base64，不合格）。
- 浏览器打开后 `document.querySelectorAll('video').length` **= 0**。
- `load` < 1.5s（本地）；滚动顺滑；多屏后 `performance.memory` 百 MB 级；**真机不卡死**。
- 点"▶ 播放动图"才创建并播放 `<video>`；不点不加载。
- 静态图懒加载（远处图 `img.complete=false`）。
- 导航树全项可点、滚动高亮；站内链接页面内跳转、他产品外链保留。
- ZIP 解压后双击 `index.html` 离线可用、动图能播、图正常显示。

**PDF**
- 无页眉页脚、无 `file:///`；~30–40MB。
- 书签层级=目录树、点击跳到各篇起始页。
- 超长图带"跨页提示"；动图为静帧带角标+图注。
