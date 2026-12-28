# Lumichera 插件中心第九次代码审阅

2026 年 12 月 28 日，复审基于提交 `b6bdad1` 和当前工作区的未提交修改。[上轮报告](./project-review-eighth-pass.md)中的三项问题均已修复。本轮复现了两项中优先级问题，均会影响自动化验包报告。建议优先处理会清空已有报告的 Unicode 编码错误。

**修复状态：**两项问题均已修复，报告文件使用临时文件替换，并已增加回归测试；下文保留修复前的复现结果。

## 1. 中优先级 · 未配对的 Unicode 代理码位会导致发布报告变成空文件

[清单解析](../app/manifest.py#L1581)接受 JSON 中的转义序列 `\ud800` 和 `\udfff`。它们单独出现时无法编码为 UTF-8。[清单字段检查](../app/manifest.py#L1431)允许这些字符进入 `description`，[发布报告](../app/verifier.py#L713)直接使用该字段。[JSON 序列化](../app/cli.py#L52)设置了 `ensure_ascii=False`，因此[写入报告](../app/cli.py#L129)时会触发 `UnicodeEncodeError`。此时目标文件已经打开并清空。

使用[有效的 Storage 发布样本](../tests/test_storage_alignment.py#L760)，仅替换清单顶层 `description` 的值。每次重新打包，执行 `python -m app inspect <包路径> --os windows --json`，再按[发布测试参数](../tests/test_storage_alignment.py#L847)执行带 `--output` 的 `verify-release`。下表列出实际写入 JSON 的字符串字面量。

| `description` | 单包检查 | 发布验包 | 发布报告 |
| --- | --- | --- | --- |
| `"abc"` | 成功 | 成功 | 有效 JSON |
| `"\ud83d\ude00"` | 成功 | 成功 | 有效 JSON |
| `"\ud800"` | 成功 | 退出码 1，标准输出为空 | 0 字节 |
| `"\udfff"` | 成功 | 退出码 1，标准输出为空 | 0 字节 |

在已有报告路径上重复测试，原有内容也被清空。将同一未配对码位放入 `name` 时，[名称长度检查](../app/manifest.py#L1420)提前触发编码错误，两条命令均未输出 JSON。

建议在解析后校验所有字符串和对象键能否编码为 UTF-8，将错误转换为 `ManifestValidationError`，并保留合法代理对。发布报告可先完成 UTF-8 编码，再写入同目录临时文件并替换目标文件，避免写入失败时丢失旧报告。回归测试应覆盖正常字符串、合法代理对、单独的高低代理码位及已有报告文件。

## 2. 中优先级 · 深层 JSON 会中断清单和配置文件的错误报告

[严格 JSON 解析函数](../app/manifest.py#L324)同时用于[清单](../app/manifest.py#L1586)和[配置文件](../app/manifest.py#L935)。`json.loads()` 遇到过深嵌套时会抛出 `RecursionError`。两处调用方捕获 `ValueError`，因此该异常会越过验包的结构化错误处理。

在有效样本中分别进行以下两次独立修改。用 4,000 个 `[`、一个 `0` 和 4,000 个 `]` 组成嵌套数组，先用它替换清单的 `description`，再在另一份包中用它替换整份配置文件。两个样本均在各自的文件大小上限内。

两条验包命令均返回退出码 1，标准输出为空，标准错误包含 `RecursionError` 回溯。指定的发布报告未生成。作为对照，将 `description` 设为 `[[0]]` 时，两个命令均返回可解析的失败 JSON，发布报告中 `ok` 为 `false`。

建议在共用解析函数中捕获 `RecursionError`，转换为说明嵌套过深的 `ValueError`，由现有调用方生成验包错误。测试应分别覆盖清单和配置文件，确认命令返回结构化失败结果且发布报告可读取。

## 上轮修复复测

- **附件文件名解码**。分别使用 `ZIP_STORED`、`ZIP_DEFLATED`、`ZIP_BZIP2` 和 `ZIP_LZMA`，仅把本地文件头中 `说明.txt` 的首个 UTF-8 字节改成 `0xFF`。四组均被两个命令拒绝，退出码为 1，标准输出和发布报告均为有效 JSON，`ok` 为 `false`。[回归测试](../tests/test_storage_alignment.py#L814)
- **超长整数**。将顶层 `version` 改为 5,000 位 JSON 整数，两条命令均返回结构化失败结果，发布报告正常生成。[回归测试](../tests/test_storage_alignment.py#L847)
- **重复键**。在原 `version` 前后分别插入另一个版本字段，两种顺序均被拒绝。嵌套的 `runtime.command` 重复键和 `NaN` 也被拒绝。正常清单通过。中英文说明已更新。[中文说明](../README.md#L165) · [英文说明](../README.en.md#L165)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 62 项测试全部通过，无跳过。另单独运行两项版本回归测试，确认 Node.js 用例已执行。`node --check` 和 `git diff --check b6bdad1` 均通过。额外实验使用 Windows 上的 Python 3.13.14 和临时 ZIP。同步测试使用本地站点，未连接官方目录、运行 Lumichera 安装器或执行浏览器端到端预览。
