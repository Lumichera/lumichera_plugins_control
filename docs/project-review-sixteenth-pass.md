# Lumichera 插件中心第十六次代码审阅

2026 年 12 月 29 日，复审基于提交 `4317f32` 和当前工作区的未提交修改。[上轮报告](./project-review-fifteenth-pass.md)中的图标替换问题已修复。本轮发现一项中优先级问题，部分通过校验的图标路径在本地预览时会返回 HTTP 404。

## 中优先级 · 图标文件名中的 `#` 和 `%` 导致预览请求错误

[图标路径处理](../app/panel_builder.py#L734)将声明转为文件系统路径，[构建](../app/panel_builder.py#L833)把该路径写入面板元数据。[产物校验](../app/panel_builder.py#L1247)核对声明、文件及元数据，允许文件名包含 `#` 或 `%`。但[前端图标解析](../app/panel_assets/panel.js#L1110)直接拼接路径，URL 解析会将 `#` 后的内容视为片段，将 `%20` 视为编码后的空格。

### 复现与结果

使用[测试 PNG](../tests/test_panel_builder_and_contract.py#L21)、[目录样本](../tests/test_panel_builder_and_contract.py#L32)和[空撤销清单](../tests/test_panel_builder_and_contract.py#L80)。每次只在目录中声明一张图标，设置 `icon.path` 为 `icons/` 加表中的文件名，`icon.sha256` 为该 PNG 的实际摘要。将文件放入图标源目录，分别构建和校验站点。

```powershell
python -m app build-panel --catalog cat.json --revocations rev.json --icons-dir icons --output-dir site
python -m app verify-panel --dir site --catalog cat.json --revocations rev.json
```

四组均复制了图标并通过校验。在 Node.js 中调用生成站点的 `safeResolvedIconUrl()`，然后使用[本地预览处理器](../app/cli.py#L311)在临时端口测试 HTTP 请求。另将文件名作为单个路径段编码后重试。

| 文件名 | 前端解析出的请求路径 | HTTP 状态 | 按路径段编码后的请求路径 | HTTP 状态 |
| --- | --- | ---: | --- | ---: |
| `logo.png` | `/icons/logo.png` | 200 | `/icons/logo.png` | 200 |
| `logo#blue.png` | `/icons/logo` | 404 | `/icons/logo%23blue.png` | 200 |
| `logo%20blue.png` | `/icons/logo%20blue.png` | 404 | `/icons/logo%2520blue.png` | 200 |
| `logo blue.png` | `/icons/logo%20blue.png` | 200 | `/icons/logo%20blue.png` | 200 |

所有返回 200 的请求均读到了原始 PNG 字节。图标请求失败时，[渲染函数](../app/panel_assets/panel.js#L1125)会切换到占位图。另一个样本 `logo..blue.png` 也通过构建和校验，但前端直接返回空路径，因为它按子串检查 `..`。

建议在前端按 `/` 拆分相对路径，逐段检查并使用 `encodeURIComponent()` 编码，再用 `/` 连接。将 `..` 检查限定为完整路径段，与 Python 处理一致。回归测试应覆盖上述文件名和嵌套目录，并核对实际请求返回的字节。

## 上轮修复复测

[产物校验](../app/panel_builder.py#L1236)现在复用[构建时的图标选择逻辑](../app/panel_builder.py#L744)，并核对声明路径、文件 SHA-256 和元数据尺寸。分别使用目录声明和已关联公开摘要提供图标，原图均为 16 × 16，替换图为 32 × 16。每次修改元数据后重新计算 `integrity.panel_meta` 中的长度和摘要，并传入原始目录及撤销清单进行校验。

| 样本 | 目录声明 | 公开摘要声明 |
| --- | --- | --- |
| 原图 | 通过 | 通过 |
| 换图并更新路径与元数据 | 拒绝 | 拒绝 |
| 原路径写入另一张 PNG 并更新元数据 | 拒绝 | 拒绝 |
| 仅修改宽度 | 拒绝 | 拒绝 |
| `icon: null` 占位图 | 通过 | 通过 |

目录和公开摘要均未声明图标时，额外加入图标也被拒绝。[图标回归测试](../tests/test_panel_builder_and_contract.py#L290)覆盖了两种来源及占位图。[公开摘要身份测试](../tests/test_panel_builder_and_contract.py#L242)也通过。

## 验证范围

`python -B -m unittest discover -s tests -q` 的 77 项测试全部通过，无跳过。`git diff --check HEAD` 和 `node --check app/panel_assets/panel.js` 均通过。额外实验使用临时站点、Node.js 和本地 HTTP 服务。前端验证覆盖图标路径解析，未执行浏览器端到端预览。
