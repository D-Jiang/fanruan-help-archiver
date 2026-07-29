---
name: fanruan-help-archiver
description: >-
  抓取帆软帮助平台(help.fanruan.com)某个产品的整套文档,产出"带常驻可折叠目录树、可搜索、图片与动图可点击放大的离线 HTML 单页站(SPA,点目录树即在右侧切换正文)"和"带书签大纲的合集 PDF"。
  适用于 dora / finebi(FineBI 7.X) / finebi6.X(FineBI 6.X) / fineops / finereport / finedatalink 等所有 help.fanruan.com/<product>/ 下的产品——它们共用同一套
  ExtJS 目录树 + doc-view 页面结构。只要用户提到要"把帆软文档/help.fanruan.com 的文档下载、离线化、导出成 HTML 或 PDF、
  做成离线手册、抓取整套帮助文档、合成一个 PDF/HTML",就使用本 skill,即使没明确说"skill"或具体产品名。也适用于在这些站点
  之上更新/重建已有的离线文档包。
---
# 帆软帮助平台文档离线化（HTML 站 + 合集 PDF）

把 `https://help.fanruan.com/<product>/` 整套文档抓下来，**严格按站点左侧目录树的顺序与层级**，产出两份成品：

1. **离线 HTML 单页站（SPA）**：一个 `index.html` 作常驻外壳（左侧目录树 + 顶部搜索 + 右侧内容区）；正文**分片打包**成 `assets/docs/pack-<k>.js`（每 50 篇一个，降文件数），**点目录树/搜索结果才懒加载对应 pack 注入**右侧（每次只渲染一篇媒体）。目录树**常驻、多级嵌套、默认全折叠**（只展开当前篇的祖先路径），**右缘可拖拽调宽**并记忆；正文排版**对齐官方**；文章内有**右浮小目录**（h2/h3，滚动高亮当前节）；图片有**统一画框**、**点击放大 + 滚轮缩放**，GIF 动图同样**点击在放大层里播放**（关闭即释放内存）；搜索标题与正文（标题优先）；内链走 `#doc-<id>`。素材统一在 `assets/{img,gif,poster,files}/doc-<did>/` + `assets/search-index.js`。
2. **合集 PDF**，按目录树顺序合并、带**嵌套书签大纲**；动图用静帧 + 「动图·静帧」标注。

这套结构对 help.fanruan.com 下**所有产品通用**（dora/finebi/finebi6.X/fineops/finereport…），只需换 `<product>` slug。

## 开始前：先跟用户说清，并让用户选要哪种产出

动手前先用一两句话告诉用户你要做什么、大概怎么走，要先让用户选择下载哪个产品的离线文档包（dora / FineBI 7.X（slug `finebi`）/ FineBI 6.X（slug `finebi6.X`）/ fineops / finereport / finedatalink；**`--product` 传 slug，不是 "finebi7.x" 那种写法，否则取树会 404**），并**让用户选只要 HTML、只要 PDF、还是两样都要**——不必默认都出。含动图的产品，成品体积主要被 GIF 撑大。**动手前顺便提示用户选压缩档**（默认即可，想更小再调）：

> 我会先抓取该产品的目录树和全部文章（含图片、动图、示例数据文件），再按你选的产出：
>
> - **HTML 离线站（SPA）**：常驻可折叠目录树（点篇名即在右侧切换正文、宽度可拖拽）、可搜索标题与正文、图片与动图点击放大（滚轮缩放）、小示例数据可本地下载（大附件 >2MB 留官方直链，免得包太大），打包成一个 zip 方便传输；
> - **合集 PDF**：按目录顺序合并、带书签大纲，动图用静帧、示例数据给官方下载链接。
>   抓取约几分钟（看文章数和图片量），构建再几分钟。你要 HTML、PDF、还是两样都要？
> - 选择 html 的，如果包含大量 gif 动图会极大影响最终 html 的体积，你更倾向于什么比例的压缩。

你要按用户的选择决定 `archive.py` 的参数（`--scrape` 是两者共同前置，抓一次即可复用）：


| 用户想要  | 命令                                                               |
| --------- | ------------------------------------------------------------------ |
| 只要 HTML | `archive.py --product <slug> --base-dir <workdir> --scrape --html` |
| 只要 PDF  | `archive.py --product <slug> --base-dir <workdir> --scrape --pdf`  |
| 两样都要  | `archive.py --product <slug> --base-dir <workdir> --all`           |

（已经抓过一次后想补另一种，直接 `--html` 或 `--pdf` 即可，不用重抓。PDF 还需 ffmpeg + Edge/Chrome；只要 HTML 时不依赖浏览器。）

