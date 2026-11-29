# 第三方组件许可 / Third-Party Licenses

本软件（Jerry Free Album）自身的代码以仓库根目录 `LICENSE` 授权（PolyForm Noncommercial 1.0.0
+ 附加条款，仅限非商业使用）。

**本文件列出的第三方组件仍按其各自许可证授权**，本项目的许可不改变、也不限制这些组件各自许可证
赋予你的权利。换言之：你可以单独使用这些开源库（包括商业用途），只是不能把本项目作为整体商用。

This project's own code is licensed under `LICENSE` (PolyForm Noncommercial 1.0.0 with additional
terms, noncommercial use only). The third-party components below keep their own licenses; this
project's license neither changes nor restricts the rights those licenses grant you.

---

## 桌面端 / Desktop (`windows/`)

| 组件 | 许可证 | 用途 |
|---|---|---|
| FastAPI | MIT | HTTP 服务框架 |
| uvicorn | BSD-3-Clause | ASGI 服务器 |
| Starlette（FastAPI 依赖） | BSD-3-Clause | ASGI 工具集 |
| Pydantic（FastAPI 依赖） | MIT | 请求/响应模型 |
| python-multipart | Apache-2.0 | 表单与文件上传 |
| Pillow | MIT-CMU (HPND) | 图片解码、缩放、EXIF 转正 |
| lxml | BSD-3-Clause | HTML 解析 |
| beautifulsoup4 | MIT | HTML 遍历 |
| requests | Apache-2.0 | 联网取牌价（仅显式触发时） |
| segno | BSD-3-Clause | 配对二维码（纯 Python、直出 SVG） |
| openpyxl | MIT | PI 导出 Excel |
| pywebview | BSD-3-Clause | 原生窗口 + WebView2 承载 |
| PyInstaller | GPL-2.0 **含 bootloader 例外** | 打包成 exe |

> PyInstaller 的许可证是 GPL-2.0 加一项明确例外：用它打包的程序**不受 GPL 传染**，可以按自己的
> 许可分发。这是 PyInstaller 官方长期提供的例外条款。

界面字体使用操作系统自带字体（Windows 上为 Microsoft YaHei / Segoe UI），不随程序分发字体文件。

## Android 端 / Android (`android/`)

| 组件 | 许可证 |
|---|---|
| Kotlin 标准库、kotlinx.coroutines、kotlinx.serialization | Apache-2.0 |
| Jetpack Compose（ui / material3 / foundation）、AndroidX Core、Activity、Lifecycle、Navigation | Apache-2.0 |
| Room（runtime / ktx / compiler） | Apache-2.0 |
| DataStore Preferences | Apache-2.0 |
| OkHttp | Apache-2.0 |
| Coil（图片加载） | Apache-2.0 |

## 图标与素材 / Icons and assets

`windows/desktop/app.png`、`android/app/src/main/res/drawable/ic_launcher_*` 为本项目自制，
随本项目一同授权。截图中的界面为程序自身渲染，不含第三方素材。

## 说明 / Notes

- 上表按发布时的依赖版本整理；新增依赖前请先确认其许可证与本项目许可不冲突；
- 如果你把这些组件**单独**取出用于自己的项目，只需遵守它们各自的许可证，与本项目许可无关；
- 若某个依赖的许可证未来发生变化，以该依赖自身发布内容为准。
