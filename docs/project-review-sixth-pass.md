# Lumichera 插件中心第六次代码审阅

2026 年 12 月 28 日，复审基于提交 `b6bdad1` 和当前工作区的未提交修改。[上轮报告](./project-review-fifth-pass.md)中的两项问题均已修复。本轮发现一项高优先级问题。ZIP 本地文件头与中央目录中的文件名不一致时，验包可能通过，但标准库无法读取对应附件。

**修复状态：**验包已检查本地文件头与中央目录的一致性，并增加两种压缩方式的检查及发布验包回归测试；下文保留修复前的复现结果。

## 高优先级 · 验包通过的附件无法读取

[ZIP 成员校验](../app/manifest.py#L1866)对未压缩和 DEFLATE 成员直接读取本地文件头，按文件名和扩展字段的长度[跳到数据起点](../app/manifest.py#L1884)，随后核对解压大小和 CRC32。这个分支没有比较本地文件名与中央目录中的名称。其他压缩方式使用的 [`ZipFile.open()`](../app/manifest.py#L1949)会检查两处名称是否一致。

[验包入口](../app/manifest.py#L2019)对每个文件执行上述检查。清单、配置等文件还会被单独读取，普通附件可能只经过这次检查。[发布验包](../app/verifier.py#L546)调用同一入口，因此也会接受此类附件。

### 复现与结果

1. 使用 [Storage 发布测试样本](../tests/test_storage_alignment.py#L758)生成有效的 Windows 插件包。追加内容为 `hello` 的普通附件 `notes.txt`，分别使用 `ZIP_STORED` 和 `ZIP_DEFLATED`。
2. 保留一份原包作为对照。另取一份，仅将本地文件头中的 `notes.txt` 改为等长的 `other.txt`。中央目录、文件数据和 CRC32 保持原值。
3. 运行 `python -m app inspect <包路径> --os windows --json`，再用[发布测试参数](../tests/test_storage_alignment.py#L779)运行 `verify-release`。用 Python `zipfile.ZipFile.testzip()` 检查包内文件。

| 压缩方式 | 本地文件名 | `inspect` 退出码 | `verify-release` 退出码及 `ok` | `testzip()` 返回值 |
| --- | --- | ---: | --- | --- |
| `ZIP_STORED` | `notes.txt` | 0 | 0，`true` | `None` |
| `ZIP_STORED` | `other.txt` | 0 | 0，`true` | `notes.txt` |
| `ZIP_DEFLATED` | `notes.txt` | 0 | 0，`true` | `None` |
| `ZIP_DEFLATED` | `other.txt` | 0 | 0，`true` | `notes.txt` |

直接读取修改后的未压缩附件时，标准库抛出 `BadZipFile`，指出中央目录中的 `notes.txt` 与本地文件头中的 `other.txt` 不一致。另一个对照样本只改动文件内容，两个验包命令均返回退出码 1，说明 CRC32 检查能识别内容损坏。

建议在独立解压前用 `ZipFile.open(info)` 打开并关闭成员，利用标准库检查本地文件头和名称，将 `BadZipFile` 转为包含条目名的 `ManifestValidationError`。保留现有的独立解压、大小限制和 CRC32 检查。回归测试应覆盖两种压缩方式、正常附件和名称不一致的附件，并核对发布报告的 `ok` 字段。

## 上轮修复复测

- **原始名称中的空字节**。将 `dir/a#b` 在本地文件头和中央目录中的 `#` 均替换为空字节。Windows、Linux、`any` 和省略 `--os` 的检查全部拒绝该包，错误保留转义后的原始名称。发布验包退出码为 1，`ok` 为 `false`。[原始名称检查](../app/manifest.py#L1994) · [回归测试](../tests/test_storage_alignment.py#L613)
- **Windows 控制字符**。分别测试 `\x01`、`\t`、`\n` 和 `\x1f`，另覆盖含制表符的父目录和含 `\x1f` 的显式目录。Windows、`any` 和默认目标均拒绝，显式 Linux 目标通过。Windows 发布验包均返回退出码 1，`ok` 为 `false`。正常文件 `dir/a b` 和空目录 `dir/extra/` 均通过。[平台检查](../app/manifest.py#L2059) · [路径测试](../tests/test_storage_alignment.py#L632) · [发布测试](../tests/test_storage_alignment.py#L779)

中英文文档均已说明空字节和控制字符的适用范围。[中文说明](../README.md#L163) · [英文说明](../README.en.md#L163)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 57 项测试全部通过，无跳过。`node --check` 和 `git diff --check b6bdad1` 均通过。附件读取实验使用本机 Windows 上的 Python 3.13.14 标准库，未运行 Lumichera 安装器。同步测试使用本地站点，未连接官方目录或执行浏览器端到端预览。
