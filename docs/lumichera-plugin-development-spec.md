# Lumichera 插件开发规范 V1

这份规范面向编写、测试和发布 Lumichera 扩展的开发者。安装包和服务接口以目标 Lumichera 版本的 Manifest 与运行时实现为准。本项目的 `verify-release` 已支持 `release-assets.json` V1。官方 Registry 工作流的联调和上线状态以发布仓库的验收结果为准。

## 1. 选择扩展能力与运行模式

| `type` | 能力 | 接入要点 |
| --- | --- | --- |
| `FaceDetect` | 人脸检测与特征提取 | `POST /detect_faces` 接收 `application/octet-stream` 图片字节，响应使用 `FD01` 二进制流，并带 `X-Face-Stream-Format: FD01`。 |
| `ImageTextToVector` | 图文转向量 | `POST /image_to_vector` 接收 `application/octet-stream` 图片字节。`POST /text_to_vector` 接收含非空 `text` 的 JSON。成功响应为含 `vector` 的 JSON，向量为 512 维并做 L2 归一化。 |
| `GeoDetect` | 经纬度逆地理编码 | 当前参考插件提供 `POST /reverse` 和 `POST /reverse/batch`，以 JSON 接收坐标，以 `Place` 返回地点信息，并要求 Bearer 和配对时登记的 `Origin`。 |

上述三类为当前公开扩展能力。新增能力类型需要先在 Lumichera 后端 `lumichera_service` 定义和接入。`FD01` 帧格式见 [Lumichera 插件集成指南][host-expand]。`GeoDetect` 的完整请求、响应和认证规则以对应参考插件仓库的 `docs/api.md` 为准，发布前在目标服务端宿主上验证业务调用。

| `mode` | 适用场景 | 生命周期 |
| --- | --- | --- |
| `external` | 独立部署、跨主机、依赖 GPU 或大型模型的服务 | 部署方启停服务。进程启动后向 Lumichera 注册，由主程序探活并调度。 |
| `managed` | 本地轻量、无需交互、可由 Lumichera 管理的受信任进程 | 主程序分配端口和会话令牌，负责拉起、停止和崩溃后的重试。首期托管认证平台为 `windows/amd64`。 |

官方目录首批仅接入自有、受信任插件。需要大型依赖、系统权限或交互式安装的服务优先采用 `external`。

## 2. 仓库、标识和 Manifest

每个插件有独立仓库。仓库应提供 README、许可证或授权说明、构建方式、环境依赖、安装说明和版本变更记录。发布版应能从对应 Git tag 重建。配置样例使用占位值，真实令牌、模型凭据和 Lumichera 服务地址由部署环境提供。

- `id` 必须全局唯一且固定。长度不超过 128 字符，只允许 ASCII 字母、数字、下划线、连字符和点。禁止 `.`、`..` 和任何包含 `..` 的 ID。注册、安装包、Registry 和 Lumichera 本地插件目录都使用同一个 ID。
- `schema_version` 固定为整数 `1`，`kind` 固定为 `expand`。`type`、`mode` 必须与同 ID 的官方目录记录一致。变更类型或运行模式需要先与宿主和 Registry 维护方确定切换方案。
- `name` 必填且不超过 32 UTF-8 字节。建议填写 `description`、`author` 和 `homepage`，包内图标用 `icon` 指定相对路径。官方目录使用合规 PNG，最多 1 MiB 且宽高均不超过 1024 像素。同一 Release 中各附件提供的合规 PNG 必须具有相同的 SHA-256。没有合规 PNG 时目录显示占位图。
- 安装包的 `version` 必填且非空。官方发布要求 `manifest.version` 使用无 `v` 前缀、不带 `+build` 的 SemVer，如 `1.2.0` 或 `1.3.0-beta.1`。Git tag 使用小写 `v` 前缀。去掉 tag 的 `v` 后必须与包内版本一致。GitHub Release 的 Pre-release 标记必须与版本是否带预发布后缀一致。草稿 Release 不进入审批。
- `compatibility.os` 和 `compatibility.arch` 为字符串数组，省略、空数组或包含 `any` 表示该维度不限。`compatibility.min_service_version` 和 `compatibility.max_service_version` 是包含端点的服务端宿主版本范围，省略或留空表示该方向不限。Manifest 的宿主版本边界允许小写 `v` 前缀和 `+build` 元数据，制品清单的边界写法见第 5.2 节。制品声明的平台和版本范围必须包含在包内兼容范围内。仅声明已验证的平台。
- `protocol_version` 是插件与 Lumichera Service 的通信协议版本。每个 ZIP 的 `manifest.json` 顶层都必须显式声明字符串 `"1"`。验包时去除首尾空白后精确匹配，省略、`null`、空串、纯空白、非字符串或 `"2"` / `"1.0"` 等不支持的值均会被拒绝。插件发布版本、宿主版本范围及健康响应中的模型版本各自独立，Plugin SDK 版本由插件项目的依赖清单管理。同一 Release 的所有 ZIP 必须使用相同的 `id`、`type`、`version`、`mode`、`schema_version`、`protocol_version` 和 `name`。

