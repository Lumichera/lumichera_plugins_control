# Lumichera 插件中心第七次代码审阅

2026 年 12 月 28 日，复审基于提交 `b6bdad1` 和当前工作区的未提交修改。[上轮报告](./project-review-sixth-pass.md)中的普通附件文件名不一致问题已修复。本轮发现两项中优先级问题，分别涉及显式目录校验和损坏的 ZIP 文件名对自动化报告的影响。

**修复状态：**显式目录须为空且已纳入完整性检查；文件名编码错误会生成正常的失败报告。已添加回归测试，下文保留修复前的复现结果。

## 1. 中优先级 · 显式目录跳过本地文件头和 CRC 检查

[验包入口](../app/manifest.py#L2004)将目录路径加入集合后立即继续遍历。后续[成员校验](../app/manifest.py#L2024)只处理文件集合，因此显式目录没有经过新增的本地文件头检查，目录条目携带的数据也没有计入解压总量或参与 CRC 校验。[使用说明](../README.md#L163)列出了文件头、解压大小和 CRC 检查。

使用[有效的 Storage 发布样本](../tests/test_storage_alignment.py#L758)，在每份临时包中追加 `docs/`。分别执行 `python -m app inspect <包路径> --os windows --json` 和[发布验包测试](../tests/test_storage_alignment.py#L779)中的 `verify-release` 命令。对照 Python 标准库的 `ZipFile.testzip()` 结果。

| 显式目录样本 | `inspect` | `verify-release` | `testzip()` |
| --- | --- | --- | --- |
| 正常空目录 | 退出码 0 | `ok` 为 `true` | `None` |
| 仅把本地文件头中的 `docs/` 改成 `data/` | 退出码 0 | `ok` 为 `true` | `docs/` |
| 目录条目携带 `hello`，仅将数据改成 `Hello` | 退出码 0 | `ok` 为 `true` | `docs/` |

名称不一致的样本在 `ZIP_STORED` 和 `ZIP_DEFLATED` 下均复现。数据损坏样本使用 `ZIP_STORED`，保留原 CRC。普通空目录可以正常通过。标准库的 `testzip()` 返回首个校验失败的条目名。

建议对所有条目执行本地文件头一致性检查，并明确目录数据的处理规则。若目录只允许空内容，可拒绝声明非零解压大小的目录，并校验空目录的 CRC。若允许目录携带数据，则应将其纳入大小预算和完整性检查。回归测试应保留正常空目录，包括 DEFLATE 压缩的空目录。

## 2. 中优先级 · 中央目录文件名编码损坏时，验包命令无法生成 JSON 报告

[打开 ZIP 的入口](../app/manifest.py#L1982)只捕获 `BadZipFile`。当中央目录中标记为 UTF-8 的文件名无法解码时，`ZipFile` 在枚举条目前抛出 `UnicodeDecodeError`。该异常越过了[单包检查](../app/cli.py#L169)和[发布验包](../app/verifier.py#L547)的 `ManifestValidationError` 处理。

在有效包中追加 `说明.txt`，正常样本的两个命令均成功。仅把中央目录中该名称的第一个 UTF-8 字节改为 `0xFF`，保留本地文件头和编码标记。`inspect --json` 和带 `--output` 的 `verify-release` 都返回退出码 1，标准输出为空，标准错误包含 `UnicodeDecodeError` 回溯。指定的发布报告文件没有生成。依赖 JSON 结果的调用方因此无法读取失败原因。

建议在 `ZipFile(stream)` 处将 `UnicodeDecodeError` 转为 `ManifestValidationError`，沿用现有的错误报告流程。测试应确认正常中文名称通过，损坏样本返回可解析的 JSON，发布报告写入 `ok` 为 `false` 的结果。

## 上轮修复复测

[新增的本地文件头检查](../app/manifest.py#L1881)在独立解压之前调用 `ZipFile.open()`。分别用 `ZIP_STORED` 和 `ZIP_DEFLATED` 追加内容为 `hello` 的 `notes.txt`。正常包的两个命令均返回退出码 0。仅将本地文件名改为 `other.txt` 后，两种压缩方式的 `inspect` 和 `verify-release` 都返回退出码 1，`ok` 为 `false`，与标准库检查结果一致。[新增回归测试](../tests/test_storage_alignment.py#L779)还覆盖了附件数据损坏。

## 验证范围

`python -B -m unittest discover -s tests -q` 的 58 项测试全部通过，无跳过。`node --check` 和 `git diff --check b6bdad1` 均通过。额外实验使用 Windows 上的 Python 3.13.14 和临时 ZIP。同步测试使用本地站点，未运行 Lumichera 安装器、连接官方目录或执行浏览器端到端预览。
