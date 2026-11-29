# 桌面版 1.4.0 实施与验收记录

## 实际工程与文件映射

按用户确认的完整桌面计划实现 T1–T12。原始 Markdown 是参考规格，冲突以用户确认的计划及仓库为准。实际工程是 **Python / FastAPI + SQLite + pywebview（WebView2）+ 内嵌 HTML/JS + PyInstaller / Inno Setup**，不是 Tauri。保留原 API 名称、界面框架和导航，没有新增外部运行时在线请求。

| 能力 | 实际文件 |
| --- | --- |
| 版本唯一来源 | server/version.py |
| Schema、迁移、产品 / 型号、价格与报价快照 | server/db.py、server/fx_api.py |
| 参数 / 查询解析、单位归一化、固定分档 | server/param_values.py |
| 标签库、规范化参数编辑、复制 / 粘贴 | server/param_api.py |
| FTS、AND / 区间搜索、聚合、排序及建议 | server/catalogue_search.py |
| 服务端统一定价与价格格式化 | server/pricing.py |
| UI：标签、参数、报价模式、搜索、分档、灯箱、对比 | prototype/features140.js、prototype/features140.css |
| 原桌面入口与静态白名单 | prototype/index.html、server/desktop_api.py |
| 自包含 HTML 及真正的 PDF 导出 | server/quote.py、server/quote_pdf.py、server/catalogue_api.py |
| .catalogue ZIP、价格报告、合并与撤销 | server/catalogue_transfer.py、server/catalogue_api.py |
| 原分享包双模式展示 / 反向导入兼容 | server/pack.py、server/assets/viewer.html、server/unpack.py |
| 桌面构建与新资源 / 模块打包 | desktop/build.ps1、desktop/JerryFreeAlbum.spec、desktop/installer.iss |
| 验收 | server/test_param_values.py、server/test_catalogue_140.py、tools/qa140.py、tools/validate140_data.py、tools/smoke140_exe.py |

## 数据与迁移

- SQLite schema 从 **7 升至 12**，保留历史补列迁移。新增 param_tag、product_param、variant_param、产品双报价字段、型号条码 / 起订量 / 参数模式、明细报价模式快照及 FTS。
- 参数表使用产品 / 型号 ID 与标签 ID 的组合主键，含外键及数值索引。所有新参数实体读写使用规范化表；兼容响应仍为 spec 字典。
- 升级前用 SQLite backup API 备份为 album.db.bak-含微秒时间戳，避免备份覆盖。Schema 和参数迁移在同一事务；失败回滚并用 SQLite 备份 API 恢复，避免直接覆盖 WAL 库。
- 产品与型号都逐所有者校验键值对数量，再校验总数。原值保留于 value_text；无法解析的数值字段为空并进入 migration_report.json。坏 JSON 原字符串保留在旧列和报告中。
- **旧 spec_json 列作为只读迁移备份保留，新编辑不会覆盖，参数为空时也不会回退读取。** 新建记录仅使用旧列默认值。
- 历史大小写不同的标签保留，不强制合并；ID 使用名称散列，碰撞时加原名散列后缀。新录入解析名称及别名，避免改名后重复创建。
- “关于 / 数据维护 → 查看迁移报告”可查看来源 / 目标 schema、备份路径、数量和解析异常。

### 型号参数兼容偏差

原版 None=继承、空对象=明确无参数、非空对象=完整独立表。迁移保留 inherit / override 语义，避免把用户清空的参数重新补回。本次新覆盖 UI 使用 **overlay 模式**：未填键继承产品，同名键覆盖；响应增加 param_overrides，并继续给出已解算的兼容 spec。继承项为灰色并有 tooltip。旧 API 的完整表语义保留。

### 标签与录入保护

- 标签支持改名、旧名别名、number/text/enum、单位、步长、分组、排序、启停。最近使用 8 项优先，可按名称 / 别名搜索并创建。
- 合并前备份。若同一所有者的两个标签值不同，整次合并被阻止并列出 ID，须先人工处理；相同值可去重合并。不会静默丢弃来源值。
- 重复添加保留原值并聚焦已有行。数值标签的新非法值阻止保存；text/enum 可保存文本。旧导入路径继续保留原自由文本，避免导入丢失。
- 复制支持勾选标签；两列粘贴先预览，未匹配标黄，可一键新建，重复跳过，非法值阻止整批写入。首次有效录入可推断标签单位。
- 延续原型号卡片结构，条码 / 起订量 / 排序在“更多”中编辑，未更换为新组件库或另一个页面框架。

## 价格、查询与固定分档

- 金额均为整数分，币种属于画册；保留册级调整、原覆盖价及报价加入时快照。切换 per_variant / lump_sum 仅改模式，长期保留两侧价格。
- 保留旧“型号全缺价时可回落产品级价”的兼容规则。缺价型号可暂存并在 .catalogue manifest 中警告。未填值 null 不伪装成零元，显式 0 分仍是合法价格。
- 列表、详情、搜索共用前端纯价格函数；服务端 pricing.format_price 用于 API、分享包及一致性验收。型号有覆盖价时显示并编辑有效覆盖价，原录入价保留。
- 总报价区间显示调整后上下限。报价单区间默认采用最低价；面议须先填写协商单价。明细保存报价模式，切换不会重写已有行；按型号分别成行、总报价按产品成行。
- FTS5 搜名称 / 型号 / 条码 / 说明，并以转义 LIKE 兼容中文子串。全部条件参数化；标签逐条 EXISTS 并按 AND 组合，支持数值 / 价格区间、相关度 / 价格 / 更新时间排序、分组标签树和可执行空结果建议。
- 整册参数和型号批量读取，消除列表参数 N+1 查询。