### 最小外部服务 Manifest 示例

```json
{
  "schema_version": 1,
  "id": "example-geo-service",
  "kind": "expand",
  "type": "GeoDetect",
  "name": "示例地理服务",
  "version": "1.0.0",
  "protocol_version": "1",
  "mode": "external"
}
```

完整字段及限制见 [Lumichera 扩展 Manifest 规范][host-manifest]。

## 3. 公共服务接口

所有插件都必须提供 `GET /model/status`。状态接口、自定义 `health.path`、业务接口及已实现的 `POST /shutdown` 均须验证 `Authorization: Bearer <key>`。令牌缺失、格式错误或无法验证时返回 `401`，有效凭据无访问权限时返回 `403`。`external` 使用注册时提供的密钥，`managed` 使用宿主下发的会话令牌。业务协议如要求校验 `Origin`，同时按对应协议处理。状态接口应快速响应，模型初始化异步运行。

成功响应使用 HTTP `200`、`Content-Type: application/json`，以下四个字段均为字符串。缺失字段或传 `null` 会被视为协议错误。

```json
{
  "status": "ready",
  "error": "",
  "error_code": "",
  "model_version": ""
}
```

| `status` | 插件行为 |
| --- | --- |
| `idle` | 服务已监听，尚未准备好处理业务。 |
| `loading` | 正在加载模型或初始化。 |
| `ready` | 业务已经可用。Lumichera 只调度已启用且就绪的实例。 |
| `failed` | 初始化或运行失败，提供稳定的 `error_code` 与便于定位的 `error`，内容避免包含凭据和用户数据。 |

即使配置 `health.path`，也须保留 `/model/status`，以供反向注册与手动探活使用。

`POST /model/load` 是建议提供的手动加载接口。插件可以省略该接口，也可以按自身策略拒绝加载请求。提供该接口时须校验 Bearer 令牌。调用方通过 `GET /model/status` 判断实际就绪状态。内置 AI 插件的请求体示例见 [Lumichera 插件集成指南][host-expand]。

## 4. 两种模式的开发要求

### 4.1 `external` 外部服务

1. 独立部署服务并先启动 HTTP 监听。注册时填写 Lumichera 能访问的基地址，并使用该实例独立的 Bearer 密钥。
2. 使用宿主现有加密信封调用 `POST /appstore/expand/register`，在加密前的 JSON 顶层显式填写 `"protocol_version": "1"`。已安装插件填写的值须与已登记的包协议一致。协议校验通过后，主程序会回调 `/model/status`，`idle`、`loading` 或 `ready` 可通过存活检查。对暂时不可达或操作冲突做限频重试。退出前调用同路径的 `DELETE`，可省略该字段。信封、字段和凭据要求见 [Lumichera 插件集成指南][host-expand]。
3. 对被官方 Registry 登记的 ID，先安装对应的登记包，再启动和反向注册外部服务。主程序按包内身份和版本登记，部署方保证实际运行服务与登记包对应。撤销或身份拒绝后按修复流程处理。
4. 推荐在登记包提供基础部署文档。大型模型、数据库和服务数据由部署方管理。`external` 的 `runtime` 可省略。如果保留运行信息，禁止声明 `runtime.env_type`。在 Lumichera 安装登记包后，服务部署和启动由插件部署方完成。

### 4.2 `managed` 托管进程

