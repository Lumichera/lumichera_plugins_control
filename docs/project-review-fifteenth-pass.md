# Lumichera 插件中心第十五次代码审阅

2026 年 12 月 29 日，复审基于提交 `4317f32` 和工作区中的未提交修改。[上轮报告](./project-review-fourteenth-pass.md)中的公开摘要身份核对问题已修复。此次发现一项中优先级问题，面板产物校验仍会接受与签名目录声明不一致的插件图标。

## 中优先级 · 产物校验未核对图标与目录声明的一致性

[构建时的图标选择](../app/panel_builder.py#L744)优先使用目录中插件的 `icon.path` 和 `icon.sha256`。缺少目录声明时，才从已关联且验包通过的公开摘要中选择图标。[产物校验](../app/panel_builder.py#L1229)检查 PNG 文件及其大小、SHA-256，并与 `panel-meta.json` 比对。该步骤没有核对目录中声明的图标路径和摘要。

[前端图标解析](../app/panel_assets/panel.js#L1110)直接使用 `panel-meta.json` 中的路径。若面板元数据和图标文件来自另一批次，即使原始目录逐字节比对通过，页面也可能显示错误的插件图标。

### 复现与结果

1. 使用[测试用 PNG 生成函数](../tests/test_panel_builder_and_contract.py#L21)创建两张合规图标，尺寸分别为 16 × 16 和 32 × 16。按各自的 SHA-256 命名。用[目录样本](../tests/test_panel_builder_and_contract.py#L32)声明第一张图标的路径和摘要，使用[空撤销清单](../tests/test_panel_builder_and_contract.py#L80)。
2. 运行以下命令，确认正常站点通过校验。

   ```powershell
   python -m app build-panel --catalog cat.json --revocations rev.json --icons-dir icons --output-dir site
   python -m app verify-panel --dir site --catalog cat.json --revocations rev.json
   ```

3. 将第二张 PNG 复制到站点的 `icons` 目录。将 `data/panel-meta.json` 中 `plugins.example-plugin.icon` 的路径、摘要、字节数及宽高改为第二张图标的值，保留 `eligible` 为 `true`。重新计算元数据文件的长度和 SHA-256，更新 `panel-config.json` 中的 `integrity.panel_meta`。保持原始目录和撤销清单不变。
4. 再次校验站点，并在 Node.js 中调用生成脚本的 `safeResolvedIconUrl()`。另用 `icon: null` 作为占位图对照。

| 面板元数据 | 校验结果 | 前端选用的图标 |
| --- | --- | --- |
| 原图 | 通过 | 16 × 16，文件名以 `50b068e0` 开头 |
| 替换图 | 通过 | 32 × 16，文件名以 `168f86be` 开头 |
| `icon: null` | 通过 | 返回空路径，渲染时使用占位图 |

建议在校验非占位图时，复用构建时的图标选择逻辑，将实际图标的路径和 SHA-256 与目录或已核对的公开摘要比对。保留缺少合规图标时的占位图行为。增加两张有效 PNG 互换的回归用例，覆盖目录声明、公开摘要提供图标以及占位图三种情况。

## 上轮修复复测

[产物校验](../app/panel_builder.py#L1190)现已建立目录版本索引，并调用[制品身份核对函数](../app/panel_builder.py#L1214)。用[公开摘要样本](../tests/test_panel_builder_and_contract.py#L90)生成站点，每次单独修改一项摘要字段，重新计算 `integrity.verifications` 中的文件长度和 SHA-256，再执行带原始目录和撤销清单的 `verify-panel`。

| 摘要内容 | 退出码 | 结果 |
| --- | ---: | --- |
| 原始摘要 | 0 | 通过 |
| 发布 ID 改为 `464333271` | 1 | 指出 `release.release_id` 不一致 |
| 制品 SHA-256 改为 64 个 `b` | 1 | 指出制品身份不一致 |
| 版本改为 `2.0.0` | 1 | 指出该版本在目录中不存在 |

[新增回归测试](../tests/test_panel_builder_and_contract.py#L242)还覆盖了提交 SHA、运行模式和不存在的插件。构建时仍会跳过身份不匹配的摘要并给出警告，符合[公开摘要输入说明](../README.md#L275)。

## 验证范围

`python -B -m unittest discover -s tests -q` 的 76 项测试全部通过，无跳过。`git diff --check HEAD` 和 `node --check app/panel_assets/panel.js` 均通过。额外实验使用临时站点和 Node.js，验证了实际前端图标路径解析，未执行浏览器端到端预览。同步测试使用本地测试站点，未连接官方目录。