分档采用 **floor(value/step)**，区间为左闭右开。修正原规格冲突示例如下（对应验收已修改）：

| 样本 | step | 正确结果 |
| --- | --- | --- |
| 5500 / 6000 / 6500 K | 500 | 5500–6000K(1)、6000–6500K(1)、6500–7000K(1)，共 3 档 |
| 5 / 50 / 48 W | 5 | 非空档按 5、45、50 数值升序，单值列表按 5、48、50 升序 |
| 23 款均为 12 V | 合法步长 | 单值入口 12V(23)，所在固定档计数也是 23 |

聚合提供固定档及单值，空档置灰。双滑块超过 60 档时步长倍增；单值与区间选择互斥。原文“5500/6000/6500 合一档”不再作为验收标准。

## HTML / PDF、导出、合并与撤销

- 自包含 HTML 继续可转发。PDF 复用同一报价模型、HTML、图片和快照，通过 **已安装的 Edge 或 Chrome** 本地打印，不下载浏览器或增加在线服务。无引擎 / 打印失败明确报错，可从 HTML 打印。页脚作者及版本取共享常量和版本模块。
- .catalogue ZIP 包含 manifest.json、全部 tags.json、data.json、images/，另附 v1 price_report.json 模板。Manifest 含 schemaVersion=2、动态 appVersion、importId、albumId、currency、rulePercent、导出时间、计数、作者和警告。标签提供 camelCase 别名并保留 snake_case 字段。
- 价格报告 v1 详见 docs/PRICE_REPORT_V1.md。按产品 / 型号整数 ID 匹配，**只处理报价模式、总报价字段及型号价格**。缺失字段不修改；显式型号 price_cents:null 才表示清价。
- 使用导出基准 / 桌面当前值 / 手机值三方比较。双方改为不同值必选；无已知基准保守列为冲突。旧基准提示“基于旧数据”，允许人工选择后合并。
- 预览不写入。冲突未选择、币种不符或预览后价格变化时拒绝写入。合并前整库备份；在一次事务内成组保存总报价上下限，避免中间范围无效。
- 保存受影响价格 before / after 快照，只撤销最近一次有效合并的价格，保留后续文本、参数、图片和其它产品改动。价格再次编辑、相关产品删除或币种改变时拒绝自动撤销。无实际变更不覆盖上次撤销记录。
- 手机本体不在本次范围；本仓库输出离线数据和报告契约，未代替手机端实现。

## 版本与发布保护

- server/version.py 是唯一手工版本源；构建默认读取，显式版本不符即失败。UI 从 /api/desktop/info 获取；EXE、安装器和导出清单同源。
- 构建生成 server/build_info.json，“关于”读取真实构建时间，不读取冻结模块不存在的虚拟文件时间。
- 新 JS/CSS 仅白名单提供，PyInstaller、安装器及语法检查均包含它们；新业务模块显式纳入隐藏导入对账。
- 发布只用独立 release* 目录；拒绝清理 dist，也拒绝覆盖发布目录中已有用户 data。每次 EXE 冒烟使用独立 build/smoke_data-*。**原 dist/JerryFreeAlbum/data 未被迁移或覆盖。**
- 产物在 release-140：JerryFreeAlbum/JerryFreeAlbum.exe、JerryFreeAlbum-1.4.0-portable.zip、JerryFreeAlbum-1.4.0-setup.exe。

全流程复现命令（测试、JS、依赖、EXE / PDF / 合并验收及安装器）：

~~~powershell
powershell -NoProfile -ExecutionPolicy Bypass -File desktop/build.ps1 -OutputRoot release-140 -PythonExe C:\Users\Jerry\.workbuddy\binaries\python\versions\3.13.12\python.exe
~~~

## 验收证据与尚缺条件

| 项目 | 证据 / 结果 |
| --- | --- |
| 既有集成回归 | 741 passed，build/tests-140-ui1.log |
| 新增核心验收 | test_catalogue_140.py 22 项通过；含参数、12 个搜索场景、失败回滚、双模式 PDF、价格冲突 / 乐观锁 / 撤销、分档和 HTML 往返 |
| 发布全量 | 最终全流程构建 763 passed in 66.75s；build/build-140-final.log、build/pytest.log |
| 语法 / 依赖 | check_js.py、check_pack_spec.py；项目无另设 lint 配置，使用现有门禁及 Python 编译检查 |
| 浏览器 | tools/qa140.py 最新重跑通过：真实本地图上传、列表 / 编辑角标入口、缩放 / 平移 / 切图重置 / 关闭，参数 / 模式 / 搜索 / 分组聚合 / 覆盖价显示 / 冲突 / 撤销；build/qa140-latest.log、build/qa140/result.json 与截图，pageerror=0；已目视检查产品、聚合、冲突及关于截图 |
| 灯箱内存 | 最新 7 图连续切换 28 次，performance.memory JS heap 实测增量 130048 字节，约 0.12MB，低于 50MB；该指标不代表整个 GPU 或进程驻留内存 |
| 1000 款性能 | 最终全量构建中 30 次组合查询 P95=17.78ms（阈值 80ms）；build/pytest-005715/test_search_1000_p950/performance.json |
| 真实库副本迁移 | 原 schema7，4 款 / 28 型号；38 条产品参数全保留，型号参数原本为 0；10 条解析异常原值留存；build/validation140/result.json |
| 100 款合成导入 | 100 产品 / 100 型号、200 产品参数，未冒充真实数据；同上记录 |
| 冻结 EXE 功能 | tools/smoke140_exe.py 硬门禁通过：从成品实际接口导出 / 解析 PDF、核对 133760 分合计，导出 ZIP，验证冲突不自动写入、合并及撤销；build/smoke140_exe/result.json、PDF / PNG；已渲染并目视检查中文 PDF |
| 完整构建 | build/build-140-final.log；绿色版和 Inno Setup 安装包不包含用户库或测试库 |

