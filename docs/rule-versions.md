# 规则版本操作与接口示例

每条规则维护独立的 V1、V2、V3 等配置版本。新增规则创建 V1；版本号按该规则的历史高水位递增，删除旧版后不会复用号码。内部规则主键保持稳定，修改对外业务 `id` 不会断开版本链。

## 配置、名称和全局信息

版本保存八个完整配置字段：`name`、`description`、`rule_type`、`field_defs`、`require_field_name`、`system_prompt`、`prompt_template`、`output_schema`。其中 `name` 是业务规则名称，和用于区分版本的 `version_name` 是两个独立概念。

业务 `id`、项目归属和排序属于规则全局信息，不入版。查看旧版时不会恢复旧业务 ID 或旧项目归属；比对历史则保留调用发生时的业务 ID、项目和配置快照。

| 操作 | 配置版本行为 | 默认调用行为 |
| --- | --- | --- |
| 新增规则 | 创建 V1 | 跟随最新，执行 V1 |
| 保存，省略请求体 `version` | 和最新版配置、版本名相比；有变化则追加 | 跟随最新时切新版；已固定时保持原版 |
| 保存，请求体带整数 `version: N` | 和 VN 相比；有变化则原位覆盖 VN | VN 是默认所选版本时，下次调用即使用覆盖后配置 |
| 只修改业务 ID 或项目 | 更新全局信息，不制造配置版本 | 下次调用使用新业务 ID、当前项目 |
| 独立修改版本名称 | 不追加版本 | 配置和选版保持原样 |
| 删除旧版 | 移除该版，后续分配不复用该号码 | 最新版、固定默认版禁止删除 |

`version_name` 是最长 200 个字符的字符串，可为空。追加时省略则继承最新版名称；覆盖时省略则继承被覆盖版名称。配置和版本名都没变时返回 `changed: false`，不创建新版。字典的键顺序不影响相等判断；数组顺序、字符串空白、提示词换行和 JSON 布尔/数值类型会影响判断。

PUT 继续采用完整配置替换语义，省略配置字段会使用模型默认值；调用方应提交希望保存的完整配置。旧 PUT 调用方不传版本选择器时，默认追加有变化的配置。

## 管理接口

所有管理接口沿用现有鉴权和管理员会话 CSRF 约定。下列示例用程序 API Key；先把 `XIGUI_API_KEY` 设置为自己的密钥。版本号必须为正整数，不存在的规则或版本返回 404，非法形状返回 422。

| 方法与路径 | 请求 | 主要返回 |
| --- | --- | --- |
| `POST /admin/rules` | 旧规则配置，可选 `version_name` | 旧创建响应，创建 V1 |
| `GET /admin/rules/{id}` | 无 | 最新版旧配置字段，外加 `revision/latest_version/default_version/version_name/version_count` |
| `PUT /admin/rules/{id}` | 完整配置；可选 `version`、`version_name` | 旧更新响应，外加 `rule_version/revision/changed` |
| `GET /admin/rules/{id}/versions` | 无 | 规则元信息和按版本号倒序的版本列表 |
| `GET /admin/rules/{id}/versions/{v}` | 无 | 规则元信息、该版 `version/name/created_at/updated_at/config` |
| `PUT /admin/rules/{id}/default-version` | `{"version": null}` 或 `{"version": N}` | 更新后的规则版本元信息 |
| `PATCH /admin/rules/{id}/versions/{v}/name` | `{"name": "新名称"}` | 更新后的版本元信息；不追加 |
| `DELETE /admin/rules/{id}/versions/{v}` | 无 | 更新后的规则版本元信息 |
| `GET /admin/rules/{id}/versions/diff` | Query：`from_version`、`to_version` | 配置差异 |

创建及查询示例：

```bash
curl -X POST http://localhost:6549/admin/rules \
  -H "Authorization: Bearer $XIGUI_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"id":"R_VER","name":"金额一致","version_name":"基线","prompt_template":"比较 A:{field_a} 与 B:{field_b}"}'

curl http://localhost:6549/admin/rules/R_VER \
  -H "Authorization: Bearer $XIGUI_API_KEY"
curl http://localhost:6549/admin/rules/R_VER/versions \
  -H "Authorization: Bearer $XIGUI_API_KEY"
```

版本列表的形状为：

