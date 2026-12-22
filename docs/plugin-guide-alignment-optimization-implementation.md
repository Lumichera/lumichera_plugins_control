# 插件开发指南与控制工具对齐优化实施记录

**实施日期：** 2026-12-22

**实施依据：** [plugin-guide-alignment-optimization.md](./plugin-guide-alignment-optimization.md)

**控制工具基线：** `e9a6ed1f9341efd2ba76e844ce93adce18f60966`

**实施范围：** 仅 `lumichera_plugins_control` 控制仓库（Storage 支持、模板、CLI、Python/JS 面板、README 与测试）；未修改 `lumichera_plugin_registry` 仓库。

---

## 1. 已确认的契约决策

| 决策项 | 采用方案 |
| --- | --- |
| 执行范围 | 控制仓库：Storage 支持 + 模板 + 面板 + README + 测试 |
| 存量兼容 | 新包 `inspect` / `verify-release` 严格拒绝非 `Storage + managed`；已签名目录保留 `example-plugin@1.0.0` 精确指纹豁免 |
| `config.schema.json` 校验深度 | 严格 JSON + 顶层白名单 + 容量上限 + 字段 `key` / `aliases` / `secret` / `managed` / `location_role` / `ui` 细则 |
| `runtime.required_files` 缺项 | `inspect` 与 `verify-release` 均报错（声明 `config_schema` 时须同步列入） |
| 报告契约 | 完整报告与 `lumichera-verification-public/1` 均输出 Storage 元数据；`INSPECTION_RULE_VERSION` 由 `v2` 升至 `v3` |
| `health.path` | 接受缺省、空字符串或仅含空白字符的字符串，并拒绝非空值及错误类型；Storage 不回填 `/model/status`。字符串空值语义与 Registry 现行规则一致，但控制工具额外拒绝空对象等非字符串形式；Registry 侧收紧该差异列于第 5 节待办 |
| ZIP 根布局 | `verify-release` 对单层顶层目录包装输出告警 |

---

## 2. 代码变更清单

### 2.1 配置与常量

- [app/config.py](../app/config.py)
  - `PUBLISHABLE_EXPAND_TYPES` 增加 `Storage`；新增 `EXPAND_TYPE_MODES` 与 Storage 标签。
  - 新增 Storage 协议、传输、最低宿主版本、配置 Schema 容量上限与保留键常量。
  - `INSPECTION_RULE_VERSION` 更新为 `"v3"`。

### 2.2 Manifest、ZIP 与模板

- [app/manifest.py](../app/manifest.py)
  - 实施类型-运行模式配对矩阵：`Storage` 仅 `managed`，`FaceDetect` / `ImageTextToVector` / `GeoDetect` 仅 `external`。
  - 拒绝旧字段 `storage_drivers`；非 Storage 禁止 `storage_type`、`storage_protocol_version`、`transport`；`external` 禁止 `config_schema`。
  - Storage 字段校验：
    - `storage_type`：单个字符串，去空白转小写后匹配 `^[a-z][a-z0-9_-]{0,63}$` 且不为 `local`。
    - `storage_protocol_version`：必须为字符串 `"1"`。
    - `transport`：仅允许 `protocol` / `version` / `security`，规范化后固定为 `grpc` / `1` / `mtls`。
    - `runtime.args` 必须包含 `--bootstrap-stdin` 与 `${PORT}`，拒绝 `--token` / `-token` 等号形式、`${TOKEN}`、`--service-url`、`${SERVICE_URL}`、`--register`。
    - `runtime.check_args` 禁止 `${PORT}`、`${TOKEN}`、`${SERVICE_URL}` 及旧 REST 参数。
    - `runtime.auto_start` 省略视为 `true`，显式 `false` 或 `null` 拒绝。
    - `health.path` 缺省、空字符串或仅含空白字符的字符串允许（经 `strip()` 后为空值），非空值及错误类型拒绝；Storage 不回填 `/model/status`。
    - `compatibility.min_service_version` 必填且 `>= 1.5.0`，Manifest 侧允许可选 `v` 前缀与 `+build` 元数据。
  - `config_schema` 严格校验：
    - 相对路径、禁止路径穿越，ZIP 全局拒绝符号链接；未列入 `runtime.required_files` 或文件缺失时在 `inspect` 阶段报错。
    - 文件要求 UTF-8 无 BOM、LF 换行、≤ 32 KiB。
    - 严格 JSON：拒绝重复键、`NaN` / `Infinity`、尾随内容与未知顶层字段。
    - 顶层字段按指南白名单并兼容宿主扩展字段（`location_contract_version`、`location_guards`）。
    - 校验 `schema_version == 1`、`driver_type`、`auth_mode`、`root`、`groups` / `fields` 上限、字段 key/aliases 唯一性与保留键、类型、`validation`、`default`、`secret` 与 `managed` 互斥、`location_role` / `location_group` / `location_root_fallback`、`ui.group` / 文本长度 / `ui.visible_when`、`location_guards` 等。
    - `Storage` 要求 `driver_type` 必填且与规范化后的 `storage_type` 一致；其他托管类型可省略但填写时校验格式。
  - `ZipInspectionResult` 增加 `config_schema_sha256`。
  - `default_manifest()` 改为类型感知：
    - Storage 模板输出 `transport`、`storage_protocol_version`、`1.5.0` 下界、`--bootstrap-stdin` / `${PORT}`、`--check`、无 `health.path`。
    - 非 Storage 模板默认输出 `external` 形态与 `/model/status`。

