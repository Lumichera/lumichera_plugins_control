# 二轮审阅意见：《插件开发指南与控制工具对齐优化建议》

**审阅日期：** 2026-12-22  
**审阅对象：** [`docs/plugin-guide-alignment-optimization.md`](./plugin-guide-alignment-optimization.md)（修订版）  
**关联一轮审阅：** [`docs/plugin-guide-alignment-optimization-review.md`](./plugin-guide-alignment-optimization-review.md)  
**核对基线：**
- `lumichera_plugins_control` 工作树 `HEAD`：`e9a6ed1f9341efd2ba76e844ce93adce18f60966`（2026-12-08）
- `lumichera_plugin_registry` 本地工作树 `HEAD`：`f1a6d22e9209d744ec0f3bd6e5ee006359101f64`（2026-12-22）

---

## 1. 总体评价与审阅结论

**结论：基本通过，可作为正式决策与实施依据（Approved with Minor Notes）。**

相较第一版，本次修订已高质量闭环一轮审阅提出的全部 **3 项 P0** 与核心 **P1 / P2** 问题，主要改进非常扎实：
- 明确了控制工具 `HEAD` 与 Registry 审查基线完整 40 位 SHA，不再把“实测日期（2026-12-20）晚于提交日期（2026-12-07）”误判为矛盾；
- 完整纳入 Registry 两套过时工作流 pin（`validate.yml` 的 `f184c714…` 与面板/签名/续签工作流的 `6e284a97…`），并精准区分了 `fetch_candidate_assets.py` 中“专为旧 pin 保留的 NAS 字段翻译”与“旧格式顶层数组到 V1 对象迁移逻辑”；
- 补齐了 Python 端（`panel_builder.py`）与浏览器端（`panel.js`）双端校验/展示改动、Storage 静态规则细节、跨包一致字段、公开报告与 `INSPECTION_RULE_VERSION` 评估、共享契约夹具与 DoD；
- 主动核查了 `lumichera_plugin_registry/registry/plugins/example-plugin.yaml`，纠正了“由 `example-plugin@1.0.1` 替代”的过时前提（该登记文件明确声明不再沿用 `example-plugin` 发布新版本，新示例须使用新 `plugin_id`）。

当前未发现阻塞性（P0）问题，仅剩 **3 项 P1 级契约口径细节** 与 **2 项 P2 级工程建议**，建议在进入编码阶段前顺手对齐，即可避免跨仓细微返工。

---

## 2. 一轮审阅意见闭环复核

| 一轮编号 | 一轮问题概要 | 二轮复核状态 | 复核说明 |
| --- | --- | --- | --- |
| P0-1 | 日期逻辑混淆 & 遗漏 Registry 两套旧 pin | **已闭环** | §1、§3.1 已准确分列实测日期与提交日期，完整列出 `validate.yml`（`f184c714…`）与 5 处面板/签名/续签 pin（`6e284a97…`）及 `fetch_candidate_assets.py` 清理边界 |
| P0-2 | 遗漏 `panel_builder.py` 与 `panel.js` 双端阻断 | **已闭环** | §2、§3.2 B 已覆盖 `validate_signed_catalog`、`_check_report_signed_identity` 及 `panel.js` 的白名单、规范化、筛选、标签与详情展示 |
| P0-3 | 遗漏 `ErrManagedNonStorage`、跨类型互斥与存量兼容 | **已闭环** | §1、§2、§3.2 A/B 已完整补齐，并进一步对照 `example-plugin.yaml` 修正了替代身份约束（详见 §3 P1-3 的补充细节） |
| P1-1 | Storage 静态规则与 `_validate_health` 陷阱、Registry Schema 白名单缺陷 | **基本闭环（留 2 处细微口径）** | 规则与陷阱均已补齐，但 `health.path` 显式空串处理与 `config_schema` 门禁归属存在跨仓/段间微调点（见 §3 P1-1、P1-2） |
| P1-2 | `release-assets.json` 下界相等、ZIP 根布局、跨包字段与报告版本 | **已闭环** | §3.2 A/C 与 §4 已覆盖 SemVer 下界相等、根布局、跨包字段（`verifier.py#L576`）及 `INSPECTION_RULE_VERSION` 决策项 |
| P1-3 | 源码行号锚点核对 | **已核实准确** | 经本轮通过 `Select-String` 逐行精确校验，修订版中 `config.py`、`manifest.py`、`artifacts.py`、`verifier.py`、`panel_builder.py`、`README.md` 的所有源码行号均准确无误（一轮审阅中对该项的偏差提示系未带行号人工估算所致，在此更正）；仅 `panel.js` 详情页可补充版本卡片精确锚点（见 §3 P2-1） |
| P2-1 / P2-2 | 待拍板决策、上线顺序、共享夹具与 DoD | **已闭环** | §3.3 与 §4 结构清晰，决策项、依赖顺序与验证命令完整可落地 |

