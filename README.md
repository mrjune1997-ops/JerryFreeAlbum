# Jerry Free Album · 杰瑞自由画册

<p>
  <a href="https://github.com/mrjune1997-ops/JerryFreeAlbum/releases/latest"><img src="https://img.shields.io/github/v/release/mrjune1997-ops/JerryFreeAlbum?display_name=tag&color=blue" alt="release"></a>
  <img src="https://img.shields.io/static/v1?label=license&message=Noncommercial&color=orange" alt="license">
  <img src="https://img.shields.io/static/v1?label=platform&message=Windows%20%2B%20Android&color=lightgrey" alt="platform">
  <img src="https://img.shields.io/static/v1?label=python&message=3.11%2B&color=3776ab" alt="python">
</p>

> **产品画册**管理 + 报价选购单 + PI 单据工具。
> Windows 桌面端（Python + WebView2）与 Android 端（Kotlin + Compose）双端一体，
> 同一 WiFi 下扫码配对即可把电脑上的画册同步到手机现场报价。

**简体中文** | [English](README.en.md)

> **许可证：仅限非商业使用。** 个人、学校与公益机构免费使用；公司经营使用（含企业内部使用）
> 需[付费买断授权](COMMERCIAL-USE.md)。

<p>
  <img src="screenshots/desktop-02-products.png" width="100%" alt="产品管理">
</p>

手机端（内置示例画册）：

<p>
  <img src="screenshots/android-01-empty.png" width="24%" alt="手机画册列表">
  <img src="screenshots/android-02-sample-grid.png" width="24%" alt="手机产品网格">
  <img src="screenshots/android-03-sample-detail.png" width="24%" alt="手机产品详情">
</p>

> 手机端截图取自 App 内置的**示例画册**（通用品类占位数据），不需要连接电脑。

---

## 这个软件解决什么问题

做产品外贸的业务员通常有这几样东西同时存在：一本几十兆的 PDF 画册、一个 Excel 报价表、
一堆微信里发来发去的产品图，以及每次改价都要重做一遍的 PI。

Jerry Free Album 把它们合成一套本地数据：

- **一份产品数据**（图、型号、参数、价格）同时供画册浏览、报价单、PI、手机端使用；
- **改价只改一处**，汇率换算、阶梯价、已有单据的「价变」提示统一由价格引擎处理；
- **手机装个 App 就能拿走全部画册**，客户现场翻图、看参数、算价，不必联网、不必带电脑；
- **所有数据都在自己的电脑上**（SQLite + 图片目录），没有账号、没有云端、没有订阅。

## 功能

### 画册与产品

- 多本画册并存，每本独立设置币种、价格显示开关、封面与品牌 Logo；
- 产品支持任意数量图片（1:1 方格位，首图自动作封面）、多型号（SKU）、参数表、可复用型号标签；
- 批量导入：整文件夹拖进来，按文件名里的型号自动归位；
- 只读「浏览」模式：搜索名称/型号/参数，点图全屏查看，适合直接对着客户翻；
- 产品横向对比：每列一个产品、每行一个参数，最高值标红，可勾选参与排名的参数。

### 价格

- 人民币为**锚值**，切换美元/欧元按牌价换算，切回人民币恢复原值，来回切换不产生分差；
- 阶梯价（数量区间价）、整单折扣、每件减免、运费、税费、定金比例；
- 缺价产品显示「面议」，不会用 0 冒充价格；
- 一键更新牌价后，历史单据保留原币金额，需要时手动「同步当前价」。

### 报价单与 PI

- 选购单：左侧挑货（可跨画册）、右侧改套数/个数，小计与总额实时计算；
- 可把多个产品「绑定」成组合框，PI / PDF / HTML / 长图保持组合连续展示；
- PI 单据：单号、日期、卖方公司资料、客户资料、自由条款、电子章、导出语种；
- 导出：打印 / PDF、独立 HTML（图片内联，可直接发客户）、Excel、长图、复制表格；
- 客户档案：历史 PI 数量、最近下单日、各币种累计金额，支持从历史单复制为新单。

### 手机同步（局域网）

- 电脑端开启同步后生成二维码；手机扫码或从截图识别，一次性配对；
- 手机可下载整本画册（含封面、双 Logo、型号、参数、价格基准），离线翻图与出离线报价单；
- 手机上的改价与新建 PI 可回传电脑，未回传的改动有保护提示；
- 能力协商：旧版电脑缺少新接口时，手机端提示升级而不是静默丢字段。

### 工程细节

- 桌面端单进程：内置 uvicorn 跑在本机随机端口 + WebView2 原生窗口，关窗即退，不留后台进程；
- 端口占用自动顺延、单实例互斥、崩溃写日志并弹窗给出日志路径；
- 六种界面语言：简体中文 / English / Русский / Español / Português / العربية（含 RTL）；
- 导出语种与界面语种分离，PI 可按客户语种单独导出。

## 截图

| 画册列表（空库） | 产品管理三栏工作区 |
|---|---|
| ![](screenshots/desktop-01-library.png) | ![](screenshots/desktop-02-products.png) |

| 批量导入：三步向导 | 打包分发：打包前检查 |
|---|---|
| ![](screenshots/desktop-03-bulk-import.png) | ![](screenshots/desktop-04-pack.png) |

| 手机同步：局域网二维码配对 | 客户档案与 PI 台账 |
|---|---|
| ![](screenshots/desktop-05-phone-sync.png) | ![](screenshots/desktop-06-customers.png) |

设置：图片压缩、拍摄识别、外观与本地数据

