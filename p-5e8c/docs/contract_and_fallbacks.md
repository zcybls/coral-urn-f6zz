# 交付契约与恢复

## 输入与计划

运行入口是 `scripts/revise_slides.py`。用 `--inbox`、`--bench` 和 `--release` 指定三个互不包含的目录。
默认分别为 `/input`、`/app/work` 和 `/app/output`。约定输入目录只读，包含 `case.json`、`task.md` 和原始附件。指令文件支持 UTF-8 和带 BOM 的 UTF-16。附件用输入相对路径，提取图例外。

`--plan revision.json` 从工作目录读取增补值。输入案例已给出的值保持不变。可省略已写在案例中的计划项。
公开契约可按以下方式声明。

```json
{
  "case_id": "study-042",
  "output_contract": {
    "required": ["editable_source", "export_artifact", "slide_plan", "claim_source_map",
                 "speaker_notes", "compliance_checks", "exceptions"],
    "properties": {
      "compliance_checks": {"type": "object"},
      "exceptions": {"type": "array"}
    },
    "required_files": ["presentation.pptx", "presentation.pdf", "result.json"]
  }
}
```

也支持 `required_fields`、`expected_files`、按键给出的类型与路径描述，以及 `result_keys` 指定的自定义映射。
`additionalProperties: false` 限制业务字段，保留回执核验需要的状态、指纹和发布记录。

## 文件与别名

| 契约字段 | 实际内容 |
|---|---|
| `editable_source`、`deck` | 主 PPTX，默认 `revised.pptx`。 |
| `export_artifact`、`pdf` | PDF 默认沿用主稿的目录和主文件名。契约单独指定的 PDF 名优先。 |
| `slide_plan`、`plan` | `slide_plan.json`，按最终顺序列出页面与时长。 |
| `claim_source_map`、`claim_source`、`evidence_map` | `evidence_map.json`，含声明、引用、图源、工单回读和版本指纹。 |
| `speaker_notes`、`notes` | 有讲稿或契约要求时生成 `speaker_notes.md`。无讲稿时明示缺失。 |
| `change_log`、`history` | `change_log.md`。 |
| `overview` | 成功生成最终页预览后的 `overview.png`。 |
| `compliance_checks` | 包结构、未改页、设计锁、文件完整性、事实核验状态、渲染器、残留旧值数和工单通过标记。 |
| `exceptions` | 阻断项与缺失的必交件，正常完成时为 `[]`。 |

命名时优先读取明确的主件声明，再选择必交清单或白名单中唯一的同类型文件。排除 `versions/` 下的快照。
未给出 `allowed_files`、给空数组或仅给 `*` 时发布全套文件。非空限制清单必须允许 `result.json`。
清单外的证据移到工作目录的 `evidence/`，其完整路径见 `work_files`、`evidence_directory` 和回执中的各文件字段。
必交文件仍须出现在交付目录。清单收紧时，原有无关文件会移到工作目录，位置见 `output_contract_check.previous_output_directory`。

## 告警与阻断

- 查看 `warnings`、`validation.json`、`evidence_map.json`。低对比度、字号到达下限、轻微重排、工单回读疑点、旧值残留、时长偏差、引文措辞微差或证据不足均保留可用文件。
- LibreOffice 依次查找 `soffice.com`、`soffice.exe`、`soffice`、`libreoffice`。每个进程复用私有配置目录，每批输出目录独立。进程退出清理配置，失败或超时后重建。默认超时 90 秒，可用 `SOFFICE_TIMEOUT` 调整。
- 渲染不可用时保留已核验的可编辑稿。如果契约要求缺失的 PDF、预览或其他实物，结果为 `partial`。新空页、缺页或意外页数变化会阻止完成。定点修改遇到此类渲染故障时恢复原稿并记录 `rolled_back`。
- 无法唯一定位对象、路径越界、来自不同版本的原值或不支持的绑定无法安全执行。包损坏、设计或未改页漂移、缓存与工作簿矛盾和明确的指标、符号或单位冲突会阻断发布。已有合格交付在重建失败时保留。
- 检查 `status` 为 `completed`、`contract_valid` 为真，确认未发生回滚。退出码 0 代表所需检查通过，2 代表参数或校验问题、未满足要求或交付不完整。

## 复核和重放

`versions/v0/slides.pptx` 保存输入原件，无模板时保存空白宽屏基线。每一步写入单独快照，同值修订保持字节一致。
`slide_diff.json` 核对设计和逐页 XML，`content_map.json` 记录对象和修订，`visuals/` 保存单页与像素差异。
追加页的 `source_page` 为 null。定点修订后，图表 XML 或讲稿改变时幻灯片 XML 可能保持不变。
`--verify` 根据回执哈希合并交付和分流证据，重新打开各版本、核对原始材料、受保护部件和最终数据点。可选地同时指定 `--plan` 比对计划。

若 `output_contract_check.needs_agent_mapping` 仍有自定义键，将有依据的 JSON 值写到工作目录中的 `contract_values.json`，执行以下命令。

```sh
python -B scripts/revise_slides.py --finalize-values /app/work/contract_values.json
python -B scripts/revise_slides.py --verify
```

补值保留 JSON 类型，无法覆盖已核验的业务事实或解除实物缺失与硬冲突。重发时按文件校验替换结果，最后更新回执。
在证据目录执行 `python -B reproduce.py --release FRESH_OUTPUT` 或 `sh reproduce.sh --release FRESH_OUTPUT`。
若引用原图、论文或外部附件，加 `--inbox ORIGINAL_INPUT`。可用 `--source` 指向哈希相同的原稿，用 `--bench` 指定独立工作目录。白名单拆分了证据时优先提供原始输入。
重放程序携带脚本和计划，仍需安装相应依赖。新建或追加可能改变 ZIP 时间戳，复核时应比较内容、图表读数与锁定部件哈希。
