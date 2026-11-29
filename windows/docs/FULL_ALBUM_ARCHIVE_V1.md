# 同事完整画册 ZIP v1

本格式用于同事接手继续编辑。客户分享包、已有 .catalogue 导出和无 manifest 旧 ZIP 解析路径继续保留，不被本格式替换。软件版本继续只从 server/version.py 读取；本格式不改变 SQLite schema，当前仍为 12。

## 入口

- 打包分发 → 导出同事完整包 → 确认范围 → 导出完整 ZIP。
- 画册列表 → 导入数据包，可选择旧客户分享 ZIP 或新完整 ZIP。
- 导入始终新建画册，不按名称覆盖原画册。若包装盒或历史单据引用其他画册产品，导出前列出来源画册，并递归整册包含；导入后引用指向一同恢复的新副本。

## v1 结构

根索引为 album-archive.json，format=jerry-free-album/full，formatVersion=1。其余成员包括 records.json、images/<源画册ID>/<存储名>_v.jpg 与 _t.jpg、branding/<源画册ID>/<存储名>。品牌图可为 PNG/JPG，按原字节复制，保留透明通道。产品图片是软件已存的大图与缩略图，不宣称恢复原本未存的相机原图。

索引含导出 UUID、导出时间、主画册 ID、软件版本、数据库 schema、逐表行数，以及记录和资源的 SHA256/字节数。导入只读白名单文件，不执行包内 HTML 或 SQL，不使用 extractall。未知文件、重复路径、目录越界、符号链接、缺图、坏哈希或未来 schema 均拒收。限制为单文件 64MiB、总解压后 2GiB，上传也限 2GiB。

## 保存的数据

records.json 白名单表：profiles、albums、products、product_variants、param_tag、product_param、variant_param、images、selection_orders、selection_items、album_refs、currency_changes。

- 保留产品与型号的录入价、覆盖价、显隐、排序、币种、册级调整、总报价存量字段、条码/MOQ 等已有列。
- 参数唯一读写来源仍为规范化表；旧 spec_json 原始字符串作为备份逐字保留，包含无法解析的历史字符串。保存型号 inherit/override/overlay 意图。
- 复制用到的标签及其合并目标，不搬移与画册无关的全局标签；保存别名、单位、类型、分组、排序、启停等定义。
- 复制产品/型号图和待认领图，以及封面、品牌 Logo、客户 Logo。
- 复制本册单据、快照单价及金额参数。单据跟随默认名片时，导出数据固定为源机当前名片；源机没有名片则固定空白身份，避免导入后变为收件人的默认名片。不会修改源库，也不会替换目标已有默认名片。

## 导入选择与回滚

同名/别名且定义相同的标签自动复用；定义不同返回 HTTP 409 TAG_CONFLICTS，包含双方定义和 fingerprint，此时没有导入任何画册。用户逐项选择“另建导入标签”或“使用本机定义”；只有单位、类型兼容时提供复用选项。另建会生成“名称（导入）”等独立名称，并明确提示被跳过的冲突别名。两项参数不能同时映射到同一产品下的一个标签，以免丢值。

提交选择时重新校验标签库指纹；本机库变化则要求重新预览。导入记录和资源复制在同一数据库写事务保护下完成，任何一步失败回滚记录并清理本次新建文件，不覆盖已有文件。取消或未选完不写入。

## 机器相关边界

导入清空源机器 folder_path；新画册 packed_revision=-1、packed_at=NULL，产品和型号置为待打包。客户端配对 token、全局 app_settings、旧 pack_records 导出历史和绝对路径不迁移。金额快照保持，系统派生的单据编号会随新 ID 变化。

旧客户分享包原先就不含内部加价率、录入/覆盖价区分和继承意图，继续显示原导入警告，不猜测恢复这些信息。永久保留旧包入口通过 server/test_unpack.py、tools/qa_archive.py 的真实 r65 和 tools/smoke140_exe.py 的无 manifest 成品验收防止回退。