- 发布优先采用自包含 `binary`。`runtime.env_type` 与 `runtime.command` 必填。`binary` 和 `venv` 的 `runtime.command` 使用包内相对路径，`venv` 需在目标平台验证可迁移性。`system` 的 `runtime.command` 使用从宿主 `PATH` 查找的裸命令名，依赖应在部署文档列出并在目标宿主验收。
- 接收宿主传入的 `${PORT}` 和 `${TOKEN}`，监听 `127.0.0.1` 和指定端口。使用会话令牌校验 HTTP 请求。托管模式禁止传 `--service-url` 触发反向注册。
- 建议实现鉴权后的 `POST /shutdown`，收到后停止接收请求、释放资源并退出。日志写到标准输出或标准错误，避免输出令牌及用户数据。
- 推荐实现由 `runtime.check_args` 调用的快速自检。该参数组替代正常 `runtime.args`，无端口和令牌占位符展开。自检在安装暂存和启动前运行，默认超时 5 秒。验证依赖、所需文件及模型可用性，成功退出码为 `0`，失败输出简明错误。自检避免启动常驻服务、依赖联网或写入持久数据。
- 托管进程运行时从 `LUMICHERA_PLUGIN_DATA_DIR` 取得持久数据目录。包目录用于程序和只读资源，更新、回滚或卸载可能替换或移除它。业务数据格式升级应支持备份或回退验证。旧插件写入包目录的数据须在切换前迁出。

`windows/amd64` 托管包的 Manifest 示例如下。示例要求包内存在 `bin/worker.exe`，且程序实现对应命令行参数及 `FaceDetect` 接口。

```json
{
  "schema_version": 1,
  "id": "example-face-worker",
  "kind": "expand",
  "type": "FaceDetect",
  "name": "示例识别服务",
  "version": "1.0.0",
  "protocol_version": "1",
  "mode": "managed",
  "compatibility": { "os": ["windows"], "arch": ["amd64"] },
  "runtime": {
    "env_type": "binary",
    "command": "bin/worker.exe",
    "args": ["--host", "127.0.0.1", "--port", "${PORT}", "--token", "${TOKEN}"],
    "check_args": ["--self-check"],
    "auto_start": true
  }
}
```

## 5. 打包与 Release

### 5.1 安装 ZIP

推荐将 `manifest.json` 直接放在 ZIP 根目录。托管包包含程序及声明的资源。外部登记包至少包含清单，可附图标和部署说明。

```text
example-face-worker-1.0.0-windows-amd64.zip
├── manifest.json
├── bin/
│   └── worker.exe
├── README.md
└── LICENSE
```

- 压缩体积与实际解压总量各自最多 **512 MiB**，ZIP 条目最多 **10,000**。禁止符号链接、绝对路径和 `..` 路径穿越。`manifest.json` 使用 UTF-8 编码，最多 256 KiB。图标、包内模型和 `runtime.required_files` 使用包内相对路径。Unix 目标的包内托管可执行文件须保留执行权限位。
- `bundled` 模型须声明包内路径。必选模型必须随包提供，并填写真实 SHA-256。模型随包提供时建议同时填写实际字节大小，验包工具会核对已声明的摘要和大于零的大小。大型模型可声明为 `source: external`，并在部署文档中说明获取、校验和加载方式。托管包禁止声明 `source: download` 且 `required: true` 的模型。省略 `required` 时默认为 `true`。
- ZIP 以 GitHub Release 附件发布。GitHub 自动生成的源码归档不用于安装。附件文件名应稳定，建议采用 `<id>-<version>-<os>-<arch>.zip`。

### 5.2 `release-assets.json` V1

清单使用 UTF-8 编码，与 ZIP 一起作为同一 Release 的附件上传。`schema_version` 固定为整数 `1`。`artifacts` 是非空数组，每条记录必须填写 `file`、`os` 和 `arch` 字符串。`min_service_version` 和 `max_service_version` 是可选的服务端宿主版本边界，填写时使用无 `v` 前缀、不带 `+build` 的 SemVer。区间包含端点，且下界不得高于上界。省略边界或填写空字符串表示该方向不限。

```json
{
  "schema_version": 1,
  "artifacts": [
    {
      "file": "example-face-worker-1.0.0-windows-amd64.zip",
      "os": "windows",
      "arch": "amd64",
      "min_service_version": "",
      "max_service_version": ""
    }
  ]
}
```

