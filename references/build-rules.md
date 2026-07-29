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
2. **单页应用（SPA）：常驻目录树 + 点节点懒加载注入正文片段**：正文分散为 `assets/docs/doc-<did>.js`，点一篇才注入 `#view`，切换时旧片段被替换、媒体随之卸载——浏览器每次只解析/解码当前一篇的图与动图，把"全站媒体一次性压在一页"这个根因直接消掉。
3. **GIF 用静帧封面 + 点击才加载、关闭即释放**：开局不下载、不解码任何动图，用户点了才加载那一个（现在是在放大层里播放），关闭即把动图节点从 DOM 移除、释放解码内存、停掉 CPU 循环。注意 **GIF 播放时比同内容 H.264 吃内存得多**（GIF 要持有解码后的整批帧位图），所以"每次只一篇 + 点击才放 + 关掉即放"三者配合，才把内存峰值压住。
4. **目录树常驻、构建期高亮**：树在 `index.html` 里渲染一次，永不重载；切篇时给当前 `a.art` 加 `active`、自动展开其祖先 `<details>`（无需运行时 `IntersectionObserver`）。

为什么必须外链、不能图省事 base64 合单文件：单文件的字节全在文件里，浏览器没法"用到才加载"，光解析+持有几十 MB 单页在弱机上就偏重；外链 + 正文片段按需注入才能让浏览器真正按需取用。SPA 外壳 + 懒加载片段 + ZIP 就是这套思路的落地形态。

## 共享资源优化流水线（ffmpeg）

对每张原图生成外部变体

