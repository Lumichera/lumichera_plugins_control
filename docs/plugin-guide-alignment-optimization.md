# 插件开发指南与控制工具对齐优化建议

**审查日期：** 2026-12-22

**审查对象：** `lumichera_plugins_control` 与 [Lumichera 插件开发与调试指南（Registry 审查基线）](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/docs/lumichera-plugin-development-debugging-guide.md)

**控制工具工作树基线：** `e9a6ed1f9341efd2ba76e844ce93adce18f60966`（本地 Git 记录日期：2026-12-08）

## 1. 结论

主要差距不止是 Storage 类型白名单：当前控制工具与最新指南、Registry 校验脚本、已签名目录面板之间存在模式配对和字段契约漂移。Storage 上架需要一组跨仓改动，并须保护历史签名快照。

1. **新包的类型与运行模式校验不一致。** 指南和 Registry 规则要求 `Storage + managed`、其他公开类型使用 `external`；控制工具目前分别校验允许的类型和模式，没有校验两者组合。README 的 `FaceDetect + managed` 示例也已过时。
2. **Storage 尚不受控制工具和面板支持。** 控制工具的类型白名单、签名目录校验器和浏览器面板都只接受三种非 Storage 类型。仅增加类型名会令无效 Storage 清单通过部分路径，或使签名目录构建/网页加载失败。
3. **Registry 使用两套旧控制仓库 pin。** `validate.yml` 固定在 `f184c714…`；面板、签名和续签流程及面板契约测试固定在 `6e284a97…`。两者都早于当前控制工具 HEAD，且 Registry 仍留有适配旧字段名的候选附件转换逻辑。
4. **指南日期没有与提交日期矛盾。** 2026-12-20 可以是对 2026-12-07 提交的实测日期。真正需要补齐的是实测所用的完整 SHA、命令和结果，并说明 Registry 工作流当前实际固定的提交。

当前控制工具 HEAD 为 `e9a6ed1f9341efd2ba76e844ce93adce18f60966`（本地提交日期 2026-12-08）；本地 Registry 工作树 HEAD 为 `f1a6d22e9209d744ec0f3bd6e5ee006359101f64`（2026-12-22）。本项目负责静态验包、发布报告和只读面板，不替代 Lumichera 宿主的进程启动、mTLS/gRPC 握手或目标环境运行验收。

## 2. 对照结果