`release-assets.json` 是插件仓库的待审核输入，不是最终 Registry 目标。签名发布时，Registry 工作流还必须补齐目录顶层 `format`、`schema_version`、`revision`，插件 `plugin_id` / `repo` / `type` / `name`，以及版本的 `mode`、提交和 Release 身份；下载地址字段转换为 `download_url`。撤销清单另行输出 `rules` 与 `releases`。最终格式与完整示例以[签名目标契约](./lumichera-github-plugin-registry-operations-plan.md#21-签名目标契约)为准。

- 平台标识使用 1 至 32 位 `[a-z0-9_-]`，例如 `windows` 和 `amd64`。`managed` 必须指定具体 `os`。`external` 登记包经兼容性验证可以使用 `any/any`。`os=any` 时 `arch` 必须为 `any`。
- 同版本下，规范化后的 `(os, arch)` 相同的制品范围不得交叠，端点相接也算交叠。不同匹配档位可以共存。宿主先按平台和版本范围过滤，再按精确 `os/arch`、`os/any`、`any/any` 的顺序选包。最高的可用档位有多个候选时，宿主拒绝选包。
- `file` 必须唯一、以 `.zip` 结尾（后缀大小写不限），并与实际附件名完全一致。文件名不得含首尾空白、目录分隔符、冒号、空字符或 `..`。当前验包工具对未列入清单的 ZIP 发出警告，只有清单中声明的 ZIP 参与验包。解析器会忽略未知字段，发布时按本节列出的字段名填写。
- Registry 工作流从 GitHub 获取发布提交、Release ID 和 Asset ID，验包工具从实际附件计算大小和 SHA-256。开发者提交 Release 和制品清单，官方 Registry 审批后签名并分发目录。已批准的同版本制品保持固定，修正通过新版本交付。

## 6. 本地验包与发布验收

在本项目根目录运行以下命令。示例假定附件清单和 ZIP 都在 `dist` 目录。

```powershell
python -m app.cli inspect .\dist\example-face-worker-1.0.0-windows-amd64.zip --os windows
python -m app.cli verify-release --plugin-id example-face-worker --release-assets .\dist\release-assets.json --tag v1.0.0 --no-prerelease
```

`inspect` 检查单个 ZIP 及 Manifest。`verify-release` 另外核对 tag、发布版本、预发布标记、附件清单和跨附件一致性。两条命令均要求包内显式声明 `"protocol_version": "1"`。缺少声明的旧制品须补齐 Manifest 后以新版本发布。预发布版本使用 `--prerelease`。两条命令均只做静态检查，`runtime.check_args` 与接口行为须在目标宿主上验收。正式验包使用 Registry 工作流获取的 GitHub 附件身份。

- [ ] 本地静态验包通过。测试缺失、格式错误及无效的令牌，核对健康接口的初始化、就绪及失败响应。
- [ ] `external` 验证首次注册、掉线后的重注册、注销，以及独立服务与登记包的版本一致。`managed` 验证自检、动态端口、令牌、正常启动和停止。
- [ ] 在声明支持的 Lumichera 版本和平台上实际调用业务接口。从上一版升级和显式回滚时核对数据是否可读。
- [ ] 发布 Release 后，用官方 Registry 工作流核对实际附件及其身份，确认验包通过。
- [ ] 首次发布提交插件 ID 与仓库的登记 PR。版本获批并进入官方目录后，在 Lumichera 中验证浏览、下载、安装和运行。

插件开发者负责插件代码、安装包及测试结果。目录维护者负责审批、签名和撤销。Lumichera 负责验证目录和执行安装策略。

## 关联文档

- [插件中心命令行用法与 CI 验包](../README.md#命令行使用)
- [GitHub 发布与 Registry 运维](./lumichera-github-plugin-registry-operations-plan.md)
- [Lumichera 扩展 Manifest 规范][host-manifest]
- [Lumichera 插件集成指南][host-expand]
- [Lumichera Registry 接入指南](https://github.com/Lumichera/lumichera_service/blob/main/docs/github-registry-integration.md)

[host-manifest]: https://github.com/Lumichera/lumichera_service/blob/main/docs/expand-manifest-spec.md
[host-expand]: https://github.com/Lumichera/lumichera_service/blob/main/docs/lumichera-plugin-integration-guide.md
