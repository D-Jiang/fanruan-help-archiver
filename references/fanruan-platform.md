# 帆软帮助平台结构详解（抓取层）

`help.fanruan.com` 下各产品文档共用同一套技术栈：**ExtJS 3 目录树 + jQuery lazyload + 服务端渲染正文**。换产品只需换 `<product>` slug。

## 产品 slug（URL 路径段）

| 产品                 | slug                                         | 首页                                   |
| -------------------- | -------------------------------------------- | -------------------------------------- |
| Dora / Data Agent    | `dora`（站内链接有时用别名 `dataagent`） | https://help.fanruan.com/dora/         |
| **FineBI 7.X** | `finebi`                                   | https://help.fanruan.com/finebi/       |
| **FineBI 6.X** | `finebi6.X`                                | https://help.fanruan.com/finebi6.X/    |
| FineReport           | `finereport`                               | https://help.fanruan.com/finereport/   |
| FineOps              | `fineops`                                  | https://help.fanruan.com/fineops/      |
| FineDataLink         | `finedatalink`                             | https://help.fanruan.com/finedatalink/ |

> **版本即 slug**：同一产品的不同大版本是**不同的 slug**（独立的一套文档），不是同一套里的开关。FineBI 尤其要注意区分——`finebi` = **7.X**（首页有「您正在浏览 7.X，点击跳转 6.X」的提示），`finebi6.X` = **6.X**；更老的 5.1/5.0/4.1/4.0 也各有 slug。抓哪个版本就传哪个 slug（`--product finebi` 或 `--product finebi6.X`）。slug 里允许有点号/大写（如 `finebi6.X`），脚本对 slug 做了 `re.escape`，不受影响。
>
> 换产品/版本时，jstree 文件名就是 `jstree_<slug>.json`（`finebi6.X` → `jstree_finebi6.X.json`，已验证）。`archive.py --fetch-toc --product <slug>` 直接取；取回是完整 JSON 即 slug 正确，返回空/404 就是 slug 不对。

## 目录树

- **数据源（关键：在站点根 `/core/`，不是 `/<product>/core/`）**：`GET https://help.fanruan.com/core/data/jstree_<product>.json`。该端点对**普通 requests 直接返回完整 JSON**，无需 cookie/浏览器/特殊头（给个正常 UA 即可）。`archive.py` 的 `fetch_toc()` 就是这么取的：`--fetch-toc`（或 `--scrape` 时 toc 缺失会自动取）。**取目录树不再需要浏览器。**
- **退路**（万一某产品端点异常）：浏览器里读 ExtJS 内存模型——
  ```js
  let tp; Ext.ComponentMgr.all.each(c=>{ if(c.getRootNode&&c.getRootNode()) tp=c; });
  // 递归 tp.getRootNode().childNodes；每个 node.attributes 有 text / href / did
  ```
- **节点字段**：`text`（标题，可能含 HTML 需清洗）、`did`（文档号）、`href`（`doc-view-<did>.html`，分类/分隔节点无 href）、`children`（嵌套=层级）、`leaf`。
- **节点类型**：有 `href` 的是 **article**；无 href 的纯文字分组是 **category**；形如 `————xxx————` 的是 **separator**。category/separator 在 PDF 书签和 HTML 侧边栏里仍作为**层级**保留。
- **顺序**：以树的遍历顺序为准，**不要用 doc-view 的数字大小排序**（数字与目录顺序无关）。

## 正文页

- **URL**：`https://help.fanruan.com/<product>/doc-view-<did>.html`，**服务端渲染，curl/requests 直接能抓**（不必用浏览器）。
- **标题**：页面 `<h1>`。
- **正文容器**：`div.content_1.wordcut`（也可能只有 `.content_1`）。取其内部 HTML，丢弃 `<script>/<style>`。
- **图片懒加载（关键坑）**：正文 `<img>` 的 `src` 是占位图 `/core/style/lod.png`，**真实地址在 `data-original`**。用 `urljoin(page_url, data-original)` 补全。GIF 路径形如 `/<product>/uploads/YYYYMMDD/xxxxx.gif`。图片**无防盗链**，直接 GET 即可。
- **内部链接**：正文里指向其它文章是绝对 URL（含锚点 `#xxx`）；同站可能用 `dataagent` 作为 `dora` 别名路径；也常有指向**其它产品**（finebi/fineops…）的链接——那些保留外链。

## 附件 / 示例数据（下载文件）

部分文章带可下载的"示例数据"（如 `.xlsx` 数据集、模板、压缩包），是**正文里带文件后缀的 `<a>` 链接**（不是底部 `.fj_list` 附件组件——那个 Dora 里多为空且 JS 动态加载，curl 取不到）。

- **下载链接形如**：`.../<product>/doc-download-/<product>/uploads/file/YYYYMMDD/<名>.xlsx`。
- **坑**：`doc-download-` 这个端点**需要登录**（直接 GET 返回"请先登录"的 HTML，不是文件）。
- **真实文件在去掉 `doc-download-` 前缀的直链**（免登录可下）：`https://help.fanruan.com<去掉doc-download-后的绝对路径>`，即 `.../<product>/uploads/file/.../<名>.xlsx`。`archive.py` 的 `direct_download_url()` 就做这个转换。
- **处理（已实现于 archive.py）**：抓取时按扩展名识别这类链接，按体积分流（写死 `ATTACH_LOCAL_MAX`，默认 2MB）——`≤2MB` 下直链到 `files/doc-<did>/`（标 `data-attach-local`），`>2MB` 不下、只留 `data-attach-url`；**HTML 版**小文件改成 `assets/files/...` 本地副本（`download` 可离线下载）、大文件用官方在线直链（`target=_blank`）；**PDF 版**一律官方直链（点开去官方下载，因为 PDF 装不下文件）。
- 若某产品附件只在 `.fj_list`（JS 加载）、正文无下载链接，需在浏览器步骤里读取其渲染后的直链再喂给脚本。

## 复杂表格

部分文章有 rowspan/colspan 合并单元格的表格，markdownify 转 markdown 会错位。→ HTML/PDF 渲染时**保留原始 HTML 表格**，不要转成 markdown 表格再渲染。

## 已知规模参考（各产品文章数，来自 jstree，2026-06）

| 产品                 | 文章数          | 备注                        |
| -------------------- | --------------- | --------------------------- |
| dora                 | ~58             | 69 个 GIF（最大单个 ~22MB） |
| fineops              | ~211            |                             |
| finedatalink         | ~974            |                             |
| **finebi**7.X  | **~1262** | 上千篇                      |
| **finebi6.X**  | **~1370** | 上千篇                      |
| **finereport** | **~2414** | 最大                        |

上千篇的产品（finebi/finereport）务必注意：抓取节流（每篇 0.3–1s）+ **断点续 `--limit` 分批**、磁盘/成品体积、PDF 阶段耗时（见 `../ROADMAP.md`）。数字随官方更新会变，以 `--fetch-toc` 实取为准。