```json
{
  "rule_id": "R_VER",
  "revision": "opaque-token",
  "latest_version": 2,
  "default_version": null,
  "versions": [
    {"version": 2, "name": "候选", "created_at": "2026-11-30T10:05:00", "updated_at": "2026-11-30T10:05:00"},
    {"version": 1, "name": "基线", "created_at": "2026-11-30T10:00:00", "updated_at": "2026-11-30T10:00:00"}
  ]
}
```

`GET .../versions/1` 中的 `config` 仅含八个配置字段，不嵌入业务 `id`、项目、排序、版本名或令牌。现有 `GET /admin/rules/{id}` 始终展示最新版配置，即使默认调用已固定为旧版。

## 保存、覆盖和并发冲突

`revision` 是规则写入令牌，调用方应原样保存、原样回传，不能把它当成配置版本号做运算。单条既有规则及版本的写接口可带 `X-Rule-Revision`；若令牌已过期，返回 409，且整次写入不改变配置、全局信息或版本状态。旧调用方不传此请求头仍允许写入。

以下请求省略 `version`，与最新版比较后追加：

```bash
curl -X PUT http://localhost:6549/admin/rules/R_VER \
  -H "Authorization: Bearer $XIGUI_API_KEY" \
  -H "Content-Type: application/json" \
  -H "X-Rule-Revision: <从最近一次 GET 原样取得>" \
  -d '{"id":"R_VER","name":"金额一致","version_name":"候选","prompt_template":"先统一金额单位，再比较 A:{field_a} 与 B:{field_b}"}'
```

覆盖 V1 时，选择器在 **PUT 请求体**中：

```json
{
  "id": "R_VER",
  "version": 1,
  "name": "金额一致",
  "version_name": "修订基线",
  "prompt_template": "比较 A:{field_a} 与 B:{field_b}，保留原文单位"
}
```

覆盖旧版不会把它变成最新版，也不会改变当前固定默认版本。覆盖最新版会同步旧接口中的最新配置字段。追加或覆盖的响应保留 `status/rule_id/rules_loaded`，并增加实际写入的 `rule_version`、最新 `revision` 和 `changed`。`changed` 表示本次保存是否产生任何实际变更，单独修改全局业务 ID 或项目也为 `true`，但不制造配置版本。

遇到 409 时先保留未保存内容，重新读取规则与版本列表，核对别人改过的配置及默认版本，再由操作者决定重试；直接用旧页面内容无提示覆盖会丢失并发编辑。

## 默认版本与临时选版

`default_version: null` 表示跟随最新；整数表示固定为该版本。固定版本不会随追加新版而改变：

```bash
curl -X PUT http://localhost:6549/admin/rules/R_VER/default-version \
  -H "Authorization: Bearer $XIGUI_API_KEY" \
  -H "Content-Type: application/json" -d '{"version":1}'

# 恢复跟随最新
curl -X PUT http://localhost:6549/admin/rules/R_VER/default-version \
  -H "Authorization: Bearer $XIGUI_API_KEY" \
  -H "Content-Type: application/json" -d '{"version":null}'
```

比对优先级为：显式 `POST /compare?version=N`，其次规则的固定默认版，最后最新版。显式参数只影响这一请求，不改变默认版本。

```bash
curl -X POST 'http://localhost:6549/compare?version=2' \
  -H "Authorization: Bearer $XIGUI_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"rule_id":"R_VER","field_a":{"value":"1.2亿"},"field_b":{"value":"12000万元"}}'
```

成功响应仍平铺回显动态字段：

```json
{
  "rule_id": "R_VER",
  "rule_name": "金额一致",
  "rule_version": 2,
  "version_name": "候选",
  "rule_type": "judge",
  "result": true,
  "reason": "金额一致",
  "time": 120,
  "cost": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
  "field_a": {"value": "1.2亿"},
  "field_b": {"value": "12000万元"}
}
```

字段集合、`name` 必填、`rule_type` 和 `output_schema` 都以实际选中版本为准。非法版本参数返回 422，不存在的版本返回 404，两者均不调用 LLM。未提供字段名时，响应继续省略 `name`，不会输出 `name: null`。

`field_defs` 顶层禁止 `rule_id`、`rule_name`、`rule_version`、`version_name`、`rule_type`、`result`、`reason`、`time`、`cost`，新增、编辑和 YAML 导入使用同一约束。旧库存量不在启动时预扫描；实际选中冲突配置时拒绝使用。`version` 不在此保留集合内，仍能作为普通动态字段，以 `{"value":"业务值"}` 传入；URL query `version` 单独负责选版。`output_schema.properties` 里的嵌套属性名不受顶层保留字限制。

## 版本名称、删除和差异

