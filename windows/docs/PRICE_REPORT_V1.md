# 离线价格报告 v1

桌面导出 .catalogue，手机依据原包返回 price_report.json。本契约不包含手机本体、云服务或账户同步。

~~~json
{
  "schemaVersion": 1,
  "baseImportId": "原包 manifest.importId",
  "albumId": 123,
  "currency": "CNY",
  "exportedAt": "2026-11-25T12:00:00+08:00",
  "products": [{
    "productId": 456,
    "pricing_mode": "lump_sum",
    "lump_type": "range",
    "lump_price_cents": null,
    "lump_min_cents": 30000,
    "lump_max_cents": 40000,
    "lump_note": "按整套报价",
    "updatedAt": "2026-11-25T12:00:00+08:00",
    "variants": [{"variantId": 789, "price_cents": 12800, "updatedAt": "2026-11-25T11:55:00+08:00"}]
  }]
}
~~~

## 字段语义

- albumId / productId / variantId 对应 SQLite 整数 ID，不用数组顺序、名称或型号字符串匹配。
- baseImportId 复制原包的 manifest.importId。旧 / 未知基准允许预览，会提示并保守列出冲突。currency 必须与当前画册一致，不自动换算。
- exportedAt 必填 ISO8601 时间；行更新时间用于对比展示，缺省用根时间。
- 金额为 **非负整数分或 null**，使用画册币种且在 **册级调整前**。调整百分比由 manifest.rulePercent 提供，不把 final_cents 或 price_text 再写回。
- pricing_mode 为 per_variant / lump_sum。lump_type 为 fixed / range / negotiable，非活动的未设置类型可为 null。
- fixed 使用 lump_price_cents，range 使用 lump_min_cents / lump_max_cents（最低不得超过最高），negotiable 不显示金额。
- 切模式不得主动清空另一侧数据；保留原值或省略未编辑字段。
- 只处理明确出现的价格字段。缺失不修改；型号对象缺少 price_cents 同样不修改。有数字时写现有覆盖价并保留录入价；显式 price_cents:null 清空该型号录入及覆盖价，表示未报价。
- lump_note 是可合并的报价说明，必须为字符串；名称、spec / params、图片、条码、起订量、排序等一律不合并。
- 重复产品 / 型号 ID 拒绝；未知产品 / 型号列于 preview.skipped；型号必须属于相应产品。

## .catalogue 格式

GET /api/albums/{albumId}/catalogue 返回 ZIP，扩展名为 .catalogue，命名遵循图册_身份名称_版本_日期。

| 文件 | 内容 |
| --- | --- |
| manifest.json | schemaVersion=2、appVersion、exportedAt、importId、albumId、currency、rulePercent、productCount、tagCount、author、warnings |
| tags.json | 全部标签（含状态），id/name/aliases/dataType/unit/step/groupId/sortOrder，同时保留 snake_case 字段 |
| data.json | 产品、型号、规范化 params、兼容 spec、pricingMode / lumpSum、原价格字段及派生展示字段 |
| images/ | 包内产品 / 型号图片的相对路径 |
| price_report.json | 对应本次 importId 的 v1 报告模板 |

data.json 中 final_cents / price_text 是调整后展示结果。产品 lump_*_cents、型号 price_cents / 原价格列是报告源值。型号 params / param_overrides 为显式覆盖，spec 可为已解算兼容值。

## 预览、人工选择、应用和撤销

1. POST /api/desktop/price-report/preview，body 为完整报告。返回 changes、skipped、staleBase、expectedFingerprint，**不写价格**。
2. 每个 change 包含 key、ID、field、desktop/mobile/base、conflict、desktopTime/mobileTime。逐个冲突选择 resolutions[key] 为 desktop 或 mobile。非冲突默认手机，也可显式保留桌面。
3. POST /api/desktop/price-report/apply，body 包含 report（原报告对象）、expectedFingerprint（本次预览值）及 resolutions 字典。例如型号 key 为 456:v789，总报价字段 key 为 456:lump_min_cents。
4. 同一事务重新核对指纹；并发变化要求重新预览。应用前整库备份并保存受影响价格 before/after。零变更不覆盖已有撤销记录。
5. POST /api/desktop/price-report/undo 撤销最近一次有效应用。涉及价格再次编辑、产品已删除或币种已变更时拒绝自动撤销；后续参数、文案、图片和其它产品改动保留。

校验失败为 HTTP 400，detail 给出可展示原因。既有其它 API 错误形状保持原状。全部新传输均使用本机服务及离线文件。
