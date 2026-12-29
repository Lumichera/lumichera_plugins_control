# Lumichera 插件中心第十三次代码审阅

2026 年 12 月 29 日，复审基于提交 `fb4a540` 和当前工作区的未提交修改。[上轮报告](./project-review-twelfth-pass.md)中的两项问题均已修复。新增一项中优先级发现。公开验包摘要中的计数超出 JavaScript 安全整数范围时，面板构建和校验均成功，前端初始化却会中断。

**修复状态：**公开摘要计数已限制在安全整数范围，面板产物校验会逐项检查摘要；已增加回归测试。下文保留修复前的复现结果。

## 1. 中优先级 · 公开摘要中的超限计数会阻止目录加载

[公开摘要校验](../app/verifier.py#L882)通过[非负整数检查](../app/verifier.py#L757)处理顶层 `error_count` 和 `warning_count`，没有限制最大值。[面板构建](../app/panel_builder.py#L614)会将与目录匹配的摘要纳入站点。[产物校验](../app/panel_builder.py#L1173)检查摘要文件的结构和目录修订号，但没有逐项校验计数。

[前端初始化](../app/panel_assets/panel.js#L2650)对这两个字段使用 `Number.isSafeInteger()`。超限时抛出 `VERIFICATION_ITEM_INVALID`，此时尚未将插件列表写入页面状态。初始化会转入[快照错误处理](../app/panel_assets/panel.js#L2690)。该问题只涉及带公开验包摘要的面板。

### 复现与结果

使用[目录样本](../tests/test_panel_builder_and_contract.py#L27)、[空撤销清单](../tests/test_panel_builder_and_contract.py#L75)和[匹配的公开摘要](../tests/test_panel_builder_and_contract.py#L85)，分别保存为 `cat.json`、`rev.json` 和 `public.json`。每次只修改摘要顶层的一个计数。测试非零 `error_count` 时同时将 `ok` 设为 `false`。两份目录数据的修订号均为 1。

```powershell
python -m app build-panel --catalog cat.json --revocations rev.json --verifications public.json --output-dir site
python -m app verify-panel --dir site
```

在 Node.js 中读取生成的 `data/verifications.json`，运行生成站点脚本中的摘要校验循环及其依赖的版本和插件 ID 校验函数。每次构建都保留了一个摘要条目。两个字段分别测试，结果一致。

| 计数值 | 构建与校验 | 前端摘要校验 |
| ---: | --- | --- |
| 0 | 均成功 | 接受 1 条摘要 |
| 9007199254740991 | 均成功 | 接受 1 条摘要 |
| 9007199254740992 | 均成功 | `VERIFICATION_ITEM_INVALID` |
| 9007199254740993 | 均成功 | `VERIFICATION_ITEM_INVALID` |

建议在公开摘要校验中将这两个字段限定为 0 至 `9007199254740991`，并在产物校验中复用相同规则。回归测试应覆盖零、上限、上限加一，以及重新计算摘要后仍含超限计数的站点。错误信息应指出具体字段。

## 2. 上轮修复复测

使用[Storage 目录样本](../tests/test_storage_alignment.py#L203)，分别修改目录和撤销清单的 `revision`、版本的 `release_id` 和制品的 `asset_id`。四个字段取 `9007199254740991` 时，构建和校验全部成功。分别改为 `9007199254740992` 或 `9007199254740993` 时，八组构建均返回退出码 1 和 `ok` 为 `false` 的 JSON。

[构建测试](../tests/test_storage_alignment.py#L1294)覆盖上述边界。[产物测试](../tests/test_storage_alignment.py#L1323)确认重新计算摘要也无法让超限值通过校验。[前端测试](../tests/test_storage_alignment.py#L1352)验证四个字段的上限和上限加一。[同步测试](../tests/test_registry_sync_preview.py#L483)确认超限的签名目标会触发有效缓存回退。两份说明已更新字段范围。[中文说明](../README.md#L272) · [英文说明](../README.en.md#L272)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 72 项测试全部通过，无跳过。`git diff --check fb4a540` 和 `node --check app/panel_assets/panel.js` 均通过。额外实验使用临时站点和 Node.js，前端验证限于实际校验代码，未执行浏览器端到端预览。同步测试使用本地测试站点，未连接官方目录。