独立改名不追加版本：

```bash
curl -X PATCH http://localhost:6549/admin/rules/R_VER/versions/1/name \
  -H "Authorization: Bearer $XIGUI_API_KEY" \
  -H "Content-Type: application/json" -d '{"name":"生产已验证"}'

curl 'http://localhost:6549/admin/rules/R_VER/versions/diff?from_version=1&to_version=2' \
  -H "Authorization: Bearer $XIGUI_API_KEY"
```

差异响应为 `{rule_id, from_version, to_version, from_name, to_name, equal, changes}`。`changes` 每项包含 `field`、`kind`（`added/removed/changed`）及存在的 `before/after`；真实 JSON `null` 会保留，原本不存在的值不输出对应键。提示词还带 `lines: [{kind, text}]`，其中 `kind` 为 `equal/removed/added`，保留换行和空白。JSON 配置带 `children: [{path, kind, before?, after?}]`，`path` 用 JSON Pointer，例如 `/properties/summary/type`；根路径为空字符串。

版本名称仅用于标识，不计入配置差异，因此只改版本名称的两版仍可返回 `equal: true`。

删除规则以外的单个版本：

```bash
curl -X DELETE http://localhost:6549/admin/rules/R_VER/versions/1 \
  -H "Authorization: Bearer $XIGUI_API_KEY"
```

最新版或固定默认版删除返回 409；需先解除固定或选定其他默认版本，再删除允许删除的旧版。删除旧版或整条规则都不改写已有比对历史。

## 历史审计

比对在调用 LLM **之前**冻结选中版本、版本名称、八个配置字段、调用时业务 ID 和项目快照。请求进行期间即便有人覆盖版本、改业务 ID、改版本名或删项目，本次历史仍记录调用开始时的值。

历史列表在原有字段外增加实际版本、版本名和显式选版；详情再包含完整配置快照：

| 字段 | 含义 |
| --- | --- |
| `rule_version` | 实际执行的整数版本 |
| `version_name` | 调用前冻结的版本名称 |
| `rule_config_snapshot` | 仅详情返回 `{id, <八个配置字段>}`；`id` 为调用时业务 ID，列表不加载 |
| `requested_version` | query 显式指定的版本；未显式指定时为 `null` |

当前全局项目另存于原有 `project_key/project_name`。`raw_request` 继续保存平铺 JSON 请求体，不把 query 选版参数伪装成动态字段。旧历史无法可靠反推版本，四个新增字段保持 `null`。历史落库失败继续保留原先容错：比对仍返回已成功计算的结果和实际 `rule_version`。

## YAML 与升级

导入保留合并语义和全文件单事务：新规则创建 V1，已存在规则和最新版配置及版本名比较，有变化才追加，无变化跳过；文件外规则不动。省略 `version_name` 时，已存在规则继承最新版名，新规则使用空名。固定默认版本和既有排序保持原样，任一条校验失败则整个文件回滚。

导出仅包含最新版配置、最新版 `version_name`、当前业务 ID 和项目归属；不导出 `versions`、`latest_version`、`default_version`、`revision`。因此导出是配置交换格式，不是完整版本历史备份；跨环境导入后按目标环境自己的版本链管理。

启动迁移采取增量、幂等方式：补齐版本表与新增字段，把旧规则现有配置补为 V1，不改业务 ID 或项目；不扫描顶层字段保留字、不伪造旧历史快照。已有库升级需要必要的 `ALTER/CREATE` 权限。`docs/schema.sql` 是完整新库结构参考，`CREATE TABLE IF NOT EXISTS` 本身不会替旧表补列，升级由启动迁移负责。

## Web UI 操作

规则列表展示最新版号与默认调用状态。打开规则后可选择查看版本，查看旧版时配置表单与版本名对应所选版本，业务 ID 与项目仍是当前全局值。保存前明确选择“追加新版本”或“覆盖所选版本”；单独改版本名用版本改名操作。

版本管理可设置固定默认版本或跟随最新、删除允许删除的旧版，以及选择两个版本查看逐字段差异、提示词行差异和 JSON 结构差异。界面遇到 409 会要求刷新核对，不自动重试覆盖。

Playground 可沿用默认选版或临时指定某一版；输入字段与名称必填提示按选中版本重建，结果显示实际执行的 `rule_version`。历史列表/详情显示实际版本和版本名，并可查看保存的配置快照；旧历史显示版本未知。界面操作仍受现有登录、鉴权和 CSRF 规则约束。