**100 款真实数据导入尚缺样本。** 提供的真实库及已有分享包都只有 4 款；已完成其只读源副本迁移和 100 款合成规模导入。在足量样本到位前，不将 T12 此条真实数据验收标为通过。未执行真实系统安装 / 卸载，以免改动用户已安装应用；已生成安装包并运行 EXE 成品验收。

## 2026-11-26 后续迭代：横向对比

本节记录后续源码状态，不覆盖前述 release-140 的历史验收结论。用户的对话选择优先于参考报告：新产品不自动带入标签；对比由用户逐项勾选，默认不排名。

### 实际文件映射

| 文件 | 本轮用途 |
| --- | --- |
| server/comparison.py | 只读规范化产品参数；纯函数逐行比较；一项按数值降序重排完整产品列，多项保留调用方最初选入顺序 |
| server/catalogue_api.py | 新增 POST /api/desktop/product-comparison；不改原有 API 名称 |
| prototype/comparison.js、comparison.css | 左栏“其他”下的产品对比入口；1–10 款预览、至少 2 款对比；每行勾选、一键对比；滚动时参数标签固定 |
| prototype/index.html、server/desktop_api.py | 页面加载和本地静态资源白名单 |
| desktop/JerryFreeAlbum.spec、desktop/build.ps1 | 将新模块和两份前端资源加入冻结包及 EXE 同级 prototype 目录 |
| desktop/tools/check_js.py | 纳入 comparison.js 的语法检查 |
| server/test_comparison.py | 28 项对比验收：单项/多项、整列对齐、数值排序、范围上限、并列、单位冲突、空值/文本、输入校验、只读性 |
| tools/qa_comparison.py | 隔离导入真实旧包、实际浏览器点选、单/多项切换、并列标红、10 款上限、横向滚动、浅/深色验证 |
| tools/smoke140_exe.py | 新增冻结程序的静态资源、单项排序、多项独立比较及批量报价操作验收；本轮因单实例锁尚未执行到这些检查 |

### 最终交互规则

- 每列始终属于同一个产品，使用产品级参数；不移动单个值去凑各行顺序。
- 只勾选一项并执行对比：数值从高到低排列整列产品；文本和缺失放末尾；并列保持选入顺序。
- 勾选两项及以上：按产品最初选入顺序展示，各行分别比较，不算综合分数。
- 每行的最高值只标红，并列最高都标红；不显示“第一名”“第二名”等名次文字，也不追加排名徽标。未选行只展示为常规灰色。
- 范围按上限。纯文本、缺失不作为零；不足两个有效数值或单位不一致时说明原因并跳过该项。只统一现有单位别名和大小写，不假设 W 与 kW 可直接混比。
- 调整参数或产品后清除旧高亮，待再次一键对比。Chip 等项目由用户不勾选即可保留展示。

本轮未迁移数据库，schema 仍为 12；不改写任何产品参数、原 JSON 备份或报价数据，不增加外部网络请求。

### 当前验证与交付边界

- 全量后端：791 passed in 72.83s；build/tests-comparison.log。
- 原有 UI 回归：tools/qa140.py 通过；build/qa140-comparison.log。
- 最新纯标红界面：build/qa-comparison/20261126-213220/result.json；实际点击验证通过，pageErrors=[]、remoteRequests=[]。r65 仍保留 6 产品、42 型号、10 图片、缺图 0；原 ZIP 的 SHA256 前后相同。单项/多项/并列及浅深色截图保留在同目录。
- JS 语法、Python 编译、打包模块对账通过。
- 独立编译产物：release-compare-preview/JerryFreeAlbum/JerryFreeAlbum.exe。最新 comparison.js/css 同步到外部和 _internal/prototype，未改 release-140、dist 或用户数据库。
- **EXE 成品启动验收未通过前置条件**：当前用户正在运行 dist/JerryFreeAlbum/JerryFreeAlbum.exe；具名单实例锁拒绝预览程序启动，日志为 build/smoke_data-20261126212835527/logs/desktop.log。未关闭用户程序，未修改单实例策略。build/build-comparison-preview.log 已记录门禁失败，未生成本轮发布 ZIP 或安装器。关闭当前旧版后才能启动预览并补做成品验收；此处不把此前 EXE 成功记录冒用为本轮成功。
- 完整同事画册包与其他待确认项继续列于 docs/NEXT_ITERATION_DECISIONS.md；本轮不宣称整份后续修改报告已全部交付。

## 2026-11-26 后续迭代：同事完整包与报价按钮交付

本节是前述状态的后续结果。未改 server/version.py 的 1.4.0 或数据库 schema12；未运行用户实库迁移。修改前文件备份在 _backup/archive-20261126-214617。参考报告中的建议不会替代用户在对话中的明确选择。

### 实际文件映射

