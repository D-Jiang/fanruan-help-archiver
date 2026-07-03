# 给 Codex 的开场提示词（fanruan-help-archiver）

> 用法：把下面分隔线内的整段贴给 Codex。先替换 3 个占位符：
> - `<工具路径>`：`fanruan-help-archiver` 文件夹所在目录
> - `<product>`：产品 slug（dora / finebi / fineops / finereport / finedatalink …）
> - `<workdir>`：输出工作目录
>
> 以后要调整给 Codex 的指令，**只改本文件**即可。

---

你的任务：用 `fanruan-help-archiver` 这套现成工具，把帆软帮助平台 `https://help.fanruan.com/<product>/` 的整套文档做成**离线 HTML 单页站（SPA）**（一个 index.html 常驻外壳：左侧可折叠多级目录树（点篇名即在右侧切换正文、宽度可拖拽）+ 搜索框（标题/正文）+ 动图点击播放/再点停止 + 小示例数据可本地下载（大附件 >2MB 留官方直链），打包成一个 zip 便于传输）和/或**合集 PDF**（嵌套书签大纲 + 动图静帧标注 + 示例数据给官方下载链接）。

**工具位置**：`<工具路径>/fanruan-help-archiver/`
- `SKILL.md`：总说明与流程；`references/build-rules.md`：构建规则与禁止项；`references/fanruan-platform.md`：站点结构与各种坑；`scripts/`：脚本；`examples/dora/`：真实样例（完整目录树 + 两篇示范精简 toc，可先小跑验证）。

**先读** `SKILL.md` 和两个 `references/*.md`，严格按其中规则与禁止项执行。要点：素材一律外链 + `loading="lazy"`；HTML 是 SPA——`index.html` 常驻外壳（目录树用 `<details>` 可折叠多级、右缘拖拽调宽）+ 每篇正文导成 `assets/docs/doc-<did>.js` 片段，点目录树/搜索结果才懒加载注入右侧（每次只渲染一篇媒体），内链走 `#doc-<id>`；素材统一归 `assets/{img,gif,poster,files}/doc-<did>/` + `assets/search-index.js`；动图用「静帧封面 + 点击播放压缩 GIF、再点停止释放」，整套不用 `<video>`；不要把素材 base64 内嵌成单文件；页面初始不自动播放任何动图（这些会卡死弱机）；正文片段与搜索索引都用 `<script>` 注入（`file://` 下 `fetch` 被同源策略拦截）；复杂表格（合并单元格）保留原始 HTML 不转 markdown。

**环境**：Python（`requests beautifulsoup4 markdownify pypdf`）；出 PDF 还需系统 ffmpeg/ffprobe + Edge/Chrome。工作目录设为 `<workdir>`。

**第一步——先跟我（用户）对齐**：用一两句话说清你要做什么、大致怎么走、大概耗时，并**问我要哪种产出：只要 HTML / 只要 PDF / 两样都要**（不必默认都出）。据此选 `archive.py` 参数（`--scrape` 是两者共同前置，抓一次可复用；只要 HTML 时不依赖浏览器）：
- 只要 HTML → `--scrape --html`
- 只要 PDF → `--scrape --pdf`
- 两样都要 → `--all`

同时**问我动图（GIF）压缩档**（成品体积主要被 GIF 撑大）：默认 `fps10/宽1000/128色`（约原始一半、基本无损）；要更小就加 `--gif-fps 8 --gif-width 800 --gif-colors 64`（约 1/5，画质降）；装了 gifsicle 还能构建后 `gifsicle -O3 --lossy` 再压。默认不用加参数。

**执行流程**：
1. **取目录树（纯脚本，不用浏览器）**：
   `python <工具路径>/fanruan-help-archiver/scripts/archive.py --product <product> --base-dir <workdir> --fetch-toc`
   （真实端点在**站点根** `https://help.fanruan.com/core/data/jstree_<product>.json`，普通 requests 直接返回完整 JSON；`--scrape` 时 toc 缺失也会自动取。以前误以为"必须浏览器"，是因为 URL 多了 `/<product>/` 前缀 → 空/404。）正文页 `doc-view-N.html` 同样 requests 直接抓。
2. **构建**：
   `python <工具路径>/fanruan-help-archiver/scripts/archive.py --product <product> --base-dir <workdir> <按上面选的参数>`
   找不到 ffmpeg/Edge 时用 `--ffmpeg / --ffprobe / --edge` 显式指定。
   - **抓取可能超时（全量几十篇 + 素材压缩会超过 2 分钟命令窗口）**：`--scrape` 已做**断点续抓**——每抓完一篇就写回 `articles.json`，被打断也不丢；**重跑完全相同的命令**会自动跳过已抓篇目、只接着抓剩下的（不再重复请求/解析，第二程很快）。所以超时被打断是正常的，直接再跑同一条命令直到输出"累计 N/N 篇、无剩余"。
   - 想稳妥控制单次时长，加 `--limit K`（本次最多新抓 K 篇），反复跑 `--scrape --limit K` 把全量分批，每批都落在超时窗口内。`--html/--pdf` 是基于已抓数据的本地构建，通常很快。
3. **验收**（按 `SKILL.md` 的"验收"逐项核对）：HTML 是 SPA——`index.html` 外壳 + 正文片段 `assets/docs/`、任一片段 `<video>` 数为 0、目录树常驻可折叠多级且右缘可拖拽调宽、点篇名只换右侧正文（树不重载）、深链 `index.html#doc-<id>` 直达、点「▶ 播放动图」才加载、再点「■ 停止」释放、搜索框能搜标题与正文（标题命中优先）、示例数据能下载；PDF 无页眉页脚、无本地路径泄露、书签层级=目录树且点击跳转、动图为静帧带「动图·静帧」标注。

**产出**：`<workdir>/site/` + `<workdir>/<product>.zip`（HTML 离线站）；`<workdir>/dist/<product>_合集.pdf`（合集 PDF）。

开工前先简述计划、问我要哪种产出，再动手。
