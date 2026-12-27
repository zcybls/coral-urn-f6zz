---
name: ferment-slide-patch
description: Build an editable research talk from papers and figures, adapt a PowerPoint template, or revise selected text, charts, pictures and speaker notes with verified version history.
---

# 学术演示稿生成与修订

适用于论文汇报、组会、答辩、模板适配和定点改稿。先读工单，确认听众、语言、时长、页数和必交文件。
保留约 1/4 预算回查版面和事实。若上限是 64 轮、900 秒，最迟在第 48 轮或第 675 秒开始回查。

## 1. 盘点原稿与材料，按需提图

在本包根目录运行。输入目录只读，需有 `case.json` 和 `task.md`。工作目录和交付目录必须分开。

```sh
SKILL_ROOT=.
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --inspect
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --extract-figures
```

阅读 `/app/work/deck_inventory.md` 和同名 JSON。核对工单、论文页码、表头与单位、图像比例、
全母版版式、原稿对象名、缓存值、工作簿和讲稿。页、行、列、系列、数据点从 1 起，版式从 0 起。
提图清单位于 `/app/work/extracted_figures/manifest.json`。裁剪时按 PDF 点数给出左、上、宽、高。

```sh
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --extract-figures paper.pdf --page 3 --rect 42 90 460 260 --dpi 240
```

## 2. 把计划写入 `/app/work/revision.json`

沿用输入的 `case_id`、`output_contract` 和已指定的字段。用真实材料替换下例数据和文件名。
标题直接说出发现或行动。每页突出一个主图、表或比较，留出页脚和空白。讲稿交代方法、证据和局限。

### 从论文新建或套用模板

下例需要输入中的 `field.png`。若要套版，在顶层添加 `"master": "design.potx"` 并按盘点结果选 `layout`。
省略 `master` 会生成 16:9 演示稿。图源也可填清单中的 `file` 或 `draft.pptx!ppt/media/image1.png`。

```json
{
  "pages": [
    {
      "heading": "边缘区域的纹理更密集",
      "figure": "field.png",
      "caption": "图 1　同一视野内的区域比较",
      "speaker": "先说明取景和标尺。单个视野只能展示局部差异。"
    },
    {
      "heading": "边缘区域计数高于中心",
      "table": [["区域", "计数"], ["中心", "12"], ["边缘", "18"]],
      "speaker": "两区面积相同。下一步需要在独立样本上复核。"
    }
  ]
}
```

可选 `subtitle`、`remarks`、`takeaway`、`metrics`、`two_column`、`chart` 和 `citation`。
用 `**证据：**` 标记需要加粗的引导词。编号和末尾零用字符串保存。原生柱图仍可用 `columns`。

### 按原页码定点修订

下例假定 `draft.pptx` 第 2 页含图表 `Response`、图片 `Panel` 和给定讲稿，输入中有 `updated.png`。

```json
{
  "starting": "draft.pptx",
  "edits": [
    {"action": "point", "page": 2, "shape": "Response", "series": 1, "point": 1, "old": 12, "new": 14},
    {"action": "picture", "page": 2, "shape": "Panel", "file": "updated.png"},
    {"action": "notes", "page": 2, "before": "中心计数为 12", "after": "中心计数为 14"}
  ]
}
```

用 `reading` 同步改表格和图表，用 `chart_title` 更新图题。新增图片用 `insert_picture` 和归一化 `region`。
先编辑，随后用 `page_order` 选择原页，最后用 `append_pages` 追加新页。未改动原页的 XML 按字节锁定。
将重要读数写入 `claims`，列出页码、指标、对象、数值、单位、来源、定位器和引文。用 `workorder_checks` 回读。

## 3. 生成、回读并交付

```sh
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --plan revision.json
python3 -B "$SKILL_ROOT/scripts/revise_slides.py" --verify
```

核对 `/app/output/result.json` 中的 `status`、`contract_valid`、`exceptions` 和 `rolled_back`。
先看 `overview.png`，再放大 PDF 和 `visuals/`。检查图题、字号、对齐、裁切、编号和原稿未改动页。
对照 `slide_plan.json`、`speaker_notes.md`、`validation.json` 和 `evidence_map.json` 回查时长、原文及残留旧值。
软告警保留可用文件。发现 `metric_mismatch` 时回到原文核对指标。缺少必交文件时检查渲染依赖和契约。
若白名单限制交付，按 `work_files` 查找分流证据。自定义字段可用 `--finalize-values` 补齐，再重复验证。
详见[质量规则](docs/qa_rules.md)和[契约与恢复](docs/contract_and_fallbacks.md)。