动图会压缩后放进离线包。默认档约为原始一半、画质基本无损；想让包更小可以更狠一点（画质会降）。用默认还是更小？

- **默认（推荐）**：`fps10 / 宽1000 / 128 色` ≈ 原始一半。
- **更小**：加 `--gif-fps 8 --gif-width 800 --gif-colors 64`，约到原始 1/5，画质明显下降。
- **极致**：系统若装了 `gifsicle`，可在构建后对 `assets/gif/**.gif` 再跑 `gifsicle -O3 --lossy=80 --colors 128 -b`（有损，常再省 30–60%）。

默认不用加参数；用户要更小就把对应 `--gif-*` 加到 `--scrape` 命令上（压缩发生在抓取阶段）。

### 已生成过 HTML 后，想换 GIF 压缩比率（不重新抓取）

用户已抓过、也生成过 HTML，之后又想**换个 GIF 压缩比率**时，**不必重抓**——GIF 压缩本在 `--scrape` 里做，但重跑 `--scrape` 会跳过已抓文章（不会重压）。改用 `--recompress-gif`：从保留的 `raw/` 原图按新 `--gif-*` 参数重压 `opt/gif/`（覆盖旧的），再跑 `--html` 用新 GIF 重建站点：

```
python scripts/archive.py --product <slug> --base-dir <workdir> \
    --recompress-gif --gif-fps 8 --gif-width 800 --gif-colors 64 --html
```


> 前提：`raw/` 原图还在（抓取时保留、`.gitignore` 不删）。若只留了成品、`raw/` 已删，则只能重新 `--scrape`。PDF 用静帧、与 GIF 压缩比率无关，无需重建。

### 已有离线包，想跟上官方更新（增量）

**重跑 `--scrape` 不会重抓已抓过的篇**（那是断点续抓的设计），所以官方改了文章，离线包不会跟着变。要跟上官方更新用 `--refresh`：

```
python scripts/archive.py --product <slug> --base-dir <workdir> --refresh --html
```

逐篇比对原文指纹（`src_hash`）：**未变的篇只花一次页面请求就跳过**（不重下图、不重压 GIF），**变了的才重建**，官方新增的篇正常抓，官方已删的篇随之从 `articles.json` 清掉。跑完接 `--html`（和/或 `--pdf`）重建产物。首次对老产物跑 `--refresh` 会因为没有 `src_hash` 而全部重建一次，之后才增量。

## 为什么这么设计（务必先读，是血泪教训）

这些坑都实测踩过，脚本已规避，改动时别破坏：

- **目录树 JSON** 在站点根：`https://help.fanruan.com/core/data/jstree_<product>.json`，不是 `/<product>/core/...`。正确 URL 可用 `requests` 直接取到完整 JSON，无需浏览器。正文页 `doc-view-N.html` 也是服务端渲染，`requests` 可直接抓。
- **正文图片是 jQuery lazyload**：`<img>` 的 `src` 是占位图 `/core/style/lod.png`，**真实地址在 `data-original`**。读错就全抓成占位图。
- **GIF 体积巨大**（单篇可十几 MB，单个可达 20MB+）。→ HTML 里把原 GIF **压缩**后外链（降分辨率/帧率 + 调色板重编，仍是动图、非视频）、**点击才在放大层里播放、关闭即从 DOM 移除释放解码内存**；PDF 里转静帧。GIF 播放时比 H.264 吃内存得多，所以靠"每次只一篇 + 点击才放 + 关掉即放"三层把内存压住。
- **SPA + 正文片段分片按需注入**（`index.html` 常驻外壳 + `assets/docs/pack-<k>.js` 懒加载）：点一篇才载其 pack 注入、切换时旧片段被替换、媒体随之卸载，浏览器每次只解析/解码当前一篇——控住本地内存最有效的一招。
- **搜索索引用 `<script>` 注入、不用 `fetch`**：本地 `file://` 下 `fetch` 同源策略会拦截读取兄弟文件，`<script src>` 不受限；索引在首次聚焦搜索框时才懒加载。
- **绝不**把素材 base64 内嵌成单文件（51MB 单文件会卡死弱机），**绝不**让页面初始自动播放任何动图/视频（点击才放、再点释放），整套**不再使用 `<video>` 元素**。详见 `references/build-rules.md`。

## 流程总览

