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

理解了"瓶颈在图片、不在代码"之后，几个设计选择就很自然，本规则已全部落实：

1. **图片外链 + `loading="lazy"`**：只加载视口附近的图，首屏从 252MB 降到几 MB、内存降一个数量级——这是消除卡顿最关键的一步。
2. **每篇文章各自一个 `pages/doc-<did>.html`，根目录 `index.html` 为入口、同窗口跳转**：浏览器每次只解析/解码当前一页的图与动图，把"全站媒体一次性压在一页"这个根因直接消掉。
3. **GIF 用静帧封面 + 点击播放、再点停止释放**：开局不下载、不解码任何动图，用户点了才加载那一个，再点把动图节点从 DOM 移除、释放解码内存、停掉 CPU 循环。注意 **GIF 播放时比同内容 H.264 吃内存得多**（GIF 要持有解码后的整批帧位图），所以"每页独立 + 点击才放 + 再点即放"三者配合，才把内存峰值压住。
4. **导航高亮在构建期定**：每页渲染时给当前文章的导航项加 `active` 类（多页架构下不需要运行时 `IntersectionObserver`）。

为什么必须外链、不能图省事 base64 合单文件：单文件的字节全在文件里，浏览器没法"用到才加载"，光解析+持有几十 MB 单页在弱机上就偏重；外链 + 每篇独立成页才能让浏览器真正按需取用。多文件 + ZIP 就是这套思路的落地形态。

## 共享资源优化流水线（ffmpeg）

对每张原图生成外部变体

- GIF → **压缩 GIF**（HTML 用，仍是动图、非视频）：`-vf "fps=12,scale='min(1100,iw)':-1:flags=lanczos,split[s0][s1];[s0]palettegen=stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=5" -loop 0`（降帧率/限宽 + 调色板重编，常减 50–80% 体积）
- GIF → **静帧 PNG**：`-vf thumbnail -frames:v 1`（自动挑代表帧；HTML 当封面 poster + PDF 当静帧）
- 静态图 → **WebP**（HTML，限宽 1100 q72）/ **JPEG**（PDF，限宽 1600 q82）；不放大、保宽高比

## 附件 / 示例数据（可下载文件）

正文里带文件后缀的下载链接（`.xlsx` 示例数据、模板、压缩包等）按附件处理（识别与免登录直链规则见 `fanruan-platform.md`）。**体积规则（写死，见 `archive.py` 的 `ATTACH_LOCAL_MAX`，默认 2 MB）**：只把小文件（典型的示例数据）下到本地随包带走，大文件（模板/安装包/压缩包等）**不下载**、只留官方在线直链——否则成品体积会被大附件撑爆。

- **抓取**：边读边判大小（`download_capped` 绝不落地超阈值文件）——`≤2MB` 下到 `files/doc-<did>/` 并标 `data-attach-local`；`>2MB` 跳过不下。`data-attach-url`（官方直链）**总是**记上。
- **HTML 版**：有本地副本的 → `assets/files/...` + `download`，离线点击即下载；只有直链的（大附件）→ 官方在线直链（`target=_blank`，需联网）。
- **PDF 版**：一律改成官方直链外链 → 点开去官方服务器下载（PDF 装不下文件，只能跳转）。

## A. 多文件 HTML 站（每篇独立页 + index 入口 + 搜索）

**目录规范（site/）**：根目录只放唯一入口 `index.html`；文章页全部收进 `pages/`；素材（含搜索索引）全部归 `assets/`。命名一律以 `did` 为稳定键（不用标题 slug，避免重名/特殊字符），各素材类型统一 per-doc 子目录：

```
site/
├─ index.html                       ← 唯一入口（导航 + 搜索 + 全部文章清单）
├─ pages/
│   └─ doc-<did>.html               ← 每篇正文页（导航 + 该篇正文）
└─ assets/
    ├─ img/doc-<did>/<n>.webp       ← 静态图（WebP）
    ├─ gif/doc-<did>/<n>.gif        ← 压缩动图
    ├─ poster/doc-<did>/<n>.png     ← 动图静帧（封面）
    ├─ files/doc-<did>/<name>       ← 附件 / 示例数据
    └─ search-index.js              ← 搜索索引
```

**相对路径**：每页注入 `window.__BASE__`＝"本页到站点根的前缀"（`index.html`→`""`，`pages/*.html`→`"../"`）。所有页面/素材链接统一写成 `base+"pages/…"`、`base+"assets/…"`，避免两套相对路径心智。导航项是真链接、点了**同窗口跳转**——浏览器每次只渲染一页的图与动图。每页**纯文字+结构、KB 级、零 base64**，素材全部外链。