| 文件 | 实现与验收职责 |
| --- | --- |
| server/album_archive.py | 完整 ZIP 协议、递归引用收集、资源校验、标签冲突预览、ID 重映射、事务恢复及失败清理 |
| server/unpack.py | 在原入口增加完整格式识别；其余仍走原 read_pack/import_pack，保留旧参数调用方式 |
| server/fx_api.py | 原 /api/packs/unpack 增加可选标签选择字段；分块接收上传；冲突 409、坏包 400；旧错误码保留 |
| server/catalogue_api.py | 新增 full-archive/summary 和 full-archive；此前新增 variant-pricing 预览/提交保持同名 |
| prototype/index.html、features140.js | 旧导入按钮支持两种 ZIP；独立完整包导出；冲突下拉逐项人工选择并展示双方定义；保留客户打包入口 |
| i18n/ui.json、prototype/i18n.js | 补新 ZIP 提示与按钮翻译，重编语言包；完整保留原词条 |
| desktop/JerryFreeAlbum.spec | 将 album_archive 加入冻结依赖，未引入新运行时依赖或网络请求 |
| server/test_album_archive.py | 27 项：数据/资源往返、别名冲突、兼容性、陈旧指纹、损坏记录/ZIP、资源失败、默认身份、递归与循环引用 |
| server/test_variant_pricing_actions.py | 14 项：统一填价后单改、清询价及确认指纹、快照/参数/存量总报价保留、无型号与零价、非法金额 |
| tools/qa_archive.py | 实际上传真实旧 r65、导出完整包、制造冲突后取消/点选、复原数据资源、统一填写后手动改价、单独报价确认 |
| tools/smoke140_exe.py | 在实际冻结 EXE 上验完整包、品牌图与单据快照往返，以及无 manifest 旧 ZIP；同时验报价/对比/PDF/价格报告 |

### 规格细化与保存边界

- 同事包为 ZIP 根 album-archive.json（full v1），不是替换客户分享格式或原 .catalogue。金额全部保留为整数分，保持实际源币种及内部加价设置。
- 原 JSON 备份列直接复制，不重新解析或重写。产品/型号参数仍只从规范化表提供新版本 API 读写。
- 引用产品所属来源画册递归整册包含，导出确认中列出范围。所有画册、产品、型号、图片、标签、单据和引用使用新 ID，原数据不被覆盖。
- 参数标签只包含画册使用项及合并目标。同名/别名但定义不同需要人工决定；不同单位/类型禁止误复用；不丢弃任何参数值来绕过重复键。
- 单据的默认身份在导出数据内固定为源机当时身份；源机没有则固定空身份。目标已有默认名片不变；原单价快照与金额参数保留。派生单据编号随新 ID 改变。
- 机器目录、配对 token、全局设置和旧导出路径不搬；新画册待打包。不会声称旧客户包能恢复原来不含的封面、内部价规则或继承意图。
- 统一报价是当前型号批量录入，可随后单改；型号单独报价在确认后清空型号价与产品回落价。覆盖价一并清除，避免掩盖新填写价格；存量总报价和已建单据快照保留。
- 格式与边界详见 docs/FULL_ALBUM_ARCHIVE_V1.md。无新增外部运行时请求，未更改已有 API 名称。

### 最新验证结果

| 项目 | 最新证据 |
| --- | --- |
| 完整构建全量 | 832 passed in 76.21s；build/pytest.log、build/build-colleague-140.log |
| 专项回归 | 128 passed（归档、报价按钮及 i18n）；build/tests-archive-buttons.log |
| JS 与依赖对账 | check_js.py、check_pack_spec.py 随完整构建通过；build.ps1 UTF-8 BOM 保留 |
| 原 UI 回归 | build/qa140-archive.log、build/qa140/result.json；灯箱 heap 增量 127212 字节 |
| 对比点击回归 | build/qa-comparison/20261126-220341/result.json；只标红、单项整列排序、多项各行最高值、并列、10 款和深浅色 |
| 真实 r65 完整往返 | build/qa-archive/20261126-221412/result.json：6 产品、42 型号、10 图片、58 产品参数、406 型号参数；原值与文件字节保留、无缺图、原 ZIP SHA256 相同 |
| 实际报价按钮 | 同上浏览器：统一 7 型号 50.00 后只改单一型号为 43.00；其余仍 50.00；取消单独报价不变，确认后全部询价；源画册不变 |
| 真实 EXE | build/smoke140_exe/result.json：完整包/透明品牌资源/快照、旧无 manifest ZIP、对比、报价按钮、冲突不自动写入、撤销、PDF 文本均通过 |
| PDF | build/smoke140_exe/frozen-quotation.pdf、PNG；合计 133760 分，中文、型号与总报价行、版本均核对；已目视检查排版 |
| 1000 款性能 | build/pytest-220423/test_search_1000_p950/performance.json；30 次 P95=21.94ms，小于 80ms |

导出/冲突/成功结果/恢复编辑/报价确认的截图位于最新 qa-archive 目录，已目视检查。导入异常时没有半本画册或残留新资源；已存在资源不会覆盖/删除，空目录也不误删。

### 本轮独立产物

- release-colleague-140/JerryFreeAlbum/JerryFreeAlbum.exe
- release-colleague-140/JerryFreeAlbum-1.4.0-portable.zip（31947198 字节）
- release-colleague-140/JerryFreeAlbum-1.4.0-setup.exe（25219120 字节）
- EXE SHA256：CDCCCE3EF29DB603AE6BE1DDD1A1F08BB800102986C11E1E5DDF7BE07928C1E2。
- 绿色 ZIP SHA256：503320FA9AF67EE58E5E91AEA1E250B5F296166FACD06B867F78A10E18959AD5。
- 安装器 SHA256：36AB72BA0075DDF8A3E27CBD82FFEEC24A44AB1E953E58FA945EB594C311D0DE。

构建时间 2026-11-26T22:05:40+08:00，实际启动采用独立空数据目录；发布目录无 data，打包清单不含任何用户库。未覆盖 release-140、release-compare-preview 或 dist；未替用户安装/卸载。此前单实例锁阻塞的对比预览验收，已由本轮新 EXE 的真实启动补齐。