### 2.3 制品与发布校验

- [app/artifacts.py](../app/artifacts.py)
  - Storage 制品强制声明 `min_service_version`，严格发布 SemVer 且 `>= 1.5.0`。
  - 使用 SemVer 语义比较，要求附件 `min_service_version` 与 Manifest `compatibility.min_service_version` 相等（Manifest 允许 `v` 前缀与 build metadata）。
  - 保留非 Storage 的既有区间子集校验行为。

- [app/verifier.py](../app/verifier.py)
  - `--expected-type` 与 `--expected-mode` 增加配对校验（错误码 `EXPECTED_TYPE_MODE_MISMATCH`）。
  - 同版本跨平台附件一致性追加 `storage_type`、`storage_protocol_version`、`transport`。
  - 单层顶层目录包装追加告警，提示官方 Registry 自动发现要求 ZIP 根目录布局。
  - 完整报告与公开摘要按存在条件输出 Storage 元数据，并校验 `transport` 结构。
  - 规则版本随 `INSPECTION_RULE_VERSION` 输出为 `v3`。

### 2.4 Python 面板构建器

- [app/panel_builder.py](../app/panel_builder.py)
  - `validate_signed_catalog`：
    - 支持 `Storage` 类型并校验版本级 `storage_type` / `storage_protocol_version` / `transport`。
    - 非 Storage 版本禁止声明 Storage 专属字段。
    - Storage 制品 `min_service_version` 必填、不得为 `null` / 空串且 `>= 1.5.0`。
    - 强制类型-模式配对；仅对 `example-plugin@1.0.0` 的 `plugin_id`、`repo`、`type`、`version`、`mode`、`commit_sha`、`release_id` 与 `artifacts[].(asset_id, size, sha256)` 精确指纹豁免历史 `FaceDetect + managed`；`Storage + external` 不豁免。
  - `_check_report_signed_identity`：核对验包报告与签名目录的 `storage_type`、`storage_protocol_version`、`transport`，并规范化比较 `transport`。

### 2.5 浏览器面板

- [app/panel_assets/panel.js](../app/panel_assets/panel.js)
  - `VALID_TYPES`、类型标签、类型筛选下拉框与中英文文案加入 `Storage`。
  - 目录规范化与校验同步加入 Storage 字段校验、类型-模式配对、精确历史指纹豁免与 Storage 制品最低版本检查。
  - 版本详情卡片 `metaNodes` 展示 `storage_type`、`storage_protocol_version` 与 `transport`。
  - 中英文 `error.codes` 新增 `INVALID_TYPE_MODE_PAIRING`、`INVALID_STORAGE_METADATA`、`INVALID_STORAGE_ARTIFACT_BOUND`。
  - 公开校验规则版本文案默认回退更新为 `v3`。

### 2.6 CLI 与文档

- [app/cli.py](../app/cli.py)
  - `inspect` 的 JSON 与文本输出在 Storage 包上按存在条件展示 `storage_type`、`storage_protocol_version`、`transport`、`config_schema`。
  - `--expected-type` 帮助文本加入 `Storage`。

