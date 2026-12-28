# Lumichera 插件中心第四次代码审阅

2026 年 12 月 28 日，审阅基于提交 `b6bdad1` 和当前工作区的未提交修改。[上轮报告](./project-review-third-pass.md)中的尾随点和空格问题已修复。本轮发现一项高优先级问题，Windows 解压时替换非法字符仍会造成文件覆盖或目录冲突。

**修复状态：**Windows、通用及未限定目标已拒绝这些非法字符，发布验包也增加了回归测试。下文保留修复前的复现结果。

## 高优先级 · Windows 解压时不同文件名可能映射到同一路径

[ZIP 路径规范化](../app/manifest.py#L1750)仅检查首段中的冒号。[Windows 目标检查](../app/manifest.py#L2059)拒绝尾随点和空格，并按小写路径检查冲突。包内的 `dir/a?b` 和 `dir/a_b` 因此被视为不同文件。Windows 上的 Python 3.13.14 标准库在解压时将 `: < > | " ? *` 中的字符替换为下划线，两个文件都会写入 `dir/a_b`。

用[有效的 Storage 发布样本](../tests/test_storage_alignment.py#L691)分别生成以下 ZIP。每组按表中顺序追加两个文件，内容依次为 ASCII 字符 `0` 和 `1`。执行 `python -m app inspect sample.zip --os windows --json`，再用[发布验包测试中的参数](../tests/test_storage_alignment.py#L712)运行 `verify-release`。每组均在新的 Windows 临时目录中调用 `zipfile.ZipFile.extractall()`。

| 追加文件 | `inspect` 退出码 | `verify-release` 报告 `ok` | 实际解压结果 |
| --- | ---: | --- | --- |
| `dir/a?b`、`dir/a_b` | 0 | `true` | 仅剩 `dir/a_b`，内容为 `1` |
| `dir/a:b`、`dir/a_b` | 0 | `true` | 仅剩 `dir/a_b`，内容为 `1` |
| `dir/a?b`、`dir/a_b/child` | 0 | `true` | 抛出 `FileNotFoundError` |

交换第一组的写入顺序后，解压仍只保留最后写入的内容。单独放入 `dir/a?b` 也会在解压时改名为 `dir/a_b`。批量验包将制品的目标平台[传给同一个检查函数](../app/verifier.py#L546)，因此这类包也能通过发布检查。

建议在现有 Windows 路径段检查中拒绝上述字符，覆盖文件和目录的每一级名称，并在错误中保留原始条目名。回归用例应覆盖单个非法名称、两个名称映射到同一文件和父目录冲突，分别验证 Windows、通用、默认目标及 Linux 目标。Linux 目标应保留合法的 `?` 等字符。

## 上轮修复复测

使用[有效插件样本](../tests/test_storage_alignment.py#L616)，分别在文件 `extra` 后追加 `extra.`、`extra␠`、`extra./child` 和 `extra␠/child`，其中 `␠` 表示一个 ASCII 空格。四组在 `--os windows` 下均返回退出码 1，错误信息包含原始条目名。通用目标及省略目标且清单声明 Windows 时均拒绝，显式指定 Linux 时均通过。发布验包对正常包返回 `ok: true`，对 `extra` 与 `extra.` 组合返回 `ok: false`。

[新增路径测试](../tests/test_storage_alignment.py#L551)覆盖反向顺序、显式目录和反斜杠分隔符。[默认目标测试](../tests/test_storage_alignment.py#L582)验证了空平台列表、`any` 和仅声明 Linux 的清单。中英文使用说明已同步更新。 [中文说明](../README.md#L163) · [英文说明](../README.en.md#L163)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 51 项测试全部通过，无跳过。`node --check` 和 `git diff --check b6bdad1` 均通过。解压实验使用本机 Windows 和 Python 标准库，未运行 Lumichera 安装器。同步测试使用本地测试站点，未连接官方目录或进行浏览器端到端预览。
