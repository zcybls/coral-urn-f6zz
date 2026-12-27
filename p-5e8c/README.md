# ferment-slide-patch

把本地论文、表格和原图整理为可编辑的学术演示稿，或按原页码修订已有 PPTX。可以直接新建 16:9 演示稿，也可以沿用 PPTX 或 POTX 的画布、母版、版式和主题。所有处理在本地完成。

## 快速开始

从本目录执行命令。默认输入为 `/input/case.json`、`/input/task.md` 和相关材料。
`case.json` 至少包含一个 `case_id`。将计划写入 `/app/work/revision.json`，示例见 [SKILL.md](SKILL.md)。

```sh
python -B scripts/revise_slides.py --inspect
python -B scripts/revise_slides.py --extract-figures
python -B scripts/revise_slides.py --plan revision.json
python -B scripts/revise_slides.py --verify
```

提图是可选步骤。可用 `--inbox`、`--bench`、`--release` 分别更改输入、工作与交付根目录，三者不能相互包含。输入按 SHA-256 盘点，操作后复核。计划只能补充工单未固定的字段。

## 依赖与范围

| 功能 | 本地依赖 |
|---|---|
| 字节级文本、表格和已有图表点修订，版本核验 | Python 3.10+ 标准库 |
| 新建、套版、追加页、补建或整段重写讲稿、插图 | python-pptx 及其依赖 Pillow、lxml、XlsxWriter |
| 图片尺寸和换图检查 | Pillow |
| PDF 摘要、文字定位、提图和裁剪 | PyMuPDF，导入名为 `pymupdf` |
| XLSX 表头和单位列 | openpyxl，只读模式 |
| PDF 导出、逐页预览、缩略拼图和像素对比 | PATH 中的 LibreOffice，另需 PyMuPDF 和 Pillow |

`scripts/deck_inventory.py` 与 `source_materials.py` 生成盘点和图源清单。`academic_layout.py` 生成原生页面。
`revise_slides.py` 负责修订和版本回读，`cache_pair.py` 核对图表与工作簿。
`revision_anchors.py`、`revision_evidence.py` 记录引用、讲稿、时长和工单核验。
`slide_pixels.py` 渲染比较，`revision_room.py` 和 `delivery.py` 发布并校验交付。

## 验收

```sh
python -B -m unittest discover -s tests -v
python -B demo/guardrail_probes.py
python -B demo/smoke_demo.py
```

本地完整环境实测 80 项单元测试和 6 项故障探针通过，冒烟示例复核了独立重放。夹具均临时生成。
查看 [验收范围](SUBMISSION.md)、[质量规则](docs/qa_rules.md)和[交付契约](docs/contract_and_fallbacks.md)。