1. **静态图**：`<img src="../assets/img/doc-<did>/<n>.webp" loading="lazy" decoding="async" alt="">`（页面在 `pages/` 下，素材用 `../assets/` 引用；外链 + 真懒加载是消除卡顿的关键）
2. **动图 = 静帧封面 + 播放/停止按钮 + 压缩 GIF**（**不用 `<video>`**）：
   ```html
   <figure class="vplay" data-gif="../assets/gif/doc-<did>/<n>.gif">
     <img class="vposter" src="../assets/poster/doc-<did>/<n>.png" loading="lazy" decoding="async" alt="动图静帧">
     <button type="button" class="vplay-btn">&#9654; 播放动图</button>
   </figure>
   ```
   点击委托 JS——首次点击插入 `<img>` 播放压缩 GIF，再次点击移除该 `<img>`、还原静帧（释放解码内存、停掉 CPU 循环）：
   ```html
   <script>
   document.addEventListener('click',function(e){
     var b=e.target.closest&&e.target.closest('.vplay-btn'); if(!b)return;
     var f=b.closest('.vplay'); if(!f)return;
     if(f.dataset.on){                                   // 再点 = 停止并释放
       var g=f.querySelector('.gifvid'); if(g)g.remove();
       var p=f.querySelector('.vposter'); if(p)p.style.display='';
       f.classList.remove('played'); delete f.dataset.on; b.innerHTML='&#9654; 播放动图'; return;
     }
     f.dataset.on='1';
     var img=document.createElement('img'); img.src=f.dataset.gif; img.className='gifvid'; img.decoding='async';
     var p=f.querySelector('.vposter'); if(p)p.style.display='none';
     f.classList.add('played'); b.innerHTML='&#9632; 停止'; f.appendChild(img);
   });
   </script>
   ```
3. **导航高亮**：构建期给当前页的导航项加 `class="active"`（多页架构，无需运行时观察）。
4. **内链改写**：正文里 `https://help.fanruan.com/(<product>|dataagent)/doc-view-<id>.html(#锚点)?` 且该 id 在本套 → 改本地 `<base>pages/doc-<id>.html`（保留锚点）；指向**其它产品**（finebi/fineops/finereport…，与本次 product 不同）的链接**保留外链**。注意有的产品文档里站内链接会用 `dataagent` 作为 `dora` 的别名路径，需一并识别。
5. **搜索**：构建期把每篇 `{t:标题, u:pages/doc-<did>.html, x:正文纯文本}`（`u` 为站点根相对路径）写进 `assets/search-index.js`（`window.__SEARCH__=[…]`）。搜索框在**首次聚焦时用 `<script>` 懒加载** `<base>assets/search-index.js`——**`file://` 下 `fetch` 读兄弟文件会被同源策略拦截，必须用 `<script>`**。排序：**标题命中在前、正文命中在后**（正文结果带摘要）；点结果跳到 `<base>+u?q=<词>`，目标页据 `?q=` 高亮正文并滚动到首个命中。
6. **打包**：`shutil.make_archive("<product>", "zip", "site")` → 对外只发这一个 zip；解压双击 `index.html` 即用。

CSS / JS（内联）：见 `scripts/archive.py` 里的 `HTML_CSS` 与 `HTML_JS`。

## B. 合集 PDF

1. **渲染**：Edge/Chrome headless：`--headless=new --disable-gpu --no-first-run --user-data-dir=<独立临时> --print-to-pdf-no-header --print-to-pdf=<out> <file-uri>`；页边距用 CSS `@page{size:A4;margin:1.6cm}`。→ 无页眉页脚、无 `file:///` 本地路径泄露。
2. **静态图**：用 JPEG 压缩版（限宽 1600 q82）。
3. **动图**：静帧 + 右上「动图·静帧」角标 + 图注「⚠ 这是从原 GIF 动图中提取的静帧，完整动画请见 HTML 版」。
4. **超长图**：显示高 > 单页可用高（≈960px@96dpi，用 ffprobe 读尺寸估算 `内容宽680px × h/w`）时，图下加「长图较高，已跨页；完整图见 HTML 版」。**保持切开**（这类图可达 2–3 页高，缩进一页会糊）。
5. **合并书签**：pypdf 按 `toc.json` 顺序合并单篇 PDF + **嵌套书签大纲**：遍历 toc，`add_outline_item(title, 起始页, parent=父书签)`；分类/分隔节点也建书签，指向其下首篇文章起始页。
6. **目标**：~30–40MB。

## 验收标准

**HTML**
- 每页 **KB 级文本**、素材 `assets/` 外链（任一页 >8MB ＝多半误内嵌 base64，不合格）。
- 任一页 `document.querySelectorAll('video').length` **= 0**（整套不用 video）。
- 每页 `load` < 1.5s（本地，只含本页媒体）；动图未播时 `performance.memory` 百 MB 级；**真机不卡死**。
- 点"▶ 播放动图"才插入 `<img>` 播放压缩 GIF；再点"■ 停止"移除该 `<img>`、还原静帧（内存回落）。
- 静态图懒加载（远处图 `img.complete=false`）。
- 根目录只有 `index.html` 一个页面、文章页都在 `pages/`、素材都在 `assets/`；`index.html` 入口可达、导航树全项可点、点击/搜索结果**同窗口跳转**到对应页、当前页高亮；站内链接跳到对应 `pages/doc-<id>.html`、他产品外链保留。
- 搜索：标题与正文都能搜、**标题命中排在正文命中前**、点结果跳转并高亮；索引首次聚焦才加载。
- ZIP 解压后双击 `index.html` 离线可用、动图能播能停、图正常显示。

**PDF**
- 无页眉页脚、无 `file:///`；~30–40MB。
- 书签层级=目录树、点击跳到各篇起始页。
- 超长图带"跨页提示"；动图为静帧带角标+图注。