```
①取目录树        → archive.py --fetch-toc （纯 requests，无需浏览器）→ toc.json
②抓正文+图(脚本)  → archive.py --scrape  （toc 缺失会自动先取；--refresh 跟上官方更新）
③优化素材         → gif→压缩gif+静帧, png→webp/jpeg (archive.py 内置)
④建 HTML 站+ZIP   → archive.py --html （SPA 外壳 index.html + 正文片段 assets/docs/ + 搜索索引）
⑤建合集 PDF       → archive.py --pdf  （超 --pdf-max-mb 按顶层分类分卷；⚠该分卷未验证）
```

`toc.json` 是骨架：排序、PDF 书签层级、HTML 侧边栏全部以它为准。**全流程纯脚本，不再需要浏览器**（`archive.py --product <slug> --base-dir <workdir> --all` 一条命令从取树到成品）。

### 步骤 ① 取目录树（纯 requests）

```
python scripts/archive.py --product <slug> --base-dir <workdir> --fetch-toc
```

**站点根** `https://help.fanruan.com/core/data/jstree_<slug>.json`（**不是** `/<product>/core/...`——后者返回空/404，这正是过去误以为"必须浏览器"的原因，详见 `references/fanruan-platform.md`）。该端点对普通 `requests` 直接返回完整 JSON，无需 cookie/浏览器。`--scrape` 时若 `toc.json` 不存在也会自动取。

> 极端退路（某产品端点异常时）：浏览器里读 ExtJS 内存模型（`Ext.ComponentMgr.all` 找 `getRootNode()`，递归 `childNodes`，`node.attributes` 有 `text/href/did`），存 `raw_tree.json` 后 `python scripts/build_toc.py raw_tree.json toc.json`。正常情况用不到。

### 步骤 ②–⑤ 抓取与构建（纯脚本）

`scripts/archive.py` 是端到端构建器，参数化产品与目录。常用：

```
python scripts/archive.py --product dora --base-dir <工作目录> --all
# 或分步： --scrape   只抓正文+图+优化素材（断点续抓，见下）
#          --html     只建 HTML 站 + 打 ZIP
#          --pdf      只建合集 PDF
```

脚本会自动探测 `ffmpeg`/`ffprobe` 与 Edge；找不到时用 `--ffmpeg` / `--edge` 显式指定。依赖：`requests beautifulsoup4 markdownify pypdf`（PDF 还需系统装 ffmpeg 与 Chromium 系浏览器；可选 `pymupdf` 做验收抽页）。

**抓取会很慢、可能超时（全量几十篇 + 素材压缩常超 2 分钟）——`--scrape` 已做断点续抓**：每抓完一篇就原子写回 `articles.json`，被打断也不丢；**重跑同一命令**会跳过已抓篇目、只接着抓剩下的（不再重复请求/解析）。若在受命令超时限制的环境（如某些自动化执行器）里跑，被打断属正常，直接再跑同一条命令直到"累计 N/N 篇、无剩余"。也可用 `--limit K` 把全量分多批（每批最多新抓 K 篇），让每次都落在超时窗口内。**上千篇产品**想提速可加 `--jobs N`（并发抓取+编码，请求仍按 `--delay` 全局节流）——但**并发成倍吃内存**（每 worker 可能跑一遍 GIF 两遍压 ~100MB），**内存受限的环境（如 1.5GB agent）保持 `--jobs 1` 或 2**，别贪多导致 OOM。`--html/--pdf` 是本地构建，通常很快。

## 产物目录结构（多次构建也不乱）

一个 `--base-dir` 可以放多个产品；**每个产品自成一个独立命名空间**：

```
<base-dir>/<product>/          ← 换产品不会互相覆盖
├── cache/                     ← 抓取缓存：可复用、别手动动
│   ├── toc.json  articles.json  failures.json
│   ├── raw/  opt/  files/  pdf-pages/
├── site/                      ← 最近一次 --html 的可浏览站点（覆盖式；丢了从 zip 解开）
└── releases/<label>/          ← 每次构建的交付留底
    ├── <product>_<label>.zip  <product>_合集[_卷N].pdf   ← zip 名带 label，拷出去也自描述
    └── build-info.json        ← 时间/篇数/GIF 档/PDF 卷数 —— 回答"这是哪次建的"
```

- **留底默认按时间戳**（`20260717-143205`）每次构建新建一份；`--keep N`（默认 3）只保留最近 N 份**自动**留底，多余的删掉并逐条打印（每份可达数 GB，不静默删）。`--keep 0` 关闭清理。
- **`--label <名字>`** 给留底命名（如 `--label 快速入门专题`、`--label 全量-低压缩`）。**命名的留底永不被自动清理**——想长期留着就给它起名字。
- 同一条命令里的 `--html` 与 `--pdf` 落进**同一份**留底；分两次跑想合并到一处就传同一个 `--label`。
- `site/` 与 zip 是同一份内容（finebi6.X 实测 1.1G + 991M），所以 site 只留最新一份、不进留底。

