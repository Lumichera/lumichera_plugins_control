# Lumichera 插件中心第三次代码审阅

2026 年 12 月 28 日，审阅基于提交 `b6bdad1` 和当前工作区的未提交修改。 [上次复审](./project-review-follow-up.md) 中的两项 ZIP 问题均已修复。新增一项高优先级发现，涉及 Windows 解压时的文件覆盖和目录冲突。

**修复状态：**Windows、通用和未限定目标已拒绝以点或空格结尾的路径段，并增加回归测试；下文保留修复前的复现结果。

## 高优先级 · Windows 路径末尾的点和空格会导致文件覆盖

[ZIP 路径规范化](../app/manifest.py#L1750) 保留路径段末尾的点和空格。[冲突检查](../app/manifest.py#L1774) 在 Windows 模式下将路径转为小写，但仍将 `extra`、`extra.` 和 `extra ` 视为不同名称。Windows 上使用 Python 标准库解压时，这些名称会落到同一个文件上。

使用[有效的 Storage 插件样本](../tests/test_storage_alignment.py#L568)，每次重新生成 ZIP，按顺序追加两个条目，内容分别为 ASCII 字符 `0` 和 `1`。执行 `python -m app inspect sample.zip --os windows --json`，再用 `zipfile.ZipFile.extractall()` 解压到新的 Windows 临时目录。下表中的 `␠` 表示一个 ASCII 空格。

| 追加条目 | 验包退出码 | 解压结果 |
| --- | ---: | --- |
| `extra`、`extra.` | 0 | 仅剩 `extra`，内容为 `1` |
| `extra`、`extra␠` | 0 | 仅剩 `extra`，内容为 `1` |
| `extra`、`extra./child` | 0 | `FileNotFoundError` |
| `extra`、`extra␠/child` | 0 | `FileNotFoundError` |

前两组中，后写入的条目覆盖了先写入的文件。交换 `extra` 和 `extra.` 的顺序后，仍只保留最后写入的内容。后两组中，解压程序尝试把已有文件当作目录使用。上述四组在 `--os any` 和省略 `--os` 时也通过了检查。发布验包同样[调用该检查](../app/verifier.py#L546)，并传入制品的目标平台。

建议在[确定目标平台](../app/manifest.py#L2056)后，对 Windows、通用和未限定平台的包逐段检查文件与目录路径，拒绝以点或空格结尾的路径段。错误信息应保留原始条目名，便于定位。回归测试应覆盖两种条目顺序、嵌套目录、默认平台及 Linux 目标，确保 Linux 仍可使用这些名称。

## 上轮修复复测

### 深层路径内存开销

新的[冲突检查](../app/manifest.py#L1774)将规范化路径排序，再用二分查找定位子路径。复测沿用上轮的单文件 ZIP，文件名由 `a/` 重复 4,000 次后接 `file` 组成。另将该条目加入有效的 Storage 插件包，用 Windows 目标检查。以下为 `tracemalloc` 记录的 Python 峰值分配量。

| 样本 | ZIP 大小（字节） | 修复前（字节） | 修复后（字节） |
| --- | ---: | ---: | ---: |
| 单文件 ZIP | 16,106 | 16,329,835 | 92,576 |
| 有效插件包 | 17,312 | 16,394,525 | 99,615 |

单文件 ZIP 完成路径检查后因缺少清单被拒绝。有效插件包通过检查，峰值分配量下降约 99.4%。[新增回归测试](../tests/test_storage_alignment.py#L551)也通过了 3,000 层路径的内存上限检查。

### 大小写和父目录冲突

`extra` 与 `EXTRA/child` 在两种顺序下均被 Windows、通用和默认目标拒绝，Linux 目标通过。加入 `extra-other` 后，`extra` 与 `extra/child` 的冲突仍能被识别。[平台回归测试](../tests/test_storage_alignment.py#L528)还覆盖了大小写不同的同名文件和显式目录。

### 面板升级说明

[中文说明](../README.md#L91)和[英文说明](../README.en.md#L91)均已补充静态资源摘要及旧缓存的升级要求。缺少摘要的旧缓存需要先联网运行一次 `sync-preview`，重建后才能离线使用。

## 验证范围

`python -B -m unittest discover -s tests -q` 的 49 项测试全部通过，无跳过。单独运行了两项版本回归测试，确认 Node.js 比较用例已执行。`node --check` 和 `git diff --check b6bdad1` 均通过。

解压实验使用本机 Windows 和 Python 标准库，未运行 Lumichera 安装器。同步测试使用本地站点，未连接官方目录或执行浏览器端到端预览。
