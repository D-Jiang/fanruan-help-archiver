# 样例：Dora 参考运行

这里固化了一份真实、稳定的样例，来自对 `https://help.fanruan.com/dora/`（Data Agent）的实跑，可作为本 skill 的参照与快速验证素材。

## 文件

| 文件 | 说明 |
|---|---|
| `dora/toc.json` | **真实抓取的完整目录树**（步骤①浏览器取 jstree + `build_toc.py` 的产物）。70 节点 / **51 篇文章** / 16 分类 / 3 分隔。结构稳定、未变，可直接喂给 `archive.py` 跑全量，也是"正确 toc 长什么样"的参照。 |
| `dora/toc-demo-2.json` | **两篇示范的精简 toc**：`快速入门 ▸ 工作台介绍(did 13) / 行政考勤数据助手(did 14)`。用它能在几十秒内端到端跑出一个 2 篇的小样，验证整条链路，无需等全量 51 篇。 |

## 跑两篇示范（验证 skill 链路）

```
# 工作目录任选一个空目录，把 toc-demo-2.json 复制成该目录的 toc.json，然后：
python scripts/archive.py --product dora --base-dir <该目录> --toc examples/dora/toc-demo-2.json --all
```

产出：
- `<目录>/site/`（根 `index.html` 入口 + `pages/doc-<did>.html` + `assets/{img,gif,poster,files}/` + `assets/search-index.js`）+ `dora.zip`：导航树（显示这 2 篇）、搜索框、正文、GIF 静帧封面 + 「▶ 播放动图」点击播放、再点「■ 停止」释放。
- `<目录>/dist/dora_合集.pdf`：按 toc 顺序合并、带嵌套书签。

## 这两篇示范当初验证到的结论（参照）

- **HTML**：左侧由 `toc.json` 渲染完整导航树（当前页高亮）；正文 GIF 当初用原图动画，本 skill 现已改为**每篇独立成页 + 静帧封面 + 点击播放压缩 GIF、再点停止释放**（避免开局全量解码卡死，且每页只渲染本页媒体）；顶部搜索框搜标题与正文；站内链接跳到对应 `pages/doc-<id>.html`。
- **PDF**：嵌套书签大纲层级 = 目录树，实测大纲为
  `快速入门 ▸ 工作台介绍(p.1) / 行政考勤数据助手(p.5)`，点击跳转正确；GIF 转 ffmpeg 静帧 + 右上「动图·静帧」角标 + 黄框 + 图注。
- doc-14（行政考勤数据助手）单篇含 5 个 GIF（合计 ~11.5MB，最大单个 4.7MB），是"GIF 体积大、必须压缩 + 转静帧"的典型样本。

> 说明：HTML/PDF 的**成品文件**体积大且可由脚本随时再生，故不纳入样例/版本库；样例只保留稳定的 toc 与本说明。全量产物按 `SKILL.md` 的"版本与留底"放到 `releases/<日期>/`。
