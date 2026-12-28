# Lumichera 插件中心第十一次代码审阅

2026 年 12 月 29 日，复审基于提交 `e28655f` 和当前工作区的修改，包含新增的共享 JSON 解析模块。[上轮报告](./project-review-tenth-pass.md)中的两项问题均已修复。本轮发现两项面板问题。建议优先处理构建和校验均成功、前端却无法加载目录的情况。

**修复状态：**面板构建、校验及签名目标同步均采用严格 JSON 解析；已补充回归测试，下文保留修复前的复现结果。

## 1. 高优先级 · 面板验收通过后仍可能无法显示插件目录

[面板输入读取](../app/panel_builder.py#L140)和[产物校验](../app/panel_builder.py#L1161)使用 Python 默认的 `json.loads()`，接受 `NaN` 和 `Infinity`。构建时[原样复制目录与撤销清单](../app/panel_builder.py#L1027)，因此产物的摘要与原始字节一致。前端在核对大小和摘要后调用 `JSON.parse()`，遇到这两种常量会抛出 `FETCH_JSON_PARSE_ERROR`。任一文件加载失败都会中断[目录初始化](../app/panel_assets/panel.js#L2634)。[前端解析](../app/panel_assets/panel.js#L2605)

使用[插件目录样本](../tests/test_panel_builder_and_contract.py#L26)和[撤销清单样本](../tests/test_panel_builder_and_contract.py#L74)，两份文件的修订号均为 1。每次只在其中一份 JSON 的顶层末尾加入 `"extra":NaN` 或 `"extra":Infinity`，保留原有字段。执行以下命令。

```powershell
python -m app build-panel --catalog cat.json --revocations rev.json --output-dir site
python -m app verify-panel --dir site
```

在 Node.js 中运行生成站点的 `fetchVerifiedJson()`，用本地文件模拟 `fetch` 响应，使用 Node.js 计算 SHA-256，并传入站点配置中的实际摘要和长度。

| 输入 | 构建与校验 | 前端加载 |
| --- | --- | --- |
| 两份正常样本 | 均成功，插件数为 1 | 两份数据均可解析 |
| 插件目录添加 `NaN` 或 `Infinity` | 两组均成功，插件数为 1 | 两组均返回 `FETCH_JSON_PARSE_ERROR` |
| 撤销清单添加 `NaN` 或 `Infinity` | 两组均成功，插件数为 1 | 两组均返回 `FETCH_JSON_PARSE_ERROR` |

建议在面板构建、产物校验及[同步读取目标](../app/registry_sync.py#L783)时统一使用[共享严格解析函数](../app/json_utils.py#L9)，保留原始文件字节用于摘要和复制。增加目录和撤销清单的回归测试，确认非法常量在构建阶段即被拒绝。另一个对照样本在目录原有 `revision: 1` 前插入 `revision: 99`，构建和校验均采用末尾的值 1。共享解析也能拒绝这种重复声明。

## 2. 中优先级 · 面板构建遇到深层 JSON 或超长整数时缺少错误报告

[输入解析](../app/panel_builder.py#L148)只处理编码错误和 `JSONDecodeError`。这两类异常会转换为 `PanelBuildError`，供[构建命令](../app/cli.py#L292)输出失败 JSON。深层嵌套触发的 `RecursionError` 和整数转换触发的 `ValueError` 未进入该处理流程。

沿用上述构建命令，分别将 `cat.json` 替换为 4,000 层嵌套数组和仅含 `revision` 的对象，后者的值为 5,000 个数字 `1` 组成的整数。两次均返回退出码 1，标准输出为空。标准错误分别包含 `RecursionError` 和超过 4,300 位转换上限的 `ValueError` 回溯。

建议将共享解析函数返回的 `ValueError` 转为带文件名的 `PanelBuildError`。测试应检查退出码、标准输出的 `ok` 字段和错误原因，并覆盖正常输入。

## 上轮修复复测

- **外部 JSON 错误**。发布清单和附件身份文件分别使用深层数组、超长整数及无效 JSON，另测试发布清单文件名中的未配对代理码位。每次预置两份带 `previous: true` 的成功报告。命令均返回退出码 1，标准输出及两份报告均为有效 JSON，`ok` 为 `false`，旧标记已移除。发布清单返回 `RELEASE_ASSETS_PARSE_ERROR`，身份文件返回 `ASSET_IDENTITIES_INVALID`。[发布清单入口](../app/verifier.py#L405) · [身份文件入口](../app/cli.py#L77)
- **重复字段**。空 `artifacts` 数组放在有效列表前后均被拒绝。重复的附件 `os` 和身份文件 `id` 也被拒绝。正常清单通过。新增测试同时覆盖了报告路径原先不存在的情况。[回归测试](../tests/test_storage_alignment.py#L884) · [中文说明](../README.md#L187) · [英文说明](../README.en.md#L187)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 65 项测试全部通过，无跳过。`git diff --check HEAD` 和 `node --check app/panel_assets/panel.js` 均通过。额外实验使用 Windows 上的 Python 3.13.14、Node.js 和临时目录。前端验证限于实际加载函数，未执行浏览器端到端预览。同步测试使用本地站点，未连接官方目录或运行 Lumichera 安装器。