**仍未声称完成的内容：** 100 款真实样本导入缺足量数据（现有真实 r65 只有 6 款）；同产品重复同名标签、全局删除已用标签后的值处理以及筛选入口取舍仍待用户选择。手机端本体不在本次桌面交付范围。

## 1.4.1 清单 / PI、真实换汇与对客输出

本次沿用现有 Python、SQLite、WebView 与全部原有 API 名称。版本唯一来源仍是 server/version.py。源码修改前备份位于 _backup/pi-fx-20261126-230703；旧发布目录保留。

### 实际文件映射

- server/db.py：schema 13；清单保存客户资料、手填订单编号、电脑本地日期、导出语种、固定汇率快照及金额原币来源；profiles 增加公司地址。selection_detail 直接从规范化产品 / 型号参数表读取有效参数，旧 spec_json 仍为只读备份。
- server/selection_fx.py：人民币基准的 Decimal 换汇、ROUND_HALF_UP 到整数分、按单固定汇率和原币原数追溯。单价、整单减免、运费同步换汇；税额、定金、分期和合计仍由 selection_money.py 单一模型计算，百分比不变。
- server/export_view.py、export_locale.py：所有对客出口共用资料和参数行；翻译仅作用于输出副本；内置词库与本机校对词库分离。缺失译文时阻止输出，Excel 在落盘前检查，不产生未通过校对的文件，也不覆盖先前导出。
- server/export_api.py：新增翻译校对、显式联网翻译草稿、同源 PI 预览 / 打印、已翻译 TSV 复制接口。校对覆盖 HTML、长图、Excel 的同一套可见资料。
- server/quote.py、quote_pdf.py、sheet.py、card.py：客户资料、卖方公司地址与联系信息、订单日期、手填编号；每个产品下方一整行参数，长内容自动换行；型号参数按现有 spec_mode 优先或叠加产品参数。PDF 复用独立 HTML。多页单据表头重复、参数跟随所属产品、金额区仅末尾出现。
- server/card_api.py、selection_api.py、catalogue_api.py、profile_api.py、fx_api.py：保留原接口并扩展 lang、currency 等可选字段；图片下载保持生成时的语种 / 币种。公司地址加入资料管理。业务错误返回结构化错误码。
- prototype/pi141.js、index.html、features140.js：清单客户表单、卖方公司选择、汇率弹窗、输出语种、PI 预览 / PDF / HTML / 打印、产品分享语种与币种选择、译文校对和可选联网草稿。保存请求串行处理，防止较早响应覆盖新输入的客户字段。
- tools/build_export_i18n.py、server/assets/export_i18n.json：编译现有词库和 PI 专用词；英语、俄语、西语、葡语、阿语。Excel 固定英文标签也随输出语种翻译。
- desktop/JerryFreeAlbum.spec、desktop/build.ps1、server/desktop_api.py：将新模块、词库和前端资产纳入桌面构建；build.ps1 保留 UTF-8 BOM。

### 用户追加确认与兼容处理

- 清单 / PI 不展示软件作者姓名与联系方式，HTML 页脚已移除。PDF 复用相同内容；长图、Excel、复制表格同样不添加软件作者信息。软件“关于”页仍保留作者署名。用户选定的卖方公司及其联系人属于单据资料，正常显示。
- 多家公司复用现有 profiles，清单可选择公司；客户资料在清单内填写并按单保存。本单客户付款约定只覆盖该单输出，不反向修改公司模板。
- 例如 40 CNY、1 USD = 8 CNY，切换后单价为 5 USD；税率和付款比例保持不变。反复换币从原币金额换算，避免来回累积误差；手改单价或费用后，以当前清单币种建立该字段的新来源。
- 汇率使用已保存的牌价或手动输入，缺汇率时保留原金额并提示，不允许只换符号。历史订单若此前已被旧版错误改写币种，系统无法可靠推断真实原币，本次迁移不擅自修数；应由用户确认后修正。
- schema 12 升级前备份数据库，失败事务回滚；新增字段有默认值，旧 ZIP 导入入口保留。完整同事包保存新客户字段、公司地址、原币来源和汇率快照，恢复后仍可准确换回原币。
- 原先“无运行时网络请求”的规划按用户本轮明确授权收窄：导出 / 预览 / 打印始终离线；只有点击“联网翻译选中项”才发送勾选原文到 MyMemory 公共服务。返回仅为可编辑草稿，必须手动确认保存；连接失败或额度不足时可手填，不自动保存部分草稿。实际联网样例曾连接超时，未将其记录为线上成功验收。
- 对客文字检查覆盖本程序生成的标签和文本。产品照片、Logo 等原始像素中的文字不做 OCR 或图像翻译；原始产品 / 客户资料不会被译文改写。品牌、型号、数字与用户确认的专名可保留原文。

### 验收证据

- 源版真实浏览器与 PDF / 长图验收：build/qa-pi141/20261126-235528。快速填写的客户全部字段保存一致；切换两家公司、真实换币、翻译校对、HTML / PDF 下载、打印按钮触发、产品英文美元分享通过；没有页面脚本异常或浏览器外部请求。
- 18 条长参数产品生成三页 PI；逐条验证参数与产品同页、列标题重复、合计不重复，已检查渲染页。单项 PI 也已检查参数、客户资料、卖方地址、付款 / 银行信息及金额。打印验证拦截 OS 弹窗，仅确认调用 window.print；未声称真实纸张打印完成。
- 真实旧包浏览器回归：build/qa-archive/20261126-235609。YOBIS2027_r65.zip 的 6 产品、42 型号、10 图、58 产品参数和 406 型号参数保持；完整包恢复、标签冲突人工处理、逐型号改价仍可用；源 ZIP 哈希不变。
- server/test_pi141.py 新增覆盖换汇、缺汇率回滚、往返无累积、跨币新增 / 手改报价、客户与公司资料、型号参数、作者署名不外发、五语种词库、Excel 显式语种覆盖及未译不落盘、完整包新字段往返等回归。
- 最终全量测试、冻结桌面验收及产物哈希在构建完成后补记。100 款真实样本仍不足，不将 6 款或合成数据冒充 100 款真实验收。