---

## 3. 二轮新增 / 剩余审阅意见

### P1 — 动工前需对齐的跨仓契约细节

#### P1-1：`health.path` 显式填写空字符串 `""` 的跨仓处理口径不一致

- **修订版位置**：§3.2 A（“Health 默认值陷阱”）与 §3.2 C
- **问题说明**：
  - 修订版 §3.2 A 要求控制工具对 Storage 的 `health.path`：“缺省时应跳过该 HTTP 默认值，**显式填写空字符串仍应按指南拒绝**”。
  - 但核对三方现状存在差异：
    1. 指南 §3.2 建议“必须省略（……示例也不要写空字符串）”，而指南附录 A §12.2 写的是“`health.path` 必须为空”；
    2. Go 宿主反序列化 `Health.Path` 为 `string`，缺省与 `""` 在结构体层面均为 `""`；
    3. Registry 侧 `scripts/registry_rules.py`（`_empty_health_path`）当前**允许** `None` 和 `""`，仅拒绝非空字符串；且修订版 §3.2 C 未提及要同步修改 Registry 侧的 `_empty_health_path`。
  - 若控制工具单方面拒绝 `"health": {"path": ""}` 而 Registry 放行，同一份包在双仓校验中会出现结果分歧。
- **修改建议**：
  二选一明确写入 §3.2 A/C（或加入 §4 决策项）：
  - **方案 A（更严格）**：控制工具与 Registry 统一拒绝 Storage 显式写入 `"path": ""`，并在 §3.2 C 增加“同步收紧 `registry_rules.py` 的 `_empty_health_path`”；
  - **方案 B（对齐宿主/Registry 现行行为）**：仅拒绝非空 `health.path`，对缺省或 `""` 均跳过 `/model/status` 默认值填充（必要时对显式 `""` 输出提示/告警）。

#### P1-2：`config_schema` 的门禁归属在 §3.2 A 与 §3.2 C 之间存在轻微内部张力

- **修订版位置**：§3.2 A（“配置 Schema”）与 §3.2 C（第一条）
- **问题说明**：
  - §3.2 C 明确提出将 Registry `registry_rules.py#L728` 的 `config_schema` 互斥检查与指南的 `external` / `managed` 规则对齐（即“仅 `external` 禁止，`managed` 允许声明”，而非无条件禁止所有非 Storage 类型）；
  - 但 §3.2 A 中仍统一要求 `driver_type == storage_type`。按指南附录 A §2.3，规范表述是：`driver_type` 在 **`Storage` 插件中必填且与 `storage_type` 一致**；其他 `managed` 插件类型（若未来开放）可省略 `driver_type`（若填写则须满足相同格式正则）。
- **修改建议**：
  在 §3.2 A 补一句条件限定：“`config_schema` 仅允许 `mode == "managed"` 声明；当 `type == "Storage"` 时要求 Schema 中 `driver_type` 必填且与 `storage_type` 一致”，即可让 §3.2 A 与 §3.2 C 在逻辑上完全自洽。

