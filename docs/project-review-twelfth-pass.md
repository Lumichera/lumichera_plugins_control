# Lumichera 插件中心第十二次代码审阅

2026 年 12 月 29 日，复审基于提交 `fb4a540`。审阅开始时工作区干净。[上轮报告](./project-review-eleventh-pass.md)中的两项问题均已修复。本轮发现面板对大整数的处理存在两处差异。建议优先统一发布 ID 和附件 ID 的有效范围，以免已通过校验的站点无法显示目录。

**修复状态：**前后端已统一这四个字段的安全整数范围，并增加构建、校验、同步和前端回归测试。下文保留修复前的复现结果。

## 1. 高优先级 · 发布 ID 或附件 ID 超出安全整数范围时，前端无法加载目录

Python 对[发布 ID](../app/panel_builder.py#L326)和[附件 ID](../app/panel_builder.py#L340)只要求正整数。前端对[发布 ID](../app/panel_assets/panel.js#L1468)和[附件 ID](../app/panel_assets/panel.js#L1317)还要求 `Number.isSafeInteger()` 成立。JavaScript 的最大安全整数为 `9007199254740991`。超过这个值时，前端会拒绝整个插件条目。

[面板初始化](../app/panel_assets/panel.js#L2671)先逐项处理插件，再将完整列表写入页面状态。任一条目抛出异常都会中断这一步，进入[快照错误处理](../app/panel_assets/panel.js#L2690)。因此单个超限 ID 就会影响整个目录。

### 复现与结果

使用[有效的 Storage 目录样本](../tests/test_storage_alignment.py#L203)和[空撤销清单](../tests/test_panel_builder_and_contract.py#L75)。每次只修改第一个版本的 `release_id` 或第一个制品的 `asset_id`，其余字段保留原值。使用 Storage 样本可以避免历史版本豁免规则对 ID 修改的影响。

```powershell
python -m app build-panel --catalog cat.json --revocations rev.json --output-dir site
python -m app verify-panel --dir site
```

沿用[前端一致性测试](../tests/test_storage_alignment.py#L1327)的方式，在 Node.js 中加载生成站点的脚本。读取实际输出的目录数据，依次调用 `JSON.parse()`、`validateCatalogDocument()` 和 `normalizePlugin()`。

| 修改字段 | 输入值 | 构建与校验 | 前端结果 |
| --- | ---: | --- | --- |
| 两个字段分别测试 | 9007199254740991 | 均成功 | 均通过 |
| `release_id` | 9007199254740992 或 9007199254740993 | 均成功 | `INVALID_VERSION_RELEASE` |
| `asset_id` | 9007199254740992 或 9007199254740993 | 均成功 | `INVALID_ARTIFACT_IDENTITY` |

建议在 Python 目录校验中将两个字段限定为 1 至 `9007199254740991`，并在错误中注明字段路径和上限。这样构建、校验和同步都能在发布前识别超限数据。回归测试应覆盖上限、上限加一及两个字段各自的错误结果。

## 2. 中优先级 · 相邻的目录和撤销清单修订号在前端显示为同一值

[目录修订号](../app/panel_builder.py#L195)和[撤销清单修订号](../app/panel_builder.py#L460)在 Python 中均按正整数处理。前端的[目录检查](../app/panel_assets/panel.js#L1564)和[撤销清单检查](../app/panel_assets/panel.js#L1582)使用 `Number.isInteger()`，舍入后的数值仍可通过。

沿用同一组样本，每次将两份文件的 `revision` 设为相同值。三个样本均通过构建、校验及前端文档检查。Node.js 读取生成文件后的结果如下。

| 原始修订号 | 前端读取的目录修订号 | 前端读取的撤销清单修订号 |
| ---: | ---: | ---: |
| 9007199254740991 | 9007199254740991 | 9007199254740991 |
| 9007199254740992 | 9007199254740992 | 9007199254740992 |
| 9007199254740993 | 9007199254740992 | 9007199254740992 |

页面[状态栏](../app/panel_assets/panel.js#L1761)使用这些数值，用户无法区分后两次修订。建议为两个修订号采用相同的安全整数上限，并在前端使用 `Number.isSafeInteger()`。测试应分别修改两份文件，确认每个输入都能独立触发校验。

## 上轮修复复测

- **面板输入**。分别修改目录和撤销清单，加入 `NaN`、`Infinity`、重复的 `revision` 或未配对代理码位，另用 4,000 层嵌套数组和 5,000 位整数替换输入。12 组均返回退出码 1，标准输出为含文件名的失败 JSON，标准错误为空。正常样本通过构建和校验。[输入解析](../app/panel_builder.py#L149) · [构建测试](../tests/test_panel_builder_and_contract.py#L152)
- **产物和同步**。产物校验已使用共享严格解析。回归测试覆盖了摘要与非法数据匹配的情况，以及无效签名目标触发有效缓存回退的情况。[产物测试](../tests/test_panel_builder_and_contract.py#L182) · [同步入口](../app/registry_sync.py#L785) · [同步测试](../tests/test_registry_sync_preview.py#L483)
- **文档**。中英文说明已明确严格 JSON 要求及原始字节复制方式。[中文说明](../README.md#L272) · [英文说明](../README.en.md#L272)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 68 项测试全部通过，无跳过。`node --check app/panel_assets/panel.js` 和 `git diff --check HEAD` 均通过。额外实验使用 Windows 上的 Python 3.13.14、Node.js 22.15.0 和临时站点。前端验证覆盖实际数据解析和插件校验函数，未执行浏览器端到端预览。同步测试使用本地站点，未连接官方目录。