## 1.4.3 客户档案卡片、居中弹窗与品牌资源往返

本次以 1.4.2 为基础发布桌面版 1.4.3。右侧客户空状态可直接展开内嵌建档卡，卡片支持收起；客户行和档案标题用名称首字母作为品牌标识。所有原生对话框明确相对视口居中，客户档案、PI、参数管理和标准弹窗提高字号、控件高度与留白。

### 实际文件映射

- prototype/customers.js、prototype/customers.css：新建档案在右侧展开，不再弹窗；表单保留原客户 API，取消可返回先前选中的客户。客户身份标题增加首字母标识。
- prototype/index.html：统一给 WebView 原生对话框指定居中坐标；标准弹窗表单、标题、提示文字和按钮放大。
- prototype/features140.css、prototype/customers.css：F140 与客户管理弹窗固定居中并提高可读性；全屏图片灯箱仍按全屏布局。
- server/pack.py、server/assets/viewer.html：客户分享 ZIP 将册级封面与品牌 Logo 以原格式写进 branding/，查看器展示 Logo 和封面图。
- server/unpack.py：普通旧版分享 ZIP 仍按旧规则导入；新版 ZIP 校验相对路径、读取并重存封面 / Logo，保留 PNG 透明度。声明资源缺失时生成可见提示，不妨碍产品和图片导入；导入回滚清理新写入的品牌文件。
- server/catalogue_transfer.py：桌面 .catalogue 使用 manifest.json 的 assets 路径契约，并把封面、品牌 Logo、客户 Logo 写入 assets/；若数据库记录资源但磁盘文件缺失，则停止导出，不生成残缺包。
- andriod/app/src/main/java/com/jerry/freealbum/data/catalogue/CatalogueArchive.kt 与 CatalogueStore.kt：手机端已有 schema 2 资源解析、落盘及 metadata 保存逻辑，桌面导出现在为其提供这些文件；新增 Android 契约测试覆盖三类资源路径读取。手机端独立版本号未随桌面版本改动。
- server/version.py：唯一软件版本来源更新为 1.4.3；构建脚本继续从该处读取版本。

### 兼容和验收

- 旧分享 ZIP 没有 assets 字段时仍可导入；已有完整画册包格式和旧版数据包接口不改名。
- 分享包封面、Logo 以及 .catalogue 三类品牌图由回归测试验证 ZIP 成员、品牌元数据、文件重存和透明通道。
- Android parser test 验证桌面 .catalogue schema 2 中封面、品牌 Logo 和客户 Logo 的路径可读取；手机导入器保留其现有文件提取与本地 metadata 保存行为。
- 完整测试、桌面构建、冻结版本冒烟和旧发布目录清理结果在发布后补录。

## 1.4.2 客户档案与 PI 历史台账

在 1.4.1 基础上新增客户管理，不改变原有选购单、PI 导出、旧数据包导入和手机接口名称。客户档案可重复建同名记录；归档只改变状态，不级联删除订单。

### 实际文件映射

- server/version.py：版本唯一来源更新为 1.4.2。server/db.py 的 schema 升为 14；新增 customers 表、客户及 PI 索引，并给 selection_orders 增加客户关联和来源单号。升级流程仍会先备份旧数据库并写迁移报告；客户表加入核心表检查，缺表时可重新建表。
- server/customers.py：客户建档、编辑、归档 / 恢复、搜索与分页；PI 台账支持单号 / 标题 / 画册搜索、日期区间、币种、画册筛选及分页。汇总按币种分别显示，不把不同币种混成一个金额。关联老 PI 只写客户外键，不改老 PI 上保存的客户文本、日期、币种或金额快照。
- server/customers.py 与既有 server/db.py：为客户新建 PI 时将档案中的客户名称、公司、地址、电话、语种及成交 / 付款 / 银行资料带入新单。复制历史 PI 会生成新的单号和日期，并复制订单头及明细快照；复制单和原单有独立记录，后续改单不覆盖原 PI。
- server/customer_api.py、server/fx_api.py、server/desktop_api.py：新增本地客户列表、档案、订单筛选、关联历史单、新单和复制路由，以及 customers.js/css 的桌面资源路由。模块未加入手机同步端口。
- prototype/customers.js、prototype/customers.css：在左侧导航中把“客户管理”放到“产品对比”旁边。采用客户列表 / 详情双栏；详情顶部突出 PI 数、最近下单日期和各币种累计金额；历史清单可分页筛选、查看产品 / 型号 / 参数 / 单价 / 小计，并提供“复制为新单”和“打开并编辑”。
- server/album_archive.py：完整画册包将与订单关联的客户档案一并导出、导入。schema 14 以前的完整包如没有客户表，导入时补空表处理；旧版普通数据包解析路径保持原样。
- desktop/JerryFreeAlbum.spec、desktop/build.ps1、desktop/tools/check_js.py、tools/smoke140_exe.py：把客户前端、API 模块加入冻结清单和构建校验；成品冒烟覆盖客户 PI 历史、复制、老 PI 关联和客户数据随完整画册包往返。
- desktop/README-桌面版.txt：新增 1.4.2 客户与 PI 台账试用说明。

