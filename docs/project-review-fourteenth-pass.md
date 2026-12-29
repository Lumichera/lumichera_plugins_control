# Lumichera 插件中心第十四次代码审阅

2026 年 12 月 29 日，复审基于提交 `4317f32` 及工作区中的撤销规则修改。[上轮报告](./project-review-thirteenth-pass.md)中的公开摘要计数问题已修复。本轮发现一项中优先级问题。面板产物校验可能接受与目录中制品身份不一致的验包摘要，页面会把这份摘要的通过状态显示在当前版本上。

## 中优先级 · 产物校验未核对公开摘要与目录中的制品身份

[构建时的摘要关联](../app/panel_builder.py#L642)会核对仓库、提交、发布 ID 和制品信息。如果发布 ID 或制品 SHA-256 不一致，构建会跳过该摘要并给出警告。[产物校验](../app/panel_builder.py#L1179)逐项检查摘要格式、插件 ID、版本和重复项，但没有调用[制品身份核对函数](../app/panel_builder.py#L655)。

前端[按插件 ID 和版本查找摘要](../app/panel_assets/panel.js#L1715)，[详情页](../app/panel_assets/panel.js#L2212)用该摘要的 `ok` 值决定是否显示[静态验包通过](../app/panel_assets/panel.js#L2388)。如果摘要来自不同的发布或制品，用户可能误以为当前安装包已通过检查。

### 复现与结果

使用[目录样本](../tests/test_panel_builder_and_contract.py#L32)、[空撤销清单](../tests/test_panel_builder_and_contract.py#L80)和[公开摘要样本](../tests/test_panel_builder_and_contract.py#L90)生成站点。每组实验都从正常站点开始。

```powershell
python -m app build-panel --catalog cat.json --revocations rev.json --verifications public.json --output-dir site
python -m app verify-panel --dir site
```

单独修改生成的 `data/verifications.json` 中第一条摘要的 `release.release_id` 或 `artifacts[0].sha256`。重新计算该文件的字节长度和 SHA-256，更新 `panel-config.json` 中的 `integrity.verifications`，保留原目录、版本和 `ok` 值。再次运行 `verify-panel`。另将同一份修改后的摘要作为构建输入，对照构建结果。

| 摘要内容 | 构建保留的摘要数 | 产物校验退出码 | 前端查到的 `ok` |
| --- | ---: | ---: | --- |
| 原始摘要 | 1 | 0 | `true` |
| 发布 ID 从 `464333270` 改为 `464333271` | 0 | 0 | `true` |
| 制品 SHA-256 改为 64 个 `b` | 0 | 0 | `true` |

在 Node.js 中运行生成站点的[摘要校验循环](../app/panel_assets/panel.js#L2650)和查找函数，确认两份不匹配的摘要均能按当前版本取回。实验重新计算了文件摘要，以单独验证跨文件的一致性。

建议在产物校验中复用构建时的目录索引和身份核对逻辑。找不到对应版本或身份不一致时，返回包含插件 ID、版本和具体字段的 `PanelBuildError`。回归测试应覆盖正常摘要、发布 ID 不一致、制品哈希不一致及目录中不存在的版本。

## 上轮修复复测

[计数校验](../app/verifier.py#L764)已将顶层 `error_count` 和 `warning_count` 限定为 0 至 `9007199254740991`。分别使用两个字段测试，取 0 或上限时，构建保留一条摘要且产物校验通过。取 `9007199254740992` 或 `9007199254740993` 时，构建返回退出码 1 和 `ok` 为 `false` 的 JSON。单独修改已生成的摘要为超限值并更新文件长度和摘要后，两个字段均被产物校验拒绝。[构建测试](../tests/test_panel_builder_and_contract.py#L186) · [产物测试](../tests/test_panel_builder_and_contract.py#L213)

## 撤销规则复测

[版本范围解析](../app/semver.py#L318)已拒绝空白和超过 64 位有符号整数上限的版本数字段。构建接受 `>=1.0.0,<2.0.0` 和 `9223372036854775807.0.0`，拒绝带空格的 `>=1.0.0, <2.0.0` 和 `9223372036854775808.0.0`。[规则测试](../tests/test_panel_builder_and_contract.py#L157)还覆盖了未知字段和不适用字段的空值。

## 验证范围

最新工作区的 `python -B -m unittest discover -s tests -q` 共 75 项测试全部通过，无跳过。`git diff --check HEAD` 和 `node --check app/panel_assets/panel.js` 均通过。额外验证使用临时目录和 Node.js，执行了前端摘要校验与查找函数，未执行浏览器端到端预览。撤销规则仅在本项目中验证，未运行宿主程序。