| 对照项 | 当前状态 | 对齐结论 |
| --- | --- | --- |
| 类型与运行模式 | [类型白名单](../app/config.py#L16) 仅含三种非 Storage 类型；[Manifest 校验器](../app/manifest.py#L534) 分别检查类型和模式，没有检查组合。[中文](../README.md#L49) / [英文](../README.md#L321) README 类型说明及 [中文示例](../README.md#L97) / [英文示例](../README.md#L370) 中仍有过时的 `FaceDetect + managed` | 新包应执行指南/[Registry type-mode 规则](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/scripts/registry_rules.py#L708)；更新过时示例。新规则不得无条件套用到精确批准的历史版本 |
| 通用 Manifest 与 Release | [Manifest 校验器](../app/manifest.py#L534) 检查 schema、kind、协议版本等通用字段；[Release 校验器](../app/verifier.py#L279) 检查标签、SemVer 和预发布标记 | 通用契约大体一致；新增 Storage 类型后仍需独立语义校验 |
| 平台与兼容范围 | [附件校验](../app/artifacts.py#L178) / [Release 一致性校验](../app/artifacts.py#L201) 有通用平台和区间检查；当前区间包含关系不等同于 Storage 要求的最低版本精确一致 | 增加 Storage 专用最低版本必填、下限及 Manifest/附件相等断言 |
| Storage 字段和默认值 | 未知顶层字段会被保留，但不会得到 Storage 校验；[默认 Manifest](../app/manifest.py#L650) 仍生成 `FaceDetect + managed`、通用 HTTP/token 参数、`/model/status` 和 `1.4.0` 下限 | 需要类型感知的字段校验和 Storage 独立模板；特别处理 health 默认值 |
| Python 面板 | [签名目录校验](../app/panel_builder.py#L115) 与其类型判断目前只支持三种非 Storage 类型 | 加 Storage 规则前先支持并校验签名目录，且保留历史精确豁免 |
| 浏览器面板 | [JS 类型集合](../app/panel_assets/panel.js#L21)、[类型标签](../app/panel_assets/panel.js#L739)、[目录解析](../app/panel_assets/panel.js#L1302)、[类型筛选](../app/panel_assets/panel.js#L1688) 和 [版本详情卡片](../app/panel_assets/panel.js#L2039) 均无 Storage；目录解析失败时会阻止整个目录快照渲染 | JS 与 Python 面板必须同批更新，增加合法/非法目录回归样例 |
| 签名报告 | [公开验包身份核对](../app/panel_builder.py#L490) 和 [Release 跨平台字段列表](../app/verifier.py#L576) 未核对 Storage 专项字段；完整/公开报告也没有这些字段，规则号当前为 `v2` | 决定报告字段、脱敏输出和 `INSPECTION_RULE_VERSION` 升级策略，并保持两种报告的身份校验一致 |
| Registry 历史例外 | Registry 有按精确指纹限定的 [`LEGACY_EXEMPTIONS`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/scripts/registry_rules.py#L74)，其中含 `example-plugin@1.0.0`（`FaceDetect + managed`）；[登记清单](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/registry/plugins/example-plugin.yaml) 仍包含该版本，并明确要求新示例改用新 `plugin_id`；[`operations.md` 的 2026-12-22 决策](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/docs/operations.md#L223) 已标记完成 | 新包严格执行矩阵；历史目录、面板和签名构建继续只对该精确记录兼容，直至获批的替代身份完成签名迁移。不可预设替代版本为 `example-plugin@1.0.1` |
| Registry Schema 规则 | [Registry `_CONFIG_SCHEMA_TOP_KEYS`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/scripts/registry_rules.py#L50) 含 `title`/`description`，却遗漏指南顶层字段 `auth_mode`/`root`；[当前互斥检查](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/scripts/registry_rules.py#L728) 同时对所有非 Storage 插件拒绝 `config_schema`，而指南按 `managed`/`external` 规定 | 修 Registry 规则时以指南 Schema 为契约，不能照抄现有白名单 |
| Registry pin 与旧字段适配 | Registry `validate.yml` 与面板/签名流程固定不同的旧控制仓库 SHA；候选附件脚本还将旧 `min_service_version` / `max_service_version` 转为旧 NAS 字段名 | 两组 pin 和兼容转换都须纳入升级范围，避免只更新面板 CI 而遗漏正式验包工作流 |
| ZIP 布局和验收边界 | 工具可规范化单层顶层目录；Registry 的候选资产发现依赖发布 ZIP 内的根相对路径 | 发布验收应覆盖 Registry 实际消费布局；工具静态检查不能代替宿主运行验收 |

## 3. 建议优化

### 3.1 校准实测记录与 Registry 版本 pin

指南 §6.3 记载 2026-12-20 实测控制工具提交 `29c323b`（完整 SHA：`29c323bbf9f25aa78d01be8b88ef23025beee693`）。该提交的 Git 日期为 2026-12-07；两者是测试执行日期和提交日期，不构成矛盾。基线说明应保留并分列这些事实，同时记录实际命令、退出码和结果摘要。若要声称当前版本通过，再以新完整 SHA 重跑并明确列出它。

Registry 在审查基线 `f1a6d22e9209d744ec0f3bd6e5ee006359101f64` 中固定了两套较旧控制仓库版本：

| Registry 消费路径 | 旧 pin | 对齐动作 |
| --- | --- | --- |
| [`validate.yml`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/.github/workflows/validate.yml) 候选 PR 验包 | `f184c714dce066ed17e25cf228d56a647249cd3a` | 更新到已验证的控制工具提交。该版本缺少当前 `protocol_version` 必填校验，仍使用旧 `min_nas_version` / `max_nas_version` 字段约定 |
| [`panel-ci.yml`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/.github/workflows/panel-ci.yml)、[`sign-publish.yml`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/.github/workflows/sign-publish.yml)（2 处）、[`renew.yml`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/.github/workflows/renew.yml)（2 处）及 [`test_panel_tuf_integration.py`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/tests/test_panel_tuf_integration.py) | `6e284a97f2f67c1284c8c25837d68218c312c772` | 按控制仓库既有 [面板发布流程](./panel-release.md) 更新 5 处 workflow 引用和 `pinned_panel_sha` 测试常量；同时确认验包 pin 与面板 pin 指向同一已验证版本 |

[`fetch_candidate_assets.py`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/scripts/fetch_candidate_assets.py) 仍将旧字段名转换为 NAS 字段名。升级 `validate.yml` 后，应先确认其所有输入已使用新契约，再删除这段专为旧控制 pin 保留的翻译；保留并回归验证与其用途不同的旧格式数组到 V1 对象迁移逻辑。

指南 §8 的发布验收清单、Registry `operations.md` 和阻塞状态说明应引用同一组已验证 SHA 与结果。Registry 当前 `operations.md` 已将“不再沿用 example-plugin 发布 1.0.1、后续使用新 plugin_id”标为完成；本轮无需把它当成待清理矛盾，只在后续更新时保持一致。其 Storage pin 升级事项仍未完成，应继续按本节处理。不要把 Storage 阻塞解除状态绑定到提交日期；应绑定到控制工具、Registry CI、签名目录构建和宿主运行验收的实际结果。

### 3.2 若纳入 Storage 官方发布，补齐跨层契约

#### A. 新包 Manifest、ZIP 与 Release 附件

将新包验包与已签名目录读取分开处理：`inspect` / `verify-release` 对新输入执行完整新规；现存目录快照另按历史兼容策略读取。新包至少补齐以下规则：

- **类型与互斥字段：** `Storage` 只允许 `managed`；`FaceDetect`、`ImageTextToVector`、`GeoDetect` 只允许 `external`。拒绝已废弃 `storage_drivers`；非 Storage 禁止 `storage_type`、`storage_protocol_version`、`transport`；`external` 禁止 `config_schema`。
- **Storage 标识与传输：** `storage_protocol_version` 必须是字符串 `"1"`。`storage_type` 是单个非空字符串，去空白并转小写后满足 `^[a-z][a-z0-9_-]{0,63}$`，且不得为 `local`。`transport` 必须为仅含 `protocol`、`version`、`security` 三个键的对象；规范化后值必须分别是 `grpc`、`1`、`mtls`，拒绝缺失或额外键。
- **生命周期与参数：** `runtime.auto_start` 省略时按 `true` 处理，显式 `false` 拒绝。`runtime.args` 必须含 `--bootstrap-stdin` 和 `${PORT}`；拒绝 `--token`、`-token` 及等号形式、`${TOKEN}`、`--service-url` 及等号形式、`${SERVICE_URL}`、`--register` 及等号形式。`runtime.check_args` 不得含 `${PORT}`、`${TOKEN}`、`${SERVICE_URL}` 或上述旧 REST 参数。
- **Health 默认值与跨仓口径：** 当前 [`_validate_health`](../app/manifest.py#L170) 会在路径缺省或为空时回填 `/model/status`。指南 §3.2 要求省略，附录 A §12.2 又写“必须为空”；Registry 的 `_empty_health_path` 当前把缺省、空白字符串和空对象都视为空，而控制工具只接受缺省或字符串。宿主反序列化后也无法区分缺省与 `""`。建议统一采用缺省或空字符串表示无 HTTP health path，拒绝非空值和错误类型；Storage 对空值不回填 `/model/status`。同步澄清指南各处措辞；若最终选择严格拒绝显式空串，则控制工具、Registry 与宿主契约须一并收紧。
- **最低宿主版本：** Manifest 的 `compatibility.min_service_version` 与附件 `min_service_version` 均必填且不低于 `1.5.0`。Manifest 允许的 `v` 前缀和 build metadata 与附件更严格的发布 SemVer 规则需分别解析；Storage 附件下界应通过 SemVer 比较与 Manifest 下界相等，而不是只要求附件区间是 Manifest 区间的子集。
- **配置 Schema：** `config_schema` 仅允许 `mode == "managed"`；只能指向 ZIP 内相对路径，拒绝路径穿越与符号链接。文件要求 UTF-8 无 BOM、LF 换行且不超过 32 KiB。采用严格 JSON 解析（拒绝重复键、`NaN`/`Infinity`、尾随内容和未知顶层键），顶层白名单为 `schema_version`、`driver_type`、`auth_mode`、`root`、`groups`、`fields`。要求 `schema_version == 1`、`fields` 不超过 64 项、`groups` 不超过 16 项，并校验指南定义的字段结构；对 `Storage`，`driver_type` 必填且与规范化后的 `storage_type` 一致；其他 `managed` 类型可省略 `driver_type`，若填写则校验同一格式。还需决定 `runtime.required_files` 是否在 `inspect` 中告警、在 `verify-release` 中报错，或两者均报错。
- **ZIP 与多平台一致性：** 指南允许本地命令接受单层顶层目录包装，Registry 自动发现要求根目录相对布局。`verify-release` 应明确告警或提供严格根布局选项。跨平台附件须增加 `storage_type`、`storage_protocol_version`、`transport` 一致性比较。

#### B. 模板、签名目录和 Python/JS 面板

- 为 Storage 提供独立 Manifest 模板，不生成 HTTP/token 参数或 `/model/status`；其余类型模板改为指南规定的 `external` 形态。同步更新 CLI 帮助、中文/英文 README 的 `verify-release` 示例（包括 [中文示例](../README.md#L97) 与 [英文示例](../README.md#L370)）。
- Python 端扩展 [`validate_signed_catalog`](../app/panel_builder.py#L115)，尤其是当前 [类型拒绝分支](../app/panel_builder.py#L156)，以及 `_check_report_signed_identity`（[定义](../app/panel_builder.py#L490)）；校验 Storage 版本级字段、附件最低版本及报告与签名目录身份的一致性，外部插件需拒绝 Storage 专属字段。
- JS 面板同步更新 [`VALID_TYPES`](../app/panel_assets/panel.js#L21)、[目录规范化](../app/panel_assets/panel.js#L1302)、[类型筛选](../app/panel_assets/panel.js#L1688)、[类型标签](../app/panel_assets/panel.js#L739) 及 [版本详情卡片](../app/panel_assets/panel.js#L2039)，在 [版本级 `metaNodes`](../app/panel_assets/panel.js#L2062) 中展示 `storage_type`、`storage_protocol_version`、`transport`。任何新增校验错误码都要同步写入中英文 `MESSAGES.*.error.codes`（[中文](../app/panel_assets/panel.js#L244)，[英文](../app/panel_assets/panel.js#L525)），避免错误退化为裸 code。当前无效目录会使整个快照失败，故应增加完整 signed catalog 的成功与失败回归覆盖。
- [`inspect` CLI](../app/cli.py#L201) 当前 JSON 输出与 [文本输出](../app/cli.py#L223) 只展示通用字段；Storage 支持时建议在两种格式中按存在条件附加 `storage_type`、`storage_protocol_version`、`transport` 和 `config_schema`，并增加输出回归用例。
- 新包验包可按新 type-mode 规则收紧；面板和签名目录迁移前不能对历史记录做无条件模式拒绝。若 Python/JS 面板加入版本级 type-mode 校验，精确匹配 `example-plugin@1.0.0` 时应使用 catalog 实际字段：`plugin_id`、`repo`、`type`、`versions[].version`、`versions[].mode`、`versions[].commit_sha`、`versions[].release_id` 和 `versions[].artifacts[].(asset_id, size, sha256)`。catalog 没有 YAML 的 `approved` 字段，制品键名是 `artifacts` 而非 `assets`；不要仅凭插件 ID 放行。该豁免只放宽这个历史 `FaceDetect + managed` 记录，`Storage + external` 永远不得借此通过。

#### C. Registry 规则和报告契约

- 修正 Registry [`registry_rules.py` 的 Schema 顶层白名单](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/scripts/registry_rules.py#L50)：指南包含 `schema_version`、`driver_type`、`auth_mode`、`root`、`groups`、`fields`；当前集合遗漏 `auth_mode`、`root`，反而含 `title`、`description`。另将 [当前 `config_schema` 互斥检查](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/scripts/registry_rules.py#L728) 与指南的 `external` / `managed` 规则对齐，而不是无条件禁止所有非 Storage 类型。
- Registry [`_empty_health_path`](https://github.com/Lumichera/lumichera_plugin_registry/blob/f1a6d22e9209d744ec0f3bd6e5ee006359101f64/scripts/registry_rules.py#L501) 当前接受缺省、空白字符串和空对象；应拒绝空对象，只接受缺省或空白字符串，并与控制工具使用相同空值语义。同步澄清指南 §3.2 与附录 A §12.2 的不一致表述。
- 当前 [跨包字段列表](../app/verifier.py#L576) 未包含 `storage_type`、`storage_protocol_version`、`transport`；须增加这些字段的一致性比较。`validate_signed_catalog` 和 `_check_report_signed_identity` 也应对上述元数据执行相同契约检查。
- 完整验包报告和 `lumichera-verification-public/1` 公开摘要目前未输出 Storage 元数据，规则版本常量 [`INSPECTION_RULE_VERSION`](../app/config.py#L64) 当前为 `"v2"`。先决定新增哪些字段及公开摘要是否扩展，再决定是否升至 `v3`；更新报告解析、签名身份核对及消费者测试，避免报告与目录字段不一致。

编译期 Schema 内嵌摘要一致性以及 mTLS/gRPC 握手属于宿主验收；控制工具只报告其能从 ZIP、Manifest、附件和签名目录可靠验证的事实。

### 3.3 共享契约夹具与验收定义

控制仓库与 Registry 都验证 Manifest、ZIP 和附件元数据，建议维护一组最小共享正反向契约夹具，至少覆盖：

- 合法 Storage 包；每个 Storage 必填字段的缺失/错值、非规范 `storage_type`、额外 `transport` 键、`auto_start: false`、旧 REST 参数和不合法 `check_args`；`health.path` 缺省、空串与非空值按选定统一策略覆盖；
- Schema 中含指南合法的 `auth_mode` / `root`、严格 JSON 失败项、字段/分组上限，以及 `required_files` 缺项；
- Storage 附件版本低于、等于、高于 Manifest 下界的三种情况；Manifest `v` 前缀/build metadata 与附件严格 SemVer 的组合；根目录包和单层目录包装包；
- 多平台附件中 `storage_type`、`storage_protocol_version` 或 `transport` 不一致；
- 非 Storage + `managed`、非 Storage 带 Storage 字段、`external + config_schema`；
- 已批准 `example-plugin@1.0.0` 旧签名目录渲染/续签；普通 External 包及 `any/any` 兼容行为。

建议将阻塞解除的 DoD 设为：

1. 控制仓库全套单测通过；对正反向夹具运行 `inspect`、`verify-release`，并对包含历史记录的签名目录运行 `build-panel`、`verify-panel`。
2. Registry 在指定控制工具目录下通过离线单测；`validate.yml`、`panel-ci.yml` 回归通过，签名发布/续签与 `sync-preview` 能读取历史目录及新 Storage 目录。
3. 所有相关 workflow pin 和 `pinned_panel_sha` 指向同一已验证控制工具提交；旧字段翻译仅在输入契约已升级后清理，其他仍需的迁移兼容有独立回归。
4. 只有控制侧和 Registry CI 通过、签名目录验签与面板读取通过，且宿主完成其运行验收后，才同步解除指南 §6.3 / §8 与 Registry `operations.md` 的 Storage 阻塞状态。

实施时可使用控制仓库 `python -m unittest discover -s tests -v`；Registry 使用 `PLUGINS_CONTROL_DIR=<control_dir> python3 -m unittest discover -s tests -v`。CLI 夹具和发布流程应按 Registry 的真实 workflow 环境执行，不能仅以离线单测替代签名链路回归。

## 4. 建议实施顺序与待确认决策

开始实施前由维护者确认以下产品/契约选择：

1. **范围：** 本阶段是否立即支持 Storage 官方目录发布，还是先修复文档和过时的 Registry pin？
2. **存量兼容：** 新包的 `inspect` / `verify-release` 是否立即拒绝所有非 Storage `managed`？已签名的 `example-plugin@1.0.0` 在 Registry 批准的替代身份完成签名迁移前如何保持面板可读与可续签？当前登记清单要求后续使用新 `plugin_id`，替代路径需与此约束一致。
3. **Schema 深度：** 控制工具校验严格 JSON、顶层/容量约束即可，还是同时校验 `key`、`aliases`、`secret` 与 `managed` 的互斥、`location_role`、`ui.visible_when` 等字段细则？`runtime.required_files` 在 `inspect` 和 `verify-release` 分别报错还是告警？
4. **报告契约：** `lumichera-verification-public/1` 是否增加 Storage 字段？是否将 `INSPECTION_RULE_VERSION` 从 `v2` 升为 `v3`？
5. **Health path：** 建议统一接受缺省或空字符串、拒绝非空值，并对两种空值跳过 `/model/status` 回填；同时修订指南 §3.2 与附录 A §12.2 的口径。若选择严格省略，则 Registry、控制工具和宿主行为也需同步变更。

建议依赖顺序如下：

1. 先定范围、历史例外、Schema 深度、报告格式、ZIP 根布局和 health path 空值策略。
2. 完成控制工具的 Manifest、附件/跨平台、报告、Python 面板、JS 面板、模板和 README 更新。
3. 通过控制仓库测试及构造 Storage ZIP 的 `inspect`、`verify-release`、`build-panel`、`verify-panel` 验收，保留可追踪的完整 40 位 SHA。
4. 按 [面板发布流程](./panel-release.md) 更新 Registry 的 panel 引用与 `pinned_panel_sha`，另更新 `validate.yml`；同步修复 `registry_rules.py` Schema 规则并审慎清理旧字段翻译。
5. 运行 Registry 离线测试及相关 Actions；再验证签名发布、续签、预览和当前历史目录读取。
6. 最后更新指南 §6.3、§8 及 Registry `operations.md` 的 pin、实测记录和阻塞状态。

## 5. 本次审查限制

本报告按 2026-12-22 可见的控制仓库和 Registry 工作树进行静态源码、指南、workflow 与测试夹具对照，基线分别为控制工具 `e9a6ed1f9341efd2ba76e844ce93adce18f60966` 和 Registry `f1a6d22e9209d744ec0f3bd6e5ee006359101f64`。未运行测试、Storage ZIP 验包、签名发布/续签、线上目录核验或宿主运行验收；Registry 的历史例外与登记记录来自本地工作树证据；因此，本次修订不能作为 Storage 发布阻塞已解除或线上快照状态已验证的依据。