> **为什么每产品要独立一层**（血泪）：曾在同一个扁平目录先建 finedatalink、再建 finebi6.X，结果 `articles.json`/`toc.json`/`site/` 被静默覆盖，只有按产品命名的 zip 幸存，造成"两个包都在"的假象，实则前者数据已丢。现在结构上不可能了。

## 关键文件指引

- `references/build-rules.md` — **权威构建规则**（HTML/PDF 全部细则、禁止项、验收标准）。改动行为前先读它。
- `references/fanruan-platform.md` — 站点结构详解（ExtJS 树、jstree JSON、data-original、`content_1.wordcut` 正文容器、URL 规律、各产品 slug），换产品或排查抓取问题时读它。
- `scripts/build_toc.py` — 原始 jstree JSON 文件 → 嵌套 `toc.json`（退路/独立用；正常直接 `archive.py --fetch-toc` 取树，同一套转换逻辑已内置）。
- `scripts/` 端到端构建器（按流水线阶段分模块，均平级同目录、绝对 import，靠 `python scripts/archive.py` 直接跑）：
  - `archive.py` — **CLI 入口**：只做参数解析 + `cfg` 路径装配 + 按序调各 stage。想加命令行开关/改调度看这里。
  - `common.py` — 工具探测（ffmpeg/Edge）、原子写、**输出目录布局与留底轮转**（`release_dir`/`prune_releases`/`build-info`）。
  - `toc.py` — 取 jstree、转 `toc`、`flatten_articles`/`all_dids`。
  - `media.py` — ffmpeg 压 GIF（两遍法）/转 webp/静帧、`sniff_image` 魔数校验、附件 `download_capped`。
  - `scrape.py` — 阶段1 抓取：`scrape_article` + `stage_scrape`（断点续 / `--jobs` / `--refresh`）。
  - `htmlsite.py` — 阶段2 HTML SPA + ZIP：目录树数据、倒排搜索、`page_shell`/`article_main`/`stage_html`。
  - `pdfbook.py` — 阶段3 合集 PDF：单篇 print-to-pdf → pypdf 合并 + 嵌套书签 + 分卷（分卷未验证）。
  - `assets/site.css`、`assets/site.js`、`assets/pdf.css` — **离线站/PDF 的前端样式与交互**（构建时内联进产物）。**改样式或前端逻辑直接改这三个文件**，Python 侧不用动；`site.js` 可用 `node --check` 直接校验。`site.js` 的分词逻辑须与 `htmlsite.search_tokens` 保持一致。
- `examples/` — 真实样例：`dora/toc.json`（Dora 实跑的完整 51 篇目录树，可直接喂 `archive.py` 跑全量，也是"正确 toc 长什么样"的参照）、`dora/toc-demo-2.json`（两篇示范精简 toc，几十秒端到端验证整条链路）、`README.md`（Dora 参考运行的结论与复现命令）。换产品或验证链路时先看它。

## 验收（务必真机验证，需检查性能）

构建完按 `references/build-rules.md` 的"验收标准"逐项核对，重点：

- HTML：`index.html` 外壳 + 正文片段 `assets/docs/`、素材 `assets/` 外链（片段 >8MB 多半误内嵌 base64，不合格）；`document.querySelectorAll('video').length` **=0**（整套不用 video）；目录树**常驻、多级嵌套、初始全折叠、只展开当前篇祖先、右缘可拖拽调宽并记忆（拖动时正文不重排）**；点篇名只换右侧正文（树不重载）、当前篇高亮；深链 `index.html#doc-<id>` 直达；点图/动图弹放大层、滚轮可缩放、关闭即释放（被 `<a>` 包的图点了跳转而非放大）；文章内小目录**不与正文重叠**；搜索框能搜标题与正文、**标题匹配排在正文匹配前**、点结果切正文并高亮。
- PDF 无页眉页脚、无 `file:///` 路径泄露；书签层级=目录树、点击跳转正确、页面内超链可跳转；动图为静帧带标注。

## 版本与留底

留底已由脚本自动做（见上「产物目录结构」）：每次构建在 `<base-dir>/<product>/releases/<label>/` 留下 zip + 合集 PDF + `build-info.json`，无需手动复制备份；想长期保留某一份就用 `--label` 给它命名（命名的不会被 `--keep` 清掉）。

若把工作目录纳入 git：`.gitignore` 排除可再生的大目录（`*/cache/ */site/ */releases/`），只提交脚本与规则 md。
