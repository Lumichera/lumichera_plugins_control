# Lumichera 插件中心第五次代码审阅

2026 年 12 月 28 日，基于提交 `b6bdad1` 和当前工作区的未提交修改复审。[上轮报告](./project-review-fourth-pass.md)中的三组 Windows 文件名冲突均已修复。本轮另发现两项路径校验问题。建议优先检查 ZIP 原始名称中的空字节，再补齐 Windows 控制字符检查。

**修复状态：**两项问题均已修复，并添加路径检查和发布验包回归测试；下文保留修复前的复现结果。

## 1. 高优先级 · ZIP 原始名称中的空字节被截断后通过验包

[路径规范化](../app/manifest.py#L1748)会拒绝空字节，但[调用方](../app/manifest.py#L1996)传入的是 `info.filename`。Python 3.13.14 的 `zipfile` 已在第一个空字节处截断这个字段，完整名称仍保留在 `info.orig_filename`。因此，检查时看到的路径和 ZIP 中记录的路径不同。

用[有效的 Storage 发布样本](../tests/test_storage_alignment.py#L722)生成临时包，追加内容为 `0` 的文件 `dir/a#b`。在 ZIP 本地文件头和中央目录的两处文件名中，将 `#` 替换为一个空字节，保持名称长度不变。读取最后一个条目时，`orig_filename` 为 `dir/a\x00b`，`filename` 为 `dir/a`。

`inspect --json` 在 Windows、Linux、`any` 和省略 `--os` 时均返回退出码 0。`verify-release` 返回退出码 0，报告中 `ok` 为 `true`。在 Windows 临时目录用 Python 标准库解压后，文件名为 `dir/a`，内容为 `0`。

建议在遍历所有 ZIP 条目时，先检查 `info.orig_filename` 中是否存在空字节，再使用现有规范化逻辑。对所有目标平台执行该检查，错误信息使用原始名称的转义表示。回归测试应直接构造包含空字节的 ZIP 文件名，因为常规 `writestr()` 会提前截断名称。

## 2. 中优先级 · Windows 目标仍接受无法解压的控制字符

[Windows 路径检查](../app/manifest.py#L2057)覆盖了七个非法字符及尾随点和空格，但未检查 U+0001 至 U+001F。使用相同的有效样本，每次追加一个文件，分别将 `dir/a` 和 `b` 之间的字符设为 `\x01`、`\t`、`\n` 或 `\x1f`。四组均通过 `inspect --os windows --json`，在本机使用 `zipfile.ZipFile.extractall()` 解压时均抛出 `OSError`，错误号为 22。普通文件 `dir/normal` 在相同目录下可正常解压。

制表符样本也通过了 `any`、默认目标和 Linux 检查。Windows 发布验包返回退出码 0，报告中 `ok` 为 `true`。[发布检查](../app/verifier.py#L546)使用制品声明的平台调用同一验包函数。

建议在 Windows、通用及未限定平台的原始路径检查中拒绝这些控制字符，覆盖文件名和父目录。测试应包括边界字符、制表符和换行符，并验证 Linux 目标仍能接受合法的非空字节名称。

## 上轮修复与本次规则变更

- **Windows 非法字符**。重新生成上轮三组样本，包含 `dir/a?b` 与 `dir/a_b`、`dir/a:b` 与 `dir/a_b`、`dir/a?b` 与 `dir/a_b/child`。Windows、`any` 和默认目标均拒绝，Linux 目标通过。三组发布验包均返回退出码 1，报告中 `ok` 为 `false`。反向写入顺序也被拒绝。新增测试覆盖七种字符、单独条目和目录冲突。[路径测试](../tests/test_storage_alignment.py#L592) · [发布测试](../tests/test_storage_alignment.py#L743)
- **Storage 配置**。删除有效样本清单中的 `config_schema` 后，四种目标的 `inspect` 均报错，发布验包也失败。默认模板会生成 `config.schema.json` 并将其列入 `runtime.required_files`。中英文说明均已注明该字段必填。[配置测试](../tests/test_storage_alignment.py#L256) · [中文说明](../README.md#L168) · [英文说明](../README.en.md#L168)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 54 项测试全部通过，无跳过。`node --check` 和 `git diff --check b6bdad1` 均通过。解压实验使用本机 Windows 和 Python 3.13.14 标准库，未运行 Lumichera 安装器。同步测试使用本地站点，未连接官方目录或执行浏览器端到端预览。