- [README.md](../README.md)
  - 更新中英文类型列表、Storage 字段与类型-模式配对说明、单层目录告警说明。
  - 中英文 `verify-release` 示例由 `FaceDetect + managed` 更新为 `FaceDetect + external`。

---

## 3. 测试与验证记录

### 3.1 测试变更

- 新增 [tests/test_storage_alignment.py](../tests/test_storage_alignment.py)，覆盖：
  - 合法 Storage Manifest / 模板 / 宿主扩展 Schema。
  - `storage_type`、协议版本、`transport`、`auto_start`、`runtime.args` / `check_args`、`health.path`（含缺省、空字符串、仅空白字符串与非空值）、最低宿主版本、跨类型字段互斥等正反向用例。
  - `config.schema.json` 严格 JSON、编码换行、容量上限、字段/别名/UI/位置角色等正反向用例。
  - Storage ZIP 的 `inspect`（含 CLI JSON/文本输出）与 `config_schema` 缺失 / 未列入 `required_files` 报错。
  - 制品最低版本低于、等于、高于 Manifest 下界，以及 Manifest `v` / build metadata 与附件严格 SemVer 组合。
  - `verify-release` 报告与公开摘要的 Storage 元数据、`v3`、预期类型-模式配对错误、单层目录告警、跨平台元数据不一致。
  - 签名目录 Storage 构建、验包身份核对、非法 Storage / 未豁免非 Storage `managed` 拒绝。
  - Node.js 执行的浏览器面板目录规范化一致性回归（无 Node 环境时跳过）。

- 更新既有测试夹具：
  - [tests/test_panel_builder_and_contract.py](../tests/test_panel_builder_and_contract.py)：非历史 `example-plugin` 版本改为 `external`。
  - [tests/test_registry_sync_preview.py](../tests/test_registry_sync_preview.py)：仅 `example-plugin@1.0.0` 的精确指纹保持 `managed`，其余版本使用 `external`。

### 3.2 实际执行结果

| 命令 | 结果 |
| --- | --- |
| `python -m unittest discover -s tests -v` | 36 项测试全部通过 |
| `node --check app\panel_assets\panel.js` | 通过 |

#### 本机真实 Storage 插件静态文件校验（非完整 ZIP 验包）

以下仅对 4 个本机 Storage 插件仓库中的 `manifest.json` 与 `config.schema.json` 调用控制工具的静态校验函数；**未构造或运行完整 ZIP 的 `inspect` / `verify-release`，不代表宿主运行验收或官方目录发布验收**。

执行前需先切换到控制仓库根目录（否则 Python 无法导入 `app` 包）；`base` 仍指向本机插件仓库所在父目录：

```powershell
Set-Location C:\Users\Mazel\OneDrive\lumichera_plugins_control
@'
import json, pathlib
from app.manifest import validate_manifest, validate_config_schema_bytes
base = pathlib.Path(r"C:\Users\Mazel\OneDrive")
for name in ["lumichera_storage_s3","lumichera_storage_webdav","lumichera_storage_googledrive","lumichera_storage_onedriver"]:
    d = base / name
    m = validate_manifest(json.loads((d / "manifest.json").read_text(encoding="utf-8-sig")))
    validate_config_schema_bytes((d / "config.schema.json").read_bytes(), "config.schema.json", storage_type=m["storage_type"], require_driver_type=True)
    print(f"{name}: manifest OK (type={m['type']}, mode={m['mode']}, storage_type={m['storage_type']}); schema OK")
'@ | python -
```

样例标识与文件摘要：