### 验收结果

- server/test_customers.py、server/test_customer_api.py 覆盖客户信息、各币种汇总、查询条件、排序 / 分页、1000 位客户档案与 32 张订单的分页、同名建档、老 PI 关联不改写快照、复制后单价和数量独立，以及归档保留历史 / 禁止新增订单。
- 全量后端测试：862 passed。桌面构建内执行 desktop/tools/check_js.py 与 desktop/tools/check_pack_spec.py 均通过。
- 冻结 EXE 冒烟结果：build/smoke140_exe/result.json。客户历史查询、复制新单、历史订单关联、客户档案完整画册包往返均通过；1.4.1 PI 的 PDF 文本、金额、价格冲突拦截 / 撤销、产品对比、完整包和旧版无 manifest ZIP 回归也通过。结果库为独立空库，不含用户数据。
- 1.4.2 独立产物：release-pi-142/JerryFreeAlbum/JerryFreeAlbum.exe，SHA256 1E45FCD6D936CD2B35CA46D2F57DCB875E5ED6ECD5AD2FE35D9FCDAB43EA37B7；绿色版包 release-pi-142/JerryFreeAlbum-1.4.2-portable.zip，SHA256 99A81EA297EE5D2E32F8781677D2D5EF3F5E8063DEFD148922AB020C38086424。本轮生成绿色版与 ZIP；环境没有 Inno Setup，因此没有生成安装器。旧发布目录未覆盖。

### 1.4.3 发布收尾（2026-11-27）

- 1.4.3 发布文件位于 `release-pi-143/`：绿色版 `JerryFreeAlbum-1.4.3-portable.zip`，SHA256 `2AFDA4C71E575D1F58EBDECEC8198C7FDCE15CD35D0880AC15D35D302C5830DE`；安装包 `JerryFreeAlbum-1.4.3-setup.exe`，SHA256 `4BB4EA3F07F3CC692717513DEE2DB66FC4FC20DBB6F8C510B16A7C3BBE1A2F68`；目录版 EXE SHA256 `F9DECCD8E4F5200C3E0425E18C04302FE5C2F81C3C740544AB6D8B952097545F`。
- 绿色版 ZIP 有 190 个成员，没有 SQLite 数据库或 `data/` 用户运行数据目录；发布目录中的 1.4.3 `album.db` 通过 SQLite `quick_check`，并与 1.4.2 数据库逐字节一致。
- `_backup/historical-release-data-143/` 中 1.4.0、同事版 1.4.0 和 1.4.2 的完整 `data/` 树均已与原目录逐文件 SHA256 比对，一致无缺漏。1.4.1 与对比预览目录未发现 `album.db`。
- 最终全量 Python 测试 864 passed；冻结桌面构建、桌面冒烟、JavaScript 语法与打包清单检查通过。Android 资源契约测试已加入，但该环境没有 Java/JDK，无法运行 Android 单元测试。
- 清理旧发布目录的操作被自动审批拦截，未执行删除；`release-140`、`release-colleague-140`、`release-compare-preview`、`release-pi-141` 和 `release-pi-142` 仍在工作区。`release-pi-143/` 与历史数据备份保留。

## 1.4.5 人民币锚值与币种往返

本次将画册产品价格统一锚定为人民币原始金额：人民币切换到外币时按选定汇率计算；外币切回人民币时恢复已保存的人民币分值；外币之间切换时从该人民币锚值重新计算，避免舍入误差累计。PI 已有的原币来源快照逻辑保留，产品目录价格与 PI 价格分别处理。

### 实际文件映射

- server/db.py：schema 升为 16，新增 price_anchors，按产品 / 型号及基础价、覆盖价、总报价字段保存人民币分值。旧 CNY 画册升级时为已有金额回填锚值并保留升级前数据库备份；对外产品价格字段及接口形状不变。
- server/db.py：通过产品、型号、统一报价和批量调价 API 修改人民币价格时同步锚值；外币价格被手动修改后只清除该字段旧锚值，下一次切换时以当时牌价重建。删除产品或型号时清除锚值。
- server/album_archive.py：完整同事画册包携带锚值；schema 15 及更早完整包仍可导入，人民币价格会在导入后回填锚值。旧版客户分享 ZIP 入口不变。
- server/version.py：唯一版本源更新为 1.4.5；桌面说明写明人民币锚值行为。
- server/test_db.py、server/test_album_archive.py：新增价格往返、外币价格编辑、旧 schema 升级备份和完整画册包映射测试。

### 验收

- 全量后端测试：872 passed。
- YOBIS2027_r919.zip 只读解析为 46 个产品、290 个型号。使用此前导入数据的独立副本（去掉临时 QA 型号）在人民币→美元→欧元→人民币切换；产品及 290 个型号的所有价格字段均逐项与初始值完全一致。源 ZIP 未写入发布产物。
- 测试覆盖汇率变动后按原人民币锚值重新计算、手动编辑单项外币价格后只重建该项锚值、schema 15 升级后保留备份，以及完整同事包保留锚值。
- 本轮 100 款数据性能验收未执行；未将样本规模外推为 100 款验收。

### 1.4.5 桌面发布结果（2026-11-27）