- GIF → **压缩 GIF**（HTML 用，仍是动图、非视频）：**两遍 ffmpeg**（见 `archive.py` 的 `compress_gif`）——
  1. 生成调色板：`-vf "fps=10,scale='min(1000,iw)':-1:flags=lanczos,palettegen=max_colors=128:stats_mode=diff" pal.png`
  2. 套用调色板：`-i in.gif -i pal.png -lavfi "[0:v]fps=10,scale='min(1000,iw)':-1[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=5" -loop 0 out.gif`
  **为何两遍而非单次 `split[s0][s1]`**：单次 split 把每帧缓冲两遍（palettegen + paletteuse），大 GIF 峰值内存翻倍——实测一张 939KB/187帧 GIF 单次 **387MB** vs 两遍 **97MB**（产物同为 447KB），在内存受限（如 1.5GB agent）里两遍能避免 OOM。默认 fps10/宽1000/**128色**约为原始一半；`--gif-fps`/`--gif-width`/`--gif-colors` 可调更狠（fps8/800/64 ~1/5，画质降）。⚠️ **别改用 Pillow 逐帧压**：Pillow 把所有帧读进 Python 进程、保存动图又需全帧在内存，反而更吃内存（就是那个 1535MB OOM 的来源）。更极致压缩可外挂 gifsicle `--lossy`，见 ROADMAP。
- GIF → **静帧 PNG**：`-vf thumbnail -frames:v 1`（自动挑代表帧；HTML 当封面 poster + PDF 当静帧）
- 静态图 → **WebP**（HTML，限宽 1100 q72）/ **JPEG**（PDF，限宽 1600 q82）；不放大、保宽高比

## 附件 / 示例数据（可下载文件）

正文里带文件后缀的下载链接（`.xlsx` 示例数据、模板、压缩包等）按附件处理（识别与免登录直链规则见 `fanruan-platform.md`）。**体积规则（写死，见 `archive.py` 的 `ATTACH_LOCAL_MAX`，默认 2 MB）**：只把小文件（典型的示例数据）下到本地随包带走，大文件（模板/安装包/压缩包等）**不下载**、只留官方在线直链——否则成品体积会被大附件撑爆。

- **抓取**：边读边判大小（`download_capped` 绝不落地超阈值文件）——`≤2MB` 下到 `files/doc-<did>/` 并标 `data-attach-local`；`>2MB` 跳过不下。`data-attach-url`（官方直链）**总是**记上。
- **HTML 版**：有本地副本的 → `assets/files/...` + `download`，离线点击即下载；只有直链的（大附件）→ 官方在线直链（`target=_blank`，需联网）。
- **PDF 版**：一律改成官方直链外链 → 点开去官方服务器下载（PDF 装不下文件，只能跳转）。

## A. 单页应用（SPA：常驻目录树 + 点节点切正文 + 搜索）

**形态**：一个 `index.html` 作常驻外壳——左侧目录树 + 顶部搜索 + 右侧内容区 `#view`。正文**分片打包**成 `assets/docs/pack-<k>.js`（每 `DOCS_PER_PACK`(50) 篇一个），`__PACK__[did]` 定位；**点目录树/搜索结果才懒加载对应 pack**、注入 `#view`（顺带把该 pack 的几十篇缓存进 `__DOCS`）；切换文章时旧片段被替换、其媒体随之卸载，所以**每次只渲染一篇的图与动图**。像官方文档站：树常驻、不重载，只换正文。

**目录规范（site/）**，命名一律以 `did` 为稳定键（不用标题 slug，避免重名/特殊字符）：

```
site/
├─ index.html                       ← 常驻外壳：目录树 + 搜索 + 内容区(#view) + 拖拽手柄
└─ assets/
    ├─ docs/pack-<k>.js             ← 正文片段分片包（每 DOCS_PER_PACK 篇一个；window.__DOCS[did]=…）
    ├─ img/doc-<did>/<n>.webp       ← 静态图（WebP）
    ├─ gif/doc-<did>/<n>.gif        ← 压缩动图
    ├─ poster/doc-<did>/<n>.png     ← 动图静帧（封面）
    ├─ files/doc-<did>/<name>       ← 附件 / 示例数据
    └─ search-index.js              ← 搜索索引
```

片段注入根目录文档，故片段内**素材一律 `assets/…`、内链一律 `#doc-<id>`**（无相对前缀心智）。`index.html` 含目录树+落地清单，**KB 级、零 base64**，素材全部外链。

1. **目录树（常驻 + 懒渲染 + 按需展开，扛上千节点）**：树以**数据**形式注入 `window.__TREE__`（`category {t,c}`、`article {t,d}`、`separator {t,s:1}`），`#tree` 初始为空，由 JS 懒建——**只先建顶层**，更深层在展开/深链时才按需建该路径（避免上千节点一次性进 DOM）。**默认全折叠**：只有当前所看文章的祖先路径被自动展开（不再顶层默认展开一层——上千篇时那样一屏全是展开的分类）。`article → <a class="art" href="#doc-<did>" data-did>`；激活某篇时沿 `__TREE__` 找祖先路径，逐级 `open`+建子级并高亮。
2. **内容切换（hash 路由）+ 片段分片**：点篇名 → `#doc-<did>` → `hashchange` → 由 `__PACK__[did]` 找到 pack，懒加载 `assets/docs/pack-<k>.js`（file:// 下用 `<script>`，不能 `fetch`）→ 该 pack 的几十篇进 `__DOCS`，把点开那篇注入 `#view`。同 pack 内再点无需重载；深链 `index.html#doc-13` 直达；空 hash / 点标题回落地清单；文内 `#锚点` 交浏览器原生滚动。**分片是为上千篇降文件数**（一篇一文件 → 每 50 篇一个 pack）。
3. **静态图 = 统一画框 + 点击放大**：`<img class="art-img" src="assets/img/doc-<did>/<n>.webp" loading="lazy" decoding="async">`（外链 + 真懒加载是消除卡顿的关键）。**保留 `class="art-img"`**——CSS 靠它给统一画框（限高 460px、居中、浅边框；小图不拉伸保持原大小），JS 靠它挂放大。**例外**：官方正文里有图被 `<a>` 包着当跳转缩略图用（实测 400 篇里 43 处），那种**点了跳转、不放大**（否则同时触发跳转+放大），光标也给 `pointer`。
4. **动图 = 静帧封面 + 点击放大看动画 + 压缩 GIF**（**不用 `<video>`**）：
   ```html
   <figure class="vplay" data-gif="assets/gif/doc-<did>/<n>.gif">
     <img class="vposter" src="assets/poster/doc-<did>/<n>.png" loading="lazy" decoding="async" alt="动图静帧">
     <button type="button" class="vplay-btn">&#128269; 放大看动图</button>
   </figure>
   ```
   点击委托（委托在 `document` 上，注入新片段后仍生效）：点动图任意处 → 在**放大层**里加载并播放压缩 GIF；关闭放大层即卸载该 `<img>`（释放解码内存、停 CPU 循环）。**内存策略与旧的"内联播放/再点停止"等价**：开局不下载不解码任何动图，只在打开放大层时解码那一个。
5. **放大层（lightbox）**：静态图与动图共用。滚轮向光标处缩放 1×–8×；点空白/关闭钮/`Esc` 关闭并卸载图片。放大层 `position:fixed` 全屏遮罩。
6. **内链改写**：正文里 `https://help.fanruan.com/(<product>|dataagent)/doc-view-<id>.html` 且 id 在本套 → 改 `#doc-<id>`（SPA 路由）；指向**其它产品**（finebi/fineops/finereport…）的链接**保留外链**。注意有的产品站内链接用 `dataagent` 作 `dora` 别名路径，需一并识别。
7. **文章内小目录（仿官方 `.catalog`）**：注入正文后扫其 `h2/h3` 建右浮小目录（官方正文的标题**自带 `id`**，直接用；没有才补 `sec-<i>`），点击滚动、滚动时高亮当前节。标题 <2 个不显示。**显示与否按"实际可用空间"由 JS 判定**（视口 − 侧栏 − 250 ≥ 正文最小宽 560），不能用固定断点的 media query——侧栏可拖宽，固定断点挡不住重叠；显示时 `body.has-catalog` 让正文 `margin-right` 让位（小目录是 `fixed`、不占布局，不让位就会压住正文）。
8. **搜索（倒排索引 + CJK 二元分词，扛上千篇）**：构建期建**倒排索引** `window.__SIDX__ = {D:[[did,title],…], T:{token:[docIdx]}, B:{token:[docIdx]}}` 写进 `assets/search-index.js`（标题 `T`/正文 `B` 分开）。分词：ASCII 整词 + **CJK bigram**（二元），**构建端 Python 与查询端 JS 必须同一套**。首次聚焦才 `<script>` 懒加载（**file:// 下 `fetch` 被拦**）。查询：把输入同样分词 → 各 token 取 postings → **升序交集**（命中而非线性扫，1500 篇实测 ~0.015ms），输入**防抖**；`T` 命中（标题）在前、`B` 命中（正文）在后；`<2` 字或无 token 的查询退化为**标题子串扫**。结果**只显示标题**（为省体积不带正文摘要），点结果 → `#doc-<did>` 并在正文内高亮原始查询串。
9. **目录树宽度可调**：右缘 `#drag` 手柄拖拽改 `--navw`（CSS 变量，clamp 180–640px），`localStorage` 记忆，双击复位 300px。**拖动时只移动一条 `fixed` 参考线、松手才写 `--navw`**——`--navw` 同时驱动侧栏宽和正文 `margin-left`，实时改会让整篇正文+目录树每帧重排，大文章上肉眼可见卡顿。
10. **正文排版对齐官方**：`.content_1` 那套——14px/行高 24/色 `#334356`、链接 `#1C85E7`、h2 22px / h3 18px / h4 16px、表格 `th` 灰底 `#F7F7F7` + `td` padding 5/10 边框 `#DDD`。
11. **打包**：`shutil.make_archive("<product>", "zip", "site")` → 只发这一个 zip；解压双击 `index.html` 即用。

CSS / JS：是真前端资产 `scripts/assets/site.css` 与 `scripts/assets/site.js`（构建时由 `htmlsite.page_shell` 内联进 `index.html`）。**改样式/交互直接改这两个文件**；`site.js` 可 `node --check` 直接校验，其分词逻辑须与 `htmlsite.search_tokens` 保持一致。

## B. 合集 PDF

1. **渲染**：Edge/Chrome headless：`--headless=new --disable-gpu --no-first-run --user-data-dir=<独立临时> --print-to-pdf-no-header --print-to-pdf=<out> <file-uri>`；页边距用 CSS `@page{size:A4;margin:1.6cm}`。→ 无页眉页脚、无 `file:///` 本地路径泄露。
2. **静态图**：用 JPEG 压缩版（限宽 1600 q82）。
3. **动图**：静帧 + 右上「动图·静帧」角标 + 图注「⚠ 这是从原 GIF 动图中提取的静帧，完整动画请见 HTML 版」。
4. **超长图**：显示高 > 单页可用高（≈960px@96dpi，用 ffprobe 读尺寸估算 `内容宽680px × h/w`）时，图下加「长图较高，已跨页；完整图见 HTML 版」。**保持切开**（这类图可达 2–3 页高，缩进一页会糊）。
5. **合并书签**：pypdf 按 `toc.json` 顺序合并单篇 PDF + **嵌套书签大纲**：遍历 toc，`add_outline_item(title, 起始页, parent=父书签)`；分类/分隔节点也建书签，指向其下首篇文章起始页。
6. **目标**：~30–40MB。

## 验收标准

**HTML**
- `index.html` 外壳 **KB 级文本**、正文片段在 `assets/docs/`、素材 `assets/` 外链（任一片段 >8MB ＝多半误内嵌 base64，不合格）。
- `document.querySelectorAll('video').length` **= 0**（整套不用 video）。
- 切篇后只含当前篇媒体；动图未打开时 `performance.memory` 百 MB 级；**真机不卡死**。
- 点动图 → 放大层里播放压缩 GIF；关闭放大层后该 `<img>` 被卸载（内存回落）。
- 点静态图 → 放大层打开、滚轮可缩放；**被 `<a>` 包着的图点了跳转、不弹放大层**。
- 静态图懒加载（远处图 `img.complete=false`）；正文图有统一画框、超高图被限高、小图不被拉伸。
- 目录树**常驻**、可展开/折叠、多级嵌套；**初始全折叠**、只有当前篇祖先展开；点篇名只换右侧正文（树不重载），当前篇高亮；深链 `index.html#doc-<id>` 直达；站内链接走 `#doc-<id>`、他产品外链保留。
- 目录树右缘可**拖拽调宽**，宽度被记忆（刷新仍在），双击手柄复位；**拖动时正文不重排（只有参考线在动）、大文章上不卡**。
- 文章内小目录：标题≥2 时出现、点击滚到该节、滚动时当前节高亮；**任何侧栏宽度/视口下都不与正文重叠**（放不下就自动隐藏）。
- 搜索：标题与正文都能搜、**标题命中排在正文命中前**、点结果切正文并高亮；索引首次聚焦才加载。
- ZIP 解压后双击 `index.html` 离线可用、点树切正文、图与动图能放大、图正常显示。

**PDF**
- 无页眉页脚、无 `file:///`；~30–40MB。
- 书签层级=目录树、点击跳到各篇起始页。
- 超长图带"跨页提示"；动图为静帧带角标+图注。