#### P1-3：历史 `example-plugin@1.0.0` 在 `catalog.json` / 面板双端的精确指纹字段与 `operations.md` 过时待办

- **修订版位置**：§2（“Registry 历史例外”）、§3.1、§3.2 B
- **问题说明**：
  1. **面板双端指纹豁免字段与 YAML 不同**：如果未来在 [`app/panel_builder.py`](../app/panel_builder.py#L115) 和 [`app/panel_assets/panel.js`](../app/panel_assets/panel.js#L1302) 中为签名目录新增 `type ↔ mode` 严格配对校验，需要注意 `catalog.json` 中**没有**登记 YAML 的 `approved` 字段，且制品数组键名为 `artifacts`（非 YAML 的 `assets`）。因此在控制工具 Python/JS 两端复刻 `example-plugin@1.0.0` 精确指纹豁免时，应显式锁定 `catalog.json` 对应的字段集：`plugin_id`、`repo`、`type`、`version`、`mode`、`commit_sha`、`release_id` 以及 `artifacts[].(asset_id, size, sha256)`，并明确 `Storage` 永远不享受模式豁免（任何时候均禁止 `Storage + external`）。
  2. **Registry 文档内部矛盾顺带同步**：`lumichera_plugin_registry/docs/operations.md` 末尾待办仍写着“`example-plugin` 发布 1.0.1 合规版本”，与 `registry/plugins/example-plugin.yaml` 顶部注释（不再沿用 `example-plugin` 发新版，新示例改用新 `plugin_id`）直接矛盾。
- **修改建议**：
  - 在 §3.2 B 补明面板双端校验 `catalog.json` 时的精确指纹字段范围（不依赖 `approved` 字段）；
  - 在 §3.1 / §4 第 6 步文档同步中顺带记录“清理 `operations.md` 中与 `example-plugin.yaml` 矛盾的 `example-plugin 1.0.1` 待办条目”。

---

### P2 — 工程实现期可选优化建议

#### P2-1：补充 `panel.js` 版本级详情渲染锚点与新增错误码的中英文 i18n 要求

- 修订版 §2 与 §3.2 B 中引用了 `app/panel_assets/panel.js#L1935`（位于 `renderPluginDetailView` 的插件级 `hero` 区域）。由于 `storage_type`、`storage_protocol_version`、`transport` 属于 `catalog.json` 的**版本级字段**（`versions[]`），实际展示位置应同步涵盖 `renderVersionDetailCard`（[`app/panel_assets/panel.js#L2039`](../app/panel_assets/panel.js#L2039) 的 `metaNodes` 区域）。
- 此外，`panel.js` 校验失败时通过 `LocalizedError` 查找 `MESSAGES["zh-CN"].error.codes` 和 `MESSAGES.en.error.codes`；新增 Storage 目录字段或模式配对校验错误时，需同步在双语字典中补齐对应错误码文案，避免前端错误提示退化为裸英文 code。

#### P2-2：`inspect` CLI 输出对 Storage 元数据的可见性

- [`app/cli.py`](../app/cli.py#L173) 中的 `_cmd_inspect` 目前在 `--json` 与文本输出中只打印 `id`、`name`、`type`、`version`、`mode`、`protocol_version` 等通用字段。
- 开放 Storage 后，建议在实现期一并确认 `inspect` 输出是否追加 `storage_type`、`storage_protocol_version`、`transport` 与 `config_schema`（仅 Storage 存在时输出），方便插件作者在本地验包后直观核对结果。

---

## 4. 总结与下一步建议

本计划经过本轮修订已非常完整、严谨，**无需再次大改**。建议：
1. 在确认 §4 的 4 项产品/契约决策时，顺带拍板 **P1-1**（`health.path: ""` 跨仓口径），并将 **P1-2、P1-3、P2-1、P2-2** 作为微调条目直接并入原计划或实施任务单；
2. 决策确认后，即可直接按 §4 的 6 步依赖顺序启动代码改造与跨仓回归验证。