- 再次运行全量后端测试：872 passed；JS 语法检查、打包清单检查、冻结桌面启动和业务接口冒烟均通过。
- 冻结程序冒烟确认版本 1.4.5 / schema 16；PI PDF 文本、PI 金额、冲突拦截与撤销、单项 / 多项产品对比、型号报价动作、完整画册包及品牌资源、客户历史 / 复制 / 关联、旧版无 manifest ZIP 导入均通过。
- 绿色版包 release-pi-145/JerryFreeAlbum-1.4.5-portable.zip，SHA256 E5D73731CDFB9529D49383F8A84053D0F410AF2C6EBAECEF7CB99DAECDEC029A；检查确认不包含用户数据库或 data 目录。
- 安装包 release-pi-145/JerryFreeAlbum-1.4.5-setup.exe，SHA256 EB883837D15F746AAFE44B12A0C0836C7771A9FBE367CC6200DAC24EE69F4A6B。
- 目录版 EXE release-pi-145/JerryFreeAlbum/JerryFreeAlbum.exe，SHA256 1A5197D53F5B9CFBF73F9C23181ACB725E554C860C44FBA0249D479C85352ACD。
- 当前 Python 环境没有安装 Ruff，未能执行 Ruff lint；Python compileall、全量测试和构建检查均通过。

## 1.4.6 浏览、图片预览和跨画册组合（2026-11-28）

### 实际文件映射与行为

- prototype/features140.js、prototype/features140.css：产品管理增加独立图片尺寸滑杆，默认 360px，可选 180–640px；按实际区域自动限制尺寸，保存本机选择。侧栏产品管理下新增只读“浏览”，支持切换画册、搜索名称 / 型号 / 参数、查看价格和全屏图片。
- prototype/index.html、i18n/ui.json：选购单说明调整为跨画册选品及组合绑定，并补充对应界面译文。
- server/db.py：schema 16 升至 17，为 selection_items 增加 binding_group_id；升级前沿用既有数据库备份机制。商品价格、参数和图片跟随所属画册；绑定只保存组关系，数量、单价、行折扣仍分别保存。解除绑定不改价格或数量，剩余不足两项的组合自动解除。
- server/selection_fx.py、server/selection_api.py：跨画册添加及同步当前价格均按商品来源画册的加价规则和币种换算，保持原币快照；新增 POST /api/selections/{id}/bind，保留既有接口名。
- server/export_view.py、server/quote.py、server/sheet.py、server/card.py：清单界面、HTML / 打印 / PDF、Excel、长图按组合连续显示；每项下面保留参数。绑定关系随客户订单复制保留。
- server/album_archive.py：完整画册包同时收集订单所引用的来源画册，导入时重映射产品及组合所需标识，避免跨册商品丢失；旧版分享 ZIP 与历史完整包导入入口不变。注意：导出完整包会包含关联画册的数据及资源。
- server/test_selection_multialbum.py、tools/smoke140_exe.py：新增跨册价格 / 参数、换币往返、绑定 / 解除、schema 升级备份、订单复制、完整包往返及组合导出检查；成品冒烟覆盖同一流程。
- server/version.py：唯一版本源为 1.4.6；desktop/README-桌面版.txt 增加操作说明。

### 验收记录

- 隔离测试库位于 build/qa-selection146-20261128-023024-180720/data。桌面实测浏览、切换画册、灯箱、图片 360→500px、跨册挑货、绑定及解除；合计保持正确，商品参数保留。
- 已检查测试 PI PDF 和长图的渲染：灯具与包装处于同一组合框，参数、图片、数量和金额清晰可读，初始合计为 ¥170.00。
- 新增多画册专项测试 5 项通过；发布前将再次运行完整后端测试、JS 语法、Python 编译和冻结清单检查，并构建到独立 release-pi-146 目录。最终结果见下方发布记录。
- 用户提供的画册包仅用作此前测试，未加入源码资源或发布清单；本轮界面验收使用自建隔离数据。

### 1.4.6 发布结果

- 全量后端测试：877 passed（81.96s），日志 build/pytest-146-release-final.log。JS 语法、冻结打包清单、Python compileall 检查通过；前后端金额对拍通过 21 个整单 × 16 字段、10 个单价及 9 个分期用例。环境没有 Ruff，本轮未执行 Ruff lint。
- 首轮检查发现词典生成物未更新；重新生成后全量通过。初次成品启动受隔离 QA 窗口的全局单实例锁影响；关闭该窗口后重新构建及验收通过，未改动正式库。
- 冻结成品确认版本 1.4.6 / schema 17；空库启动为 0 本画册。build/smoke140_exe/result.json 确认跨册选品、来源价格规则、绑定 HTML / PDF / Excel / 长图、解除绑定、订单复制及完整包往返均通过。原有 PI 文本 / 金额、价格冲突与撤销、客户历史、对比、型号报价及旧版无 manifest ZIP 验收继续通过。已检查成品生成的组合 PI PDF 渲染。
- 绿色版 release-pi-146/JerryFreeAlbum-1.4.6-portable.zip（32,012,851 字节），SHA256 852B482749FE7E28E34EB8E7D09C507E297BD59BD191644D8CB64F42DCA20256。ZIP 共 183 项，不含数据库、用户 data 目录或 YOBIS 测试画册包；交付前端文件与源码逐字节一致。
- 安装包 release-pi-146/JerryFreeAlbum-1.4.6-setup.exe（24,944,377 字节），SHA256 786C0F68E26059D24BDFBBAB1838DE7B8A97CFD721C1B8593CE822D503A2C349。
- 目录版 EXE release-pi-146/JerryFreeAlbum/JerryFreeAlbum.exe，SHA256 D25DE8409560771D799576C57E2E7EE594D3E4885DE5F28AD3034BC244E40011。核验清单位于 release-pi-146/release-verification.json。本轮 QA 及成品冒烟进程已退出，旧发布目录和用户数据均保留。
