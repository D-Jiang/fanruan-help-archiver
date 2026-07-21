# 更新日志

本项目所有显著变更记录于此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循[语义化版本](https://semver.org/lang/zh-CN/)。

> 说明：**v1** 是早期在别处构建、后弃用的方案；从 **v2** 起为当前 skill 形态（抓取 help.fanruan.com 文档 → 离线 SPA HTML 站 + 带书签 PDF）。

## [2.11.0] - 2026-07-21
### Changed
- **输出 zip 名带 label**：`<product>.zip` → `<product>_<label>.zip`（label 为时间戳或 `--label` 名，如 `dora_20260721-152631.zip`、`dora_快速入门专题.zip`）。拷出 `releases/` 后文件名仍自描述、不同构建不撞名；`build-info.json` 的 html 段也记下 zip 文件名
- **`archive.py` 拆模块（行为不变的纯重构）**：1120 行的单文件按流水线阶段拆成 7 个平级模块（绝对 import，仍靠 `python scripts/archive.py` 直接跑，非包）：
  - `archive.py`（入口，只做 CLI + cfg 装配 + 调度）/ `common.py`（探测·原子写·目录布局/留底）/ `toc.py` / `media.py`（媒体+附件）/ `scrape.py` / `htmlsite.py` / `pdfbook.py`
  - **前端模板抽成真资产**：`HTML_CSS`/`HTML_JS`/`PDF_CSS` 三段内嵌字符串（211 行）移出为 `scripts/assets/site.css`、`site.js`、`pdf.css`，构建时内联进产物。好处：改样式/交互不碰 Python、`site.js` 可 `node --check` 直接校验、有语法高亮
  - 前端 CJK 分词正则由 Python 转义态 `一-鿿` 落成字面 `[一-鿿]`，与 `htmlsite.search_tokens` 写法一致（同一范围，输出等价）
- 验证：23 项端到端布局测试 + 8 项模块单测全绿；生成的 `index.html` 内联 JS 过 `node --check`、CJK 正则无损、CSS/JS 正确内联

## [2.10.0] - 2026-07-17
### Changed
- **产物目录结构化（不兼容旧布局）**：过去 base-dir 是一个扁平共享命名空间，`site/`/`dist/`/`raw/`/`opt/`/`articles.json`/`toc.json` 全挤在一层且**不按产品区分** —— 换个产品再构建会把前一个的数据**静默覆盖**，只有按产品命名的 zip 幸存，造成"两个包都在"的假象（实跑现场：`finedatalink.zip` 304M 成了孤儿，其 articles/toc/site 早被 finebi6.X 覆盖）。现在：
  ```
  <base-dir>/<product>/          每产品独立命名空间，结构上不可能互相覆盖
  ├── cache/                     toc/articles/failures/raw/opt/files/pdf-pages —— 可复用、别手动动
  ├── site/                      最近一次 --html 的可浏览站点（覆盖式；丢了从 zip 解开）
  └── releases/<label>/          每次构建的交付留底：zip + 合集 PDF + build-info.json
  ```
  `site/` 与 zip 是同一份内容（finebi6.X 实测 1.1G + 991M），故 site 只留最新一份、不进留底。
### Added
- **`--label <名字>`**：给本次留底命名（专题包、不同 GIF 档等）。**命名的留底永不被自动清理**。同一条命令的 `--html` 与 `--pdf` 落进同一份留底；分两次跑传同一 `--label` 可合并到一处
- **`--keep N`**（默认 3）：只保留最近 N 份**自动时间戳**留底，多余的删掉。删除逐条打印名字+体积（每份可达数 GB，不静默删）；`--keep 0` 关闭清理
- **`build-info.json`**：每份留底记录时间/篇数/GIF 档/pack 数/体积/PDF 卷数 —— 回答"这是哪次建的、什么参数"
### Fixed
- **同秒构建撞标签**：时间戳只到秒，小产品构建不到 1 秒，两次连跑会撞名并**把两次构建静默并进同一份留底**（自测实际撞到）。撞名now加 `-2`/`-3` 后缀，保证每次调用各自成一份

## [2.9.0] - 2026-07-17
### Added
- **`--refresh` 增量更新**：过去已抓的篇**永不重抓**，官方更新后离线包就停在旧版。现在每篇记 `src_hash`（标题+空白归一化后的正文源码指纹，在任何改写前取），`--refresh` 逐篇比对：未变的只花一次页面请求就短路（媒体/附件都不看），变了才重建记录。隐含 `--scrape`、会重取 toc（发现新增篇目），末次全量写顺带清掉 toc 里已移除的篇。老产物无 `src_hash`，首次 `--refresh` 会全部重建一次
### Fixed
- **图片下载不校验响应**：官方文章里存在死图链接，服务器返回 404 页 /「域名已弃用」HTML 页，旧代码不查状态码就把 548 字节 HTML 存成 `.png` 再喂给 ffmpeg（finebi6.X 实跑 22 个失败里 21 个是此因）。现在按 HTTP 状态码 + **魔数**（png/gif/jpg/webp/bmp/tiff）校验，非图片不落盘；`raw/` 里旧版本存进来的假图会被识别并重下（原先 `raw.exists()` 让它永久复用、重跑也修不好）
- **ffmpeg 报错取反了方向**：`stderr[:600]` 截到的全是版本 banner，真正的错误在尾部 → 改 `[-600:]`。实测现在能拿到 `Invalid data found when processing input`
### Changed
- **PDF 分卷 `--pdf-max-mb`（默认 300，0=不分卷）**：超限按**顶层分类**分卷，边界只落在顶层分类之间（卷内书签树完整）；单个顶层分类自身超限则独占一卷。每卷独立 writer，峰值内存也只有一卷。起因：finebi6.X 实跑单体 `合集.pdf` **1.39GB**，多数阅读器打不开
  > ⚠ **本项未验证**：测试环境 Edge `--print-to-pdf` 渲染失败，分卷逻辑一行没跑过。代码逻辑完整但**未经真机检验**，用前先小样验证（见 ROADMAP「PDF 阶段」）

## [2.8.1] - 2026-07-03
### Fixed
- 还原官网正文的行内提示样式：`.ed_jinggao`(警告红) / `.ed_lujing`(路径) / `.ed_gongshi`(公式) / `.ed_sql` / `.ed_mulu` / `.ed_link` —— class 抓取时已保留，但 HTML_CSS/PDF_CSS 没定义，导致红色警告框等渲染成普通文字。已补齐全部 6 类到 HTML 与 PDF 模板

## [2.8.0] - 2026-07-03
### Added
- **`--jobs N`**：并发抓取 + ffmpeg 编码（线程池）。请求按 `--delay` 全局节流（礼貌）、`articles.json` 落盘/共享态加锁，**保持断点续 + `--limit`、输出仍按 toc 顺序**。默认 1（不变/安全）；并发**成倍吃内存**，内存受限用 1~2
### Changed
- **正文片段分片打包**：不再一篇一 `doc-<did>.js`（上千文件）——按 toc 每 `DOCS_PER_PACK`(50) 篇合并成 `pack-<k>.js`，`__PACK__[did]` 定位；点篇载对应 pack（顺带缓存相邻几十篇）、仍只渲染点开那篇。上千文件 → 几十个
- **PDF 清临时物**：每篇跑完即删其 `udd-<did>` Edge 用户目录 + 临时 HTML（上千篇不再堆上千个临时目录）；保留 `doc-<did>.pdf` 供续跑

## [2.7.4] - 2026-07-03
### Changed
- GIF 压缩改**两遍 ffmpeg**（palettegen 出小调色板 → paletteuse 逐帧流式套用），取代单次 `split[s0][s1]`。单次 split 把每帧缓冲两遍、大 GIF 峰值内存翻倍；实测 939KB/187帧：**387MB → 97MB**（产物同 447KB），内存受限 agent（如 1.5GB）不再 OOM。`compress_gif` 幂等、自动清理临时调色板
### Docs
- build-rules 注明：**别用 Pillow 逐帧压**（全帧进 Python 内存，反而更吃内存，是 1535MB OOM 的来源）

## [2.7.3] - 2026-06-30
### Added
- `--recompress-gif`：已抓过后想换 GIF 压缩比率时，从 `raw/` 原图按新 `--gif-*` 重压 `opt/gif/`（不重抓），再 `--html` 重建。抽出共用的 `gif_filter()`

## [2.7.2] - 2026-06-30
### Changed
- 手动修订（SKILL.md）：产品 slug 选择（dora/finebi7.x/finebi6.x/…）+ 精简"取目录树"说明；删除冗余 `prompt.md`

## [2.7.1] - 2026-06-30
### Changed
- GIF 压缩默认更狠：`fps 12→10`、限宽 `1100→1000`、**调色板 256→128 色**——实测约为原始一半（旧默认仅 ~73%）
### Added
- `--gif-fps` / `--gif-width` / `--gif-colors`：按需调更小（如 fps8/800/64 可到 ~1/5，画质会降）

## [2.7.0] - 2026-06-30
### Added
- `archive.py --fetch-toc`：纯 `requests` 直接取目录树写 `toc.json`（`--scrape` 时 toc 缺失会自动取）——**取消浏览器步骤，全流程纯脚本**
### Fixed
- 目录树端点纠正：真实在**站点根** `/core/data/jstree_<slug>.json`；旧的 `/<product>/core/...`（多了 `/<product>/`）对所有客户端都返回空/404，正是过去误以为"必须浏览器"的原因
### Changed
- 各产品真实文章数（实取）：dora ~58、fineops 211、finedatalink 974、finebi 1262、finebi6.X 1370、finereport 2414
- 同步 SKILL / prompt / build_toc / README / fanruan-platform / ROADMAP

## [2.6.1] - 2026-06-30
### Fixed
- 内联 `__TREE__` 转义 `</`：标题含 `</script>` 会提前闭合脚本、整页 JS 崩
- `run_media`/ffmpeg 加超时：损坏/异常素材曾能让构建挂死
### Changed
- 每篇 HTML 只解析一次（片段 + 搜索正文复用），构建更快
### Added
- `ROADMAP.md`：优化方向与待办（含审计新发现的 PDF 大体量、CJK 分词范围等）

## [2.6.0] - 2026-06-30
### Changed
- **搜索**改倒排索引 + CJK 二元分词（取代全量正文 JSON + 线性扫）：查询为交集命中（1500 篇 ~0.015ms）+ 防抖；标题命中优先；结果只显标题、跳转后正文高亮
- **目录树**改数据驱动懒渲染：只先建顶层 + 直接子级（1605 节点初始 ~100 个 DOM），展开/深链才按需建路径
- 落地页大产品（>200 篇）不再堆全量清单
### Added
- finebi 版本=slug 文档化（`finebi`=7.X / `finebi6.X`=6.X / `finebi-en`）

## [2.5.1] - 2026-06-18
### Added
- 项目 `README.md`：项目介绍、工作流程、验证状态与**现有局限**（含上千篇规模下搜索索引、片段数量、目录树渲染等可扩展性隐患）
- 本 `CHANGELOG.md`

## [2.5.0] - 2026-06-16
### Added
- 抓取**断点续**：每抓完一篇即原子写回 `articles.json`，被超时打断也不丢；重跑自动跳过已抓篇目接着抓
- `--limit N`：本次最多新抓 N 篇，配合断点续把全量分多批、每批落在超时窗口内

## [2.4.0] - 2026-06-16
### Changed
- HTML 改为**单页应用（SPA）**：`index.html` 常驻外壳 + 每篇正文导成 `assets/docs/doc-<did>.js` 片段，点目录树/搜索结果才懒加载注入，**每次只渲染一篇媒体**
- 目录树**常驻、可折叠、多级嵌套**（原生 `<details>`），当前篇高亮并自动展开祖先；内链改写为 `#doc-<id>` 路由
- 目录树宽度**可拖拽**（CSS 变量 `--navw` + `localStorage` 记忆 + 双击复位）
### Fixed
- 页面未设背景色，在深色模式（`prefers-color-scheme: dark`）下文字几乎不可见 → 强制白底 + `color-scheme:light`

## [2.3.0] - 2026-06-16
### Added
- `download_capped`：边读边判大小，**绝不**落地超阈值文件
### Changed
- 附件按**体积分流**（阈值写死 `ATTACH_LOCAL_MAX=2MB`）：≤2MB 的示例数据下到本地随包带走，>2MB 的大附件只留官方在线直链，避免成品体积被撑爆

## [2.2.0] - 2026-06-16
### Changed
- 规范 HTML 输出目录：根目录只留唯一入口 `index.html`，文章页收进 `pages/`，素材统一 `assets/<类型>/doc-<did>/`，`poster` 并入 per-doc 子目录；用 `window.__BASE__` 统一相对路径

## [2.1.0] - 2026-06-16
### Removed
- 去掉 **GIF → MP4** 视频转换（整套不再使用 `<video>`）
### Added
- HTML 改为**多文件**（每篇 `doc-<did>.html` + `index.html` 入口）
- 动图改为**压缩 GIF + 点击播放、再点停止释放**（降分辨率/帧率 + 调色板重编，仍是动图）
- **搜索**：标题匹配优先、正文其次（带摘要）；索引用 `<script>` 注入（规避 `file://` 下 `fetch` 被同源策略拦截）

[2.11.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.10.0...v2.11.0
[2.10.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.9.0...v2.10.0
[2.9.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.8.1...v2.9.0
[2.8.1]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.8.0...v2.8.1
[2.8.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.7.4...v2.8.0
[2.7.4]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.7.3...v2.7.4
[2.7.3]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.7.2...v2.7.3
[2.7.2]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.7.1...v2.7.2
[2.7.1]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.7.0...v2.7.1
[2.7.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.6.1...v2.7.0
[2.6.1]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.6.0...v2.6.1
[2.6.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.5.1...v2.6.0
[2.5.1]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.5.0...v2.5.1
[2.5.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.4.0...v2.5.0
[2.4.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.3.0...v2.4.0
[2.3.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/D-Jiang/fanruan-help-archiver/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/D-Jiang/fanruan-help-archiver/releases/tag/v2.1.0
