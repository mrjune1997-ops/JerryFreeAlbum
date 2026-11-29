# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置 —— Jerry Free Album 桌面版。

产物
----
dist/JerryFreeAlbum/JerryFreeAlbum.exe   ← 双击即可运行（onedir，推荐）
dist/JerryFreeAlbum-v1.1.1-portable.zip  ← 绿色版压缩包（由 build.ps1 生成）

为什么用 onedir 而不是 onefile
------------------------------
onefile 每次启动都要把 ~80MB 解包到临时目录，冷启动 3–6 秒，
且杀软会对「自解压到 temp 的 exe」格外警惕，容易误报/拖慢。
onedir 是首启动就位，之后 1 秒内出窗口。用户体感差别很大。

为什么不把 server/data 打进去
-----------------------------
1.2GB 图片资产不能进安装包：体积无法接受，升级时还会被整体覆盖。
数据与程序分离，程序升级不动数据，这是桌面软件的基本约定。
"""

import sys
from pathlib import Path

# .spec 由 PyInstaller 执行，这里不能用相对导入，只能自己算路径。
# SPECPATH 是 .spec 所在目录（desktop/），项目根是它的上一级。
ROOT = Path(SPECPATH).resolve().parent      # noqa: F821  (SPECPATH 由 PyInstaller 注入)
SERVER = ROOT / "server"

block_cipher = None

# ---------- 随包携带的只读资源 ----------
datas = [
    (str(ROOT / "prototype" / "feedback.js"), "prototype"),
    (str(ROOT / "prototype" / "customers.js"), "prototype"),
    (str(ROOT / "prototype" / "customers.css"), "prototype"),
    (str(ROOT / "prototype" / "pi141.js"), "prototype"),
    (str(SERVER / "build_info.json"), "server"),
    (str(ROOT / "prototype" / "features140.js"), "prototype"),
    (str(ROOT / "prototype" / "features140.css"), "prototype"),
    (str(ROOT / "prototype" / "comparison.js"), "prototype"),
    (str(ROOT / "prototype" / "comparison.css"), "prototype"),
    # 分享包模板：pack.py 运行时读它生成 viewer.html
    (str(SERVER / "assets"), "server/assets"),
    # 前端单页作为兜底：正常优先读 exe 同级的 prototype/index.html，
    # 用户把 prototype 目录删了也不至于白屏
    (str(ROOT / "prototype" / "index.html"), "prototype"),
    # 语言包与运行时。必须随包带上：index.html 用相对路径引用它们，
    # 缺一个就是「界面全是中文」，用户会当成翻译没做。
    (str(ROOT / "prototype" / "i18n.js"), "prototype"),
    (str(ROOT / "prototype" / "i18n-runtime.js"), "prototype"),
]

# 可选：图标。没有就跳过，不要让打包因为缺一张图直接失败。
_icon_candidates = [ROOT / "desktop" / "app.ico", ROOT / "desktop" / "icon.ico"]
_icon = next((str(p) for p in _icon_candidates if p.is_file()), None)

hiddenimports = [
    "server.customers",
    "server.customer_api",
    # uvicorn 的动态导入：它按字符串加载协议实现，
    # 静态分析看不到，不显式声明就会在运行时报 "Could not import module"
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    # FastAPI / Starlette 的间接依赖
    "fastapi",
    "starlette.middleware.cors",
    "starlette.responses",
    "anyio._backends._asyncio",
    # 图片与解析
    "PIL._tkinter_finder",   # 避免 Pillow 的一些可选后端告警
    "multipart",
    # 业务模块（按需 import 的地方不少，全列出来最稳）
    "server.db",
    "server.images",
    "server.image_import",
    "server.image_match",
    "server.pack",
    "server.price_engine",
    "server.fx_parser",
    "server.fx_api",
    "server.desktop_api",
    "server.paths",
    "server.version",
    # 选购单（1.2.0）：selection_api 由 fx_api 静态 import，
    # quote 在 selection_api 里也是静态 import —— 但这里仍然显式列出，
    # 与上面其他业务模块同一口径：打包漏模块只在成品里暴露，代价太高。
    "server.selection_api",
    "server.quote",
    # Excel 导出（P3）：sheet.py 在 build() 内部才 `from openpyxl import ...`，
    # 是**函数内 import + 可选依赖**，静态分析完全扫不到。
    # 不声明的话，打包后点「导出 Excel」会永远回 501「缺 openpyxl」——
    # 而开发机上（venv 里装着）怎么点都正常，属于最容易漏到客户手上的那种。
    # 同时把 openpyxl 用到的子模块列全：它自己也有几个运行时导入。
    "server.sheet",
    "openpyxl",
    "openpyxl.workbook",
    "openpyxl.styles",
    "openpyxl.utils",
    "openpyxl.writer.excel",
    "openpyxl.cell._writer",
    # openpyxl 写 xlsx 时用 et_xmlfile 流式拼 XML；纯 import 扫不到
    "et_xmlfile",
    # 长图（P1/P2）：card.py 由 card_api 静态 import，但出图还依赖
    # Pillow 的字体渲染路径，显式列一次避免某些后端被裁掉。
    "server.card",
    "server.card_api",
    "server.selection_money",
    # 1.3.0 新增：个人身份（名字/职位/公司/电话/WhatsApp/邮箱 + PI 的
    # 条款与收款信息）。profile_api 由 fx_api 顶格 import，理论上扫得到，
    # 但这里是「客户拿到 PI 却看不到收款账户」的那一类问题，代价太高，
    # 与其他业务模块同一口径，显式列出。
    "server.profile_api",
    "server.branding",
    # gaps.py 与 unpack.py **只**以函数内 import 出现，全仓没有一处
    # 顶格导入 —— PyInstaller 的静态分析完全扫不到。
    #   gaps   → 画册「还缺什么」检查（未定价/缺图/坏图），打包后点这个
    #            按钮会 500，而且不提示原因；
    #   unpack → 导入别人的分享包，打包后这个功能直接消失。
    # 两者都只在成品里暴露，开发机上永远正常，所以必须写死在这里。
    "server.gaps",
    "server.unpack",
    "server.contacts",
    "server.pricing",
    "server.param_values",
    "server.param_api",
    "server.catalogue_search",
    "server.catalogue_transfer",
    "server.catalogue_api",
    "server.comparison",
    "server.album_archive",
    "server.quote_pdf",
    "server.selection_fx",
    "server.export_locale",
    "server.export_view",
    "server.export_api",
    # 手机同步：这两块都在函数内 import，静态分析扫不到。
    # sync_server 里 `import segno` 写在 qr_svg 内部（可选依赖，缺了要能降级），
    # 不声明的话打包后二维码永远渲染不出来，而且不报错 —— 最难查的那种。
    "server.mobile_api",
    "server.sync_server",
    "server.mobile_bridge",
    "segno",
    # pywebview 的 Windows 后端
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "clr_loader",
    "pythonnet",
]

# 明确排除：这些进了包只会变大，且可能和主程序抢依赖
excludes = [
    "tkinter", "matplotlib", "numpy", "pandas", "scipy",
    "PyQt5", "PyQt6", "PySide2", "PySide6",
    "IPython", "jupyter", "notebook", "pytest", "setuptools",
    "pymupdf", "pymupdf4llm",     # 只在一次性脚本里用，桌面程序不需要
    # tzdata / pytz —— 排除。
    #
    # 它是 IANA 时区数据库，**605 个文件**、表观只占 ~500KB。
    # 体积上完全不值得为它纠结（4KB 簇下也就 2.4MB），真正的代价是文件数：
    # 605 个额外条目会把安装时的写入次数、以及杀软首次扫描的耗时
    # 拉长一大截 —— 装一个 60MB 的软件却要落 700 多个文件。
    #
    # 本程序的时间全部是本地墙上时间（datetime.now()），从不做跨时区换算：
    # 画册、单据、报价单上的日期都是「我这台电脑的今天」。
    # 唯一读时区的是 uvicorn 的日志时间格式，退化到系统本地时间即可。
    # 所以整个包排除，功能无损。
    #
    # 注：曾据 `du` 的读数以为它占盘 604MB —— 那是 MSYS/`du` 按 1MB 块
    # 报数的假象。真实占盘请用 PowerShell 按 4K 簇算，别信 `du -sh`。
    "tzdata",
    "pytz",
    # 注意：opentelemetry / itsdangerous / markupsafe **不能排除**。
    # 试过，启动直接崩：fastapi 0.163 的 routing → background →
    # telemetry/_api.py 是**模块级** import opentelemetry，不是可选集成。
    # 排除后表现是「exe 双击后窗口一闪而过」，日志里是
    # ModuleNotFoundError: No module named 'opentelemetry'。
    # 这三项加起来不到 5MB，不值得为它换一个启动即崩的风险。
]

a = Analysis(
    [str(ROOT / "desktop" / "app_main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="JerryFreeAlbum",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                    # UPX 压缩会被部分杀软当成加壳病毒
    console=False,                # 桌面软件不弹黑框
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=_icon,
    version=str(ROOT / "desktop" / "version_info.txt")
            if (ROOT / "desktop" / "version_info.txt").is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="JerryFreeAlbum",
)
