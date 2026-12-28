# Lumichera 插件中心第十次代码审阅

2026 年 12 月 29 日，复审基于提交 `e28655f` 和当前工作区的未提交修改。[上轮报告](./project-review-ninth-pass.md)中的两项问题均已修复。本轮发现两项中优先级问题，集中在 `verify-release` 读取的外部 JSON 文件。建议优先处理验包失败后仍保留旧成功报告的情况。

**修复状态：**外部 JSON 已使用共享严格解析，解析失败会更新完整报告和公开摘要；已添加回归测试。下文保留修复前的复现结果。

## 1. 中优先级 · 外部 JSON 解析失败时，旧报告仍显示成功

包内清单和配置文件共用[严格解析函数](../app/manifest.py#L324)。[发布清单](../app/verifier.py#L405)和[附件身份文件](../app/cli.py#L77)仍直接使用 `json.loads()`。两处都处理普通 JSON 语法错误，但深层嵌套引发的 `RecursionError` 和超长整数引发的 `ValueError` 会中断报告生成。

另一个触发条件是发布清单的 `artifacts[0].file` 包含未配对代理码位。[文件名检查](../app/verifier.py#L105)允许该值进入报告，[报告写入函数](../app/cli.py#L58)在 UTF-8 编码时抛出 `UnicodeEncodeError`。预先编码保护了旧文件，但本次失败没有写入新报告。

### 复现与结果

使用[有效的 Storage 发布样本](../tests/test_storage_alignment.py#L761)，每次只修改一份外部 JSON。执行以下命令，测试附件身份文件时额外传入 `--asset-identities meta.json`。

```powershell
python -m app verify-release --plugin-id acme_storage --release-assets release-assets.json --tag v1.0.0 --no-prerelease --output full.json --public-output public.json
```

先使用不存在的报告路径，再预置两份包含 `{"ok":true,"previous":true}` 的报告，重复运行。深层数组由 4,000 个 `[`、一个 `0` 和 4,000 个 `]` 组成。超长整数由 5,000 个数字 `1` 组成，本机 Python 的整数转换上限为 4,300 位。

| 输入 | 退出码 | 标准输出 | 完整报告与公开摘要 |
| --- | ---: | --- | --- |
| 正常发布清单 | 0 | JSON，`ok` 为 `true` | 均更新为成功 |
| 发布清单或附件身份文件仅含 `{` | 1 | JSON，`ok` 为 `false` | 均更新为失败 |
| 任一外部文件为深层数组 | 1 | 空 | 均未生成，已有报告保持原样 |
| 发布清单的 `schema_version` 或附件身份文件的 `id` 为超长整数 | 1 | 空 | 均未生成，已有报告保持原样 |
| 发布清单的 `file` 为 `"a\ud800.zip"` | 1 | 空 | 均未生成，已有报告保持原样 |

三类异常均在标准错误中输出回溯。重复测试时，两份旧报告仍包含 `ok` 为 `true` 和 `previous` 为 `true`。如果自动化流程在命令失败后继续收集产物，会读到上次的结果。[报告用途](../README.md#L244)

建议将严格解析函数提取为共用入口，供两份外部文件使用。将解析失败转换为现有的 `RELEASE_ASSETS_PARSE_ERROR` 或 `ASSET_IDENTITIES_INVALID`，避免将无法编码的原始字段写入错误报告。保留当前的原子替换方式，并验证失败时两份报告都更新为 `ok` 为 `false`。

## 2. 中优先级 · 重复的附件列表会改变发布验包结论

[发布清单校验](../app/verifier.py#L119)要求 `artifacts` 为非空数组。默认 JSON 解析只保留最后一个同名字段，因此校验阶段无法发现重复声明。

在同一份有效发布清单的顶层加入第二个 `"artifacts":[]`，沿用上面的命令。将空数组放在原列表前，退出码为 0，两份报告均为成功。将空数组放在原列表后，退出码为 1，两份报告均为失败。两个样本的 ZIP 内容相同。

建议在解析阶段拒绝同一对象内的重复键，并对两种顺序、嵌套附件字段及身份文件中的重复键增加回归用例。正常清单应继续通过。

## 上轮修复复测

- **Unicode**。正常字符串和合法代理对 `\ud83d\ude00` 均通过。单独的 `\ud800`、`\udfff` 放入清单描述，以及未配对码位放入名称或对象键时，两个验包命令均返回退出码 1 和有效 JSON。已有发布报告更新为 `ok` 为 `false`。[字符串及键检查](../app/manifest.py#L347) · [回归测试](../tests/test_storage_alignment.py#L898)
- **深层 JSON**。清单描述和配置文件分别使用 4,000 层嵌套数组时，两条命令均返回结构化失败结果，发布报告可读取，标准错误为空。[异常转换](../app/manifest.py#L344)
- **报告写入**。编码失败和模拟替换失败时，原报告内容保留，目录中没有残留临时文件。[写入回归测试](../tests/test_storage_alignment.py#L884)

## 验证范围

`python -B -m unittest discover -s tests -q` 的 64 项测试全部通过，无跳过。`git diff --check HEAD` 和 `node --check app/panel_assets/panel.js` 均通过。额外实验使用 Windows 上的 Python 3.13.14 和临时发布目录。同步测试使用本地站点，未连接官方目录、运行 Lumichera 安装器或执行浏览器端到端预览。
