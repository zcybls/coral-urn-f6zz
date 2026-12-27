# 学术演示稿质量规则

## 确认材料与定位

先执行 `--inspect`。盘点结果在工作目录下的 `deck_inventory.json`、`deck_inventory.md`，起步计划为 `revision.starter.json`。起步计划可能只是保留原稿或预览模板，交付前要逐条核对任务。

| 来源 | 盘点与定位 |
|---|---|
| Markdown、文本和 JSON | 按行摘录，记录听众、时长、目标页数、模板、起始稿和约束。可用 `L2`、`L2-L5`、`# 结果` 或换页符分隔的物理页。 |
| PDF | 目录、总页数、前 24 页摘要、各页内嵌位图及像素尺寸。用 `P1` 或 `P1-P2`，从文件第一页计数。读取文本时折叠断词和换行。扫描页需人工核对。 |
| PNG、JPEG | 原始像素宽高和宽高比。 |
| CSV、TSV、XLSX | 表头、明确标注的单位列。XLSX 按工作表读取首行。 |
| PPTX、POTX | 按演示顺序列出形状、表格、图题、缓存序列、嵌入工作簿、讲稿、跨母版版式及媒体引用页。 |

`--extract-figures` 遍历 PDF 和演示稿，也可在选项后指定一个输入相对文件名。
PDF 内嵌图宽小于 120 或高小于 80 像素时跳过。同一 PDF 重复使用的位图按 xref 去重。
`--extract-figures paper.pdf --page 2` 输出整页 PNG。追加 `--rect 40 86 500 240 --dpi 220` 可裁剪。
矩形从页面左上角起，以 PDF 点为单位，依次为横坐标、纵坐标、宽、高。默认 220 DPI。
矢量图可通过整页或局部渲染取用。PPTX 媒体按原字节导出。可提取的矢量格式未必能直接插入。

工作目录的 `extracted_figures/manifest.json` 同时记录源文件和图像的 SHA-256、PDF 物理页与 xref 或裁剪参数、演示稿媒体部件。
把清单中的 `file` 直接写入计划。交付会保留实际使用的提取件与清单，复核时可从原件重建。

## 新建与套版

只给 `pages` 时使用 13⅓ × 7½ 英寸画布。给出 `master` 时保留该稿画布和全套设计部件，移除样例页，保留合法页脚、页码和日期占位符。
`layout` 使用盘点中的全母版零基索引，缺省或不可用时优先选标题或空白版式。封面不要写入工单编号。

每页提供非空 `heading`。只含标题和副标题的页面可用作封面。以下组件按实际需要选用。

| 组件 | 数据格式和复核重点 |
|---|---|
| `remarks`、`subtitle`、`takeaway` | 短句、说明和底部结论。正文可用字符串数组，成对的 `**` 转为原生粗体 Run。 |
| `metrics` | 2 至 4 项，每项包含 `label`、`value`，可加 `unit`、`note`。 |
| `two_column` | 两个面板的列表，或带 `left`、`right` 的对象。每个面板可含 `title` 和 `body`。 |
| `figure` 或 `image` | 输入相对路径、`/app/work/extracted_figures/...` 或 `draft.pptx!ppt/media/image1.png`，也可用含 `file` 和 `caption` 的对象。按像素比例居中完整放入区域。 |
| `table` | 含表头的矩形数组。也可给 `header`、`rows` 和 `zebra`。默认表名 `Readings`。编号、测量精度用字符串保存。 |
| `columns` | 兼容单系列柱图的 `groups`、`readings`、`quantity`。 |
| `chart` | `kind` 取 `column`、`bar` 或 `line`，另给 `categories` 和 `series`。每个系列有 `name`、`values`，每个分类对应一个数。图表对象默认名 `Assay`，可设 `name`、`title` 和 `axis_title`。 |
| `speaker`、`citation` | 前者写入讲稿，后者放在画布下方。单独记录证据和定位器。 |

字体适配按可用宽度的 85% 估算，最低 10 pt。到达下限仍过密时给出提示。标题、图注和视觉主体应能独立阅读。
背景取自幻灯片、版式、母版和主题可解析的颜色。WCAG 对比度低于 4.5、继承色难以解析、渐变或图片填充均需人工查看。不要自动改写锁定的主题。

## 按对象改稿

`starting` 指向输入 PPTX。所有编辑使用原页码，依次执行，每次以最近一次保存的内容为准。
页、段落、行、列、系列和数据点都从 1 开始。先查形状名和原值，避免错误命中。

- `replace` 以 `old` 和 `new` 替换唯一匹配的普通文本，允许跨 Run。动态字段、硬换行和段落边界会阻止跨越。可指定 `shape`。
- `paragraph` 选 `shape` 和 `paragraph` 重写整段。若给 `old`，必须与原段相同。`cell` 选表格 `shape`、`row`、`column` 并核对整格原值。
- `point` 用图表 `shape` 或 `shape_id`、`series`、`point`、`old`、`new`。`reading` 同时给 `table`、`chart` 和两套坐标。只支持嵌入 XLSX 的直接行列引用。公式、共享绑定和外部数据须先解决歧义。
- `chart_title` 选图表 `shape`，以 `old`、`new` 局部替换富文本，或用 `text` 写入完整图题。
- `notes` 用 `before`、`after` 跨 Run 修改一处。用 `set` 字符串补空讲稿，用 `replace_all` 字符串覆写或新建讲稿。
- `picture` 在原框替图，`file` 支持 PNG 与 JPEG 互换。默认清除旧裁剪，`reset_crop: false` 保留裁剪。单独的 `reset_crop` 动作只清裁剪。检查原框比例。
- `insert_picture` 用 `file`、`region` 和可选 `caption`。区域按画布比例给出左、上、宽、高，例如 `[0.55, 0.25, 0.40, 0.55]`。新图等比居中。
- `page_order` 列出要保留的原页，每页至多一次。不能同时修改和删除一页。自定义放映、分节和指向待删页的链接需先处理。随后执行顶层 `append_pages`，格式同 `pages`。

## 回查事实与时长

```json
{
  "claims": [
    {"page": 2, "metric": "回收率", "subject": "试样甲", "value": "93.6", "unit": "%",
     "source": "paper.md", "locator": "L2-L5", "quote": "试样甲回收率为93.6%，产率为85%。"}
  ],
  "workorder_checks": [
    {"page": 2, "shape": "Heading", "contains": "93.6%"},
    {"page": 2, "field": "chart_title", "absent": "85%"},
    {"page": 2, "shape": "Readings", "row": 2, "column": 2, "equals": "93.6"}
  ]
}
```

`page` 指幻灯片，`locator` 指来源。无量纲指标显式写 `"unit": ""`。原有逐页、逐项 `evidence` 引文仍可用。
按分句及并列词绑定指标。上例中的 85% 属于产率，若用于回收率会触发 `metric_mismatch`。来源缺失、未见该数或措辞差异提示 `review_required` 或 `unverified_warning`。
用回读检查确认最终文字或图表值。对改动过的数字，另查原页正文、讲稿、图题和总结页的 `stale_value_findings`。相同数字可能有不同含义，需人工判断。

`slide_plan.json` 逐页列出标题、估算依据和秒数。优先取讲稿，缺讲稿时使用页面文字，中文每分钟 200 字，英文每分钟 135 词。
`target_duration_minutes` 的偏差进入 `time_budget` 和告警。检查总时长时另计问答、停顿和演示操作。