| 目录 | 插件 ID | 清单版本 | 源码提交 | `manifest.json` SHA-256 | `config.schema.json` SHA-256 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| `lumichera_storage_s3` | `lumichera_storage_s3` | `1.0.0` | 未取得 Git 提交标识 | `455a12537e66bf66f9f036d426ccb79755856abba36ec25c9a74f73d7a05f1d4` | `82e3c8b57dc1d2bbbcd28a4c9b65fec83664d932df546005b7115e9bde4583c6` | Manifest / Schema 静态校验通过 |
| `lumichera_storage_webdav` | `lumichera_storage_webdav` | `1.0.0` | 未取得 Git 提交标识 | `49d02ed34acae09aa13a767c035c0e61419369ab2e83021f263bb08ae5026de6` | `073236fb753e6150b790fcba6bb00652fe8f1abec4cb1de56ea882a46de20cfc` | Manifest / Schema 静态校验通过 |
| `lumichera_storage_googledrive` | `lumichera_storage_googledrive` | `1.0.0` | 未取得 Git 提交标识 | `bbde5dcd9712fccab9b8562200e8e790e22fa579a4111ba2c3b15fcc2a5033c9` | `5823ca0e51395486da40196520c2f92dbe3fb50b89d7af4aa73ef585115ee1cd` | Manifest / Schema 静态校验通过 |
| `lumichera_storage_onedriver` | `lumichera_storage_onedrive` | `1.1.0` | `b302fbe0f5b4dbe96101e46d82096788a82c6e76` | `f83cc43061a6e7e47acf80f428a46a4976827ed8d0a9e30b46b94ca5661d3857` | `0b25ead9d11fa0d11b16a763b48d43a0e76371ae93bd435ecfa29e8b926cc1f7` | Manifest / Schema 静态校验通过 |

> 说明：`lumichera_storage_s3` / `webdav` / `googledrive` 目录未提供可读取的 Git 提交标识，故以上述文件 SHA-256 作为可复核标识；`lumichera_storage_onedriver` 的清单 `id` 为 `lumichera_storage_onedrive`，目录名与插件 ID 不一致是仓库现状，不影响本次对两个静态文件的校验。

---

## 4. 与原计划的差异与说明

- `config.schema.json` 顶层白名单在指南字段之外兼容了当前宿主 `schema.go` / `location_contract.go` 已使用的扩展字段（`location_contract_version`、`location_guards`，以及字段级 `location_group`、`location_priority`、`location_root_fallback`），以确保官方现有 Storage 插件可通过验包；未知字段仍被拒绝。
- `storage_protocol_version` 与 `transport` 字段采用去空白 / 小写规范化后再比较，与 Registry 现行规则一致。
- 公开验包摘要中的 Storage 字段按存在条件附加；非 Storage 报告不新增空字段。
- 未配置 Node.js 时，面板 JS 回归测试自动跳过，不影响 Python 主测试套件。

---

## 5. 后续未包含事项（需在 Registry 仓库单独实施）

以下事项属于原计划中 Registry 仓库范围，本次按确认范围未执行：

1. 更新 `validate.yml`、`panel-ci.yml`、`sign-publish.yml`、`renew.yml` 与 `pinned_panel_sha` 的控制仓库固定提交。
2. 修复 Registry `registry_rules.py` 的 Schema 顶层白名单、`config_schema` 互斥规则，以及 `_empty_health_path` 当前仍把空对象（`{}`）视为空值的差异：控制工具对 `health.path` 只接受缺省、字符串空值或仅空白字符串，拒绝包括空对象在内的非字符串；Registry 需同步收紧，使两仓对相同输入得到一致结果。
3. 清理 `fetch_candidate_assets.py` 中仅为旧控制仓库 pin 保留的 NAS 字段翻译。
4. 运行 Registry 离线测试、`validate.yml` / `panel-ci.yml` 回归，以及签名发布 / 续签 / 预览回归。
5. 验证 Registry 消费端（`validate.yml`、签名发布、续签、`sync-preview`）对 `lumichera-verification-public/1` 新增可选 Storage 字段（`storage_type`、`storage_protocol_version`、`transport`）的解析兼容性，并确认旧摘要仍可被接受；这是跨仓发布的前置条件。
6. 同步更新指南 §6.3、§8 与 Registry `docs/operations.md` 中的实测记录、pin 与 Storage 阻塞状态。

---

## 6. 结论口径

本次仅完成 **控制仓库实现与静态验证**：控制仓库 36 项单测、JS 语法检查及 4 个本机真实 Storage 插件的 Manifest / Schema 静态校验通过。

由于 Registry 工作流 pin、Registry 校验规则、签名目录发布/续签与宿主运行验收均未执行，且 `lumichera-verification-public/1` 的消费端兼容性尚未取得 Registry 侧回归证据，当前结论应保持为 **“控制仓库实现完成、跨仓发布未验收”**，不能作为 Storage 发布阻塞已解除的依据。完成第 5 节全部事项并通过 Registry 相关回归后，才可更新指南与 `operations.md` 中的阻塞状态。
