# Lumichera 插件中心第八次代码审阅

2026 年 12 月 28 日，复审基于提交 `b6bdad1` 和当前工作区的未提交修改。[上轮报告](./project-review-seventh-pass.md)中的显式目录检查和中央目录文件名解码问题均已修复。本轮另发现两处会中断 JSON 报告生成的异常，以及一处清单版本歧义。

**修复状态：**三项问题均已修复并添加回归测试；下文保留修复前的复现结果。

## 1. 中优先级 · BZIP2 和 LZMA 附件的本地文件名解码错误会中断报告生成

[ZIP 打开入口](../app/manifest.py#L1984)现在处理中央目录的 `UnicodeDecodeError`。[未压缩和 DEFLATE 分支](../app/manifest.py#L1881)也会处理本地文件头的解码异常。其他压缩方式走[标准库读取分支](../app/manifest.py#L1954)，其[异常处理](../app/manifest.py#L1962)遗漏了 `UnicodeDecodeError`。

使用[有效的 Storage 发布样本](../tests/test_storage_alignment.py#L758)，追加内容为 `hello` 的 `说明.txt`。分别使用四种压缩方式生成对照包。正常附件均通过。仅将本地文件头中该名称的首个 UTF-8 字节改成 `0xFF`，保持中央目录、编码标记和数据不变。执行 `python -m app inspect <包路径> --os windows --json`，再按[发布测试参数](../tests/test_storage_alignment.py#L812)运行带 `--output` 的 `verify-release`，每组使用独立报告路径。

| 压缩方式 | 两个命令的退出码 | 标准输出 | 发布报告 |
| --- | ---: | --- | --- |
| `ZIP_STORED`、`ZIP_DEFLATED` | 1 | JSON，`ok` 为 `false` | 已生成，`ok` 为 `false` |
| `ZIP_BZIP2`、`ZIP_LZMA` | 1 | 空 | 未生成 |

后两组的标准错误包含 `UnicodeDecodeError` 回溯。建议在标准库读取分支中捕获该异常，转为包含条目名的 `ManifestValidationError`。回归测试应区分本地文件头和中央目录，并检查两种命令的 JSON 输出及报告文件。

## 2. 中优先级 · 清单中的超长整数使验包命令退出且缺少报告

[清单解析](../app/manifest.py#L1581)只捕获 `JSONDecodeError`。在本机 Python 3.13.14 的默认设置下，超过 4,300 位的整数会使 `json.loads()` 抛出 `ValueError`。异常在字段类型校验前发生，越过了[单包检查](../app/cli.py#L169)和[发布验包](../app/verifier.py#L547)的错误处理。

将有效清单顶层 `version` 的原值替换为由 5,000 个数字 `1` 组成的 JSON 整数，重新打包。该样本只修改了一个字段。两个命令均返回退出码 1，标准输出为空，标准错误包含整数转换限制的 `ValueError` 回溯。指定的发布报告未生成。正常的字符串版本 `1.0.0` 通过了同样的检查。

建议在 JSON 解析阶段将数值转换错误统一转换为 `ManifestValidationError`，保留现有的语法错误行号。回归测试可根据运行时的整数转换上限构造输入，并断言结构化失败结果。

## 3. 中优先级 · 清单重复版本字段会按出现顺序改变验包结果

[清单解析](../app/manifest.py#L1586)使用 `json.loads()` 的默认行为，重复键取最后一个值。项目已有[严格 JSON 解析函数](../app/manifest.py#L324)，用于配置文件并拒绝重复键。

在有效 Storage 清单的顶层额外插入 `"version":"2.0.0"`，保留原有 `"version":"1.0.0"`。将新增字段放在原字段前，`inspect` 报告版本 `1.0.0`，`verify-release` 对标签 `v1.0.0` 返回成功。将新增字段移至末尾，`inspect` 报告版本 `2.0.0`，发布验包失败。两个样本都通过了单包检查。

建议复用严格解析函数，拒绝同一对象内的重复键，并将解析错误转换为 `ManifestValidationError`。测试应覆盖两种字段顺序及嵌套对象，保留不同对象使用同名字段的合法情况。

## 上轮修复复测

- **显式目录**。未压缩和 DEFLATE 空目录均通过。仅将本地名称 `docs/` 改为 `data/`、加入非空目录数据或损坏目录数据的 CRC 时，两个命令均返回退出码 1，报告中 `ok` 为 `false`。中英文说明已明确要求目录为空。[目录检查](../app/manifest.py#L2006) · [回归测试](../tests/test_storage_alignment.py#L779) · [中文说明](../README.md#L163) · [英文说明](../README.en.md#L163)
- **中央目录编码**。正常中文文件名通过。仅损坏中央目录中的 UTF-8 文件名时，两个命令均返回退出码 1，标准输出可解析，指定的发布报告已生成，`ok` 为 `false`。标准错误为空。[回归测试](../tests/test_storage_alignment.py#L812)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 60 项测试全部通过，无跳过。单独运行两项版本回归测试，确认 Node.js 用例已执行。`node --check` 和 `git diff --check b6bdad1` 均通过。额外实验使用 Windows 上的 Python 3.13.14 和临时 ZIP。同步测试使用本地站点，未运行 Lumichera 安装器、连接官方目录或执行浏览器端到端预览。