<img src="screenshots/desktop-07-settings.png" width="100%" alt="设置">

> 以上截图均为**空库状态**或 App 内置**示例画册**，不含任何真实客户、产品、Logo 与价格。
> 程序本身不自带数据，首次启动是空库。

## 仓库结构

```
JerryFreeAlbum/
├── windows/                 桌面端（Windows 10/11）
│   ├── desktop/             入口 app_main.py、PyInstaller spec、安装包脚本
│   ├── server/              FastAPI 服务：画册、价格、PI、同步、导出（88 个模块 + 测试）
│   ├── prototype/           前端单页（原生 JS，无构建步骤）
│   ├── i18n/                界面词条与语言包生成
│   ├── docs/                设计文档（价格报告、归档格式、迭代决策）
│   └── tools/               打包校验、端到端脚本
└── android/                 Android 端（minSdk 26 / target 35）
    ├── app/src/main/java/   Kotlin + Compose，93 个源文件
    ├── app/src/test/        单元测试与解析夹具
    └── tools/               模拟器联调与协议校验脚本
```

两个端是独立版本号（桌面 `1.4.7` / 安卓 `1.11.1`），但**接口契约必须对齐**：
改动了 `windows/server/mobile_api.py` 的路由或响应字段，就要重新打包桌面端，否则手机端会静默失配。

## 快速开始

### 桌面端（开发模式）

```bash
cd windows
python -m venv .venv
.venv\Scripts\activate
pip install -r server/requirements.txt

python desktop\app_main.py            # 打开原生窗口（推荐）
# 或只跑后端，用浏览器访问 http://127.0.0.1:8799/app
python -m uvicorn server.fx_api:app --port 8799
```

要求 Python 3.11+（开发与发布使用 3.13），Windows 10/11 自带 WebView2 运行时。

数据目录默认 `windows\server\data`（开发态），可用环境变量覆盖：

```bash
set FREE_ALBUM_DATA=D:\my-album-data
python desktop\app_main.py
```

### 桌面端（打包发布）

```powershell
powershell -ExecutionPolicy Bypass -File windows\desktop\build.ps1 -Version 1.4.7
# 产物：windows\dist\JerryFreeAlbum\（绿色版目录）
#       windows\dist\JerryFreeAlbum-1.4.7-portable.zip
#       windows\dist\JerryFreeAlbum-1.4.7-setup.exe（需要 Inno Setup 6）
```

也可以直接跑官方发布包里的 `JerryFreeAlbum.exe`（onedir 格式，请整体解压后运行，不要单独复制 exe）。

### Android 端

```bash
cd android
# 新建 local.properties，写入 sdk.dir=<你的 Android SDK 路径>
gradlew.bat testDebugUnitTest      # 单元测试
gradlew.bat assembleDebug          # 产物：app/build/outputs/apk/debug/
```

需要 JDK 17 与 Android SDK 35。README 中的 APK 为 **debug 签名**测试包，
正式分发请自行配置 `keystore.properties` 并用 release 变体签名。

## 数据与备份

一切数据都在一个目录里，整目录复制即完成备份：

```
data/
├── album.db      画册、产品、价格、客户、PI（SQLite）
├── images/       产品图片（按画册分目录）
├── packs/        画册分享包 zip
├── selections/   报价单导出的独立 HTML
└── logs/         运行日志（出问题先看 desktop.log）
```

桌面安装版默认在 `%LOCALAPPDATA%\JerryFreeAlbum\data`，绿色版在 exe 同级 `data`。
换位置：程序目录下 `free_album_data.txt` 写一行绝对路径即可，不必搬动图片。

## 手机同步的安全边界

- 同步端口只开放**只读**接口（浏览画册、看参数、查价格、取图片）；
  改价、删产品、打包等写操作不在该端口上，局域网访问一律 404；
- 配对码生成、设备列表、撤销设备只能在**本机**操作，局域网来源返回 403；
- 配对码 10 分钟过期，可随时在「已配对设备」里断开；
- 关闭同步会真正停掉监听端口，不是「界面关了其实还开着」；
- 同步只在局域网内进行，不经过任何服务器；未连接实体手机时，摄像头扫码需自行验证。

## 测试

```bash
# 桌面端（912 项）
cd windows && python -m pytest server -q

# Android（125 项）
cd android && gradlew.bat testDebugUnitTest
```

## 作者与联系

**潘俊杰（Jerry Paul）**

- QQ：`1172972274`
- 邮箱：`jerrypaul1997@qq.com`
- GitHub：[@mrjune1997-ops](https://github.com/mrjune1997-ops)

软件内「设置 → 关于」同样展示以上署名与联系方式。
对客导出的报价单与 PI **不包含**作者联系方式，署名只出现在软件关于页与画册包元数据中。

## 许可证

**仅限非商业使用**。本仓库采用 [PolyForm Noncommercial 1.0.0](LICENSE) 并附加两条条款：
不得加自己的 Logo / 改名换图标后当作自己的产品发布，不得为开发同类产品而逆向本软件。

- 个人学习、研究、业余项目、学校与公益机构：免费使用；
- **公司经营使用（含企业内部使用）必须付费买断授权**，见 [COMMERCIAL-USE.md](COMMERCIAL-USE.md)；
- 第三方依赖各自遵循其许可证，见 [THIRD-PARTY.md](THIRD-PARTY.md)。

> 许可变更说明：`v1.4.7` 及更早版本以 MIT 发布，已获得的副本仍适用 MIT；本仓库当前版本起适用上述非商业许可。
