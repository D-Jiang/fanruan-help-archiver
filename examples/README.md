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

产出（都在 `<该目录>/dora/` 下——每产品独立一层）：
- `dora/site/`（SPA：`index.html` 外壳 + `assets/docs/pack-<k>.js` 正文分片包 + `assets/{img,gif,poster,files}/` + `assets/search-index.js`）：常驻目录树（默认全折叠、点篇名在右侧切换正文、可拖拽调宽）、搜索框、文章内小目录、图片统一画框 + 点击放大（滚轮缩放），GIF 静帧封面 + 点击在放大层里播放。
- `dora/releases/<时间戳>/`：`dora_<时间戳>.zip` + `dora_合集.pdf`（按 toc 顺序合并、带嵌套书签）+ `build-info.json`。
- `dora/cache/`：抓取缓存（toc/articles/raw/opt/files），重跑复用。

## 这两篇示范当初验证到的结论（参照）

- **HTML**：左侧由 `toc.json` 渲染常驻目录树（`<details>` 多级、可拖拽调宽、当前篇高亮）；正文 GIF 当初用原图动画，本 skill 现已改为 **SPA：点目录树懒加载注入正文片段 + 静帧封面 + 点击在放大层里播放压缩 GIF、关闭即释放**（避免开局全量解码卡死，每次只渲染一篇媒体）；顶部搜索框搜标题与正文；站内链接走 `#doc-<id>`。
- **PDF**：嵌套书签大纲层级 = 目录树，实测大纲为
  `快速入门 ▸ 工作台介绍(p.1) / 行政考勤数据助手(p.5)`，点击跳转正确；GIF 转 ffmpeg 静帧 + 右上「动图·静帧」角标 + 黄框 + 图注。
- doc-14（行政考勤数据助手）单篇含 5 个 GIF（合计 ~11.5MB，最大单个 4.7MB），是"GIF 体积大、必须压缩 + 转静帧"的典型样本。

> 说明：HTML/PDF 的**成品文件**体积大且可由脚本随时再生，故不纳入样例/版本库；样例只保留稳定的 toc 与本说明。成品的留底由脚本自动做（`<base-dir>/<product>/releases/<label>/`，见 `SKILL.md` 的"产物目录结构"）。
