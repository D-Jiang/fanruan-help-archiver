# 帆软帮助平台结构详解（抓取层）

`help.fanruan.com` 下各产品文档共用同一套技术栈：**ExtJS 3 目录树 + jQuery lazyload + 服务端渲染正文**。换产品只需换 `<product>` slug。

## 产品 slug（URL 路径段）

| 产品 | slug | 首页 |
|---|---|---|
| Dora / Data Agent | `dora`（站内链接有时用别名 `dataagent`） | https://help.fanruan.com/dora/ |
| **FineBI 7.X**（当前默认） | `finebi` | https://help.fanruan.com/finebi/ |
| **FineBI 6.X** | `finebi6.X` | https://help.fanruan.com/finebi6.X/ |
| FineBI 7.0 英文 | `finebi-en` | https://help.fanruan.com/finebi-en/ |
| FineReport | `finereport` | https://help.fanruan.com/finereport/ |
| FineOps | `fineops` | https://help.fanruan.com/fineops/ |
| FineDataLink | `finedatalink` | https://help.fanruan.com/finedatalink/ |

> **版本即 slug**：同一产品的不同大版本是**不同的 slug**（独立的一套文档），不是同一套里的开关。FineBI 尤其要注意区分——`finebi` = **7.X**（首页有「您正在浏览 7.X，点击跳转 6.X」的提示），`finebi6.X` = **6.X**；更老的 5.1/5.0/4.1/4.0 也各有 slug。抓哪个版本就传哪个 slug（`--product finebi` 或 `--product finebi6.X`）。slug 里允许有点号/大写（如 `finebi6.X`），脚本对 slug 做了 `re.escape`，不受影响。
>
> 换产品/版本前，先在浏览器打开其首页确认 slug 与 jstree 文件名（个别命名可能略有差异；6.X 的 jstree 可能是 `jstree_finebi6.X.json` 或别的，以首页实际加载为准）。

## 目录树

- **数据源**：`GET /<product>/core/data/jstree_<product>.json`（首页用 `$.ajax` 同步加载）。
- **坑**：纯 curl / requests / Invoke-WebRequest 请求该 JSON **返回空 body**（服务端对非浏览器/缺会话返回空）。→ 用**浏览器同源 fetch**：
  ```js
  fetch('/'+P+'/core/data/jstree_'+P+'.json?'+Date.now(),{headers:{'X-Requested-With':'XMLHttpRequest'}}).then(r=>r.text())
  ```
- **退路**（同源 fetch 也被挡时）：读 ExtJS 内存模型——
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

## 已知规模参考（Dora，2026-06）

70 节点 / 51 篇文章 / 69 个 GIF（最大单个 ~22MB）。其它产品文档量可能大得多（finebi/finereport 成百上千篇），注意抓取节流（每篇间隔 0.3–1s）与磁盘占用。
