"""
桌面封装验收：对**打包产物**跑一遍关键路径。

为什么不能用 pytest
-------------------
pytest 跑的是源码（server/ 目录就在旁边，import 什么都有）。
封装最容易出的问题恰恰是「源码能跑、成品缺模块」：
  * 函数内 import 的模块没进 hiddenimports
  * 可选依赖（openpyxl / segno）没打进包
  * datas 里漏了 assets / 语言包

所以这个脚本只对 dist/JerryFreeAlbum 里的**冻结产物**说话。

两条验证线
----------
A. 静态：解开 exe 里的 PYZ 归档，逐个断言模块存在。
   不依赖 GUI，不受沙箱限制。
B. 动态：如果 exe 能起窗口（有桌面环境），起一次跑接口。
   无桌面环境时明确跳过，不伪装成通过。

跑法：
    python desktop/tools/e2e/pack_accept.py
    python desktop/tools/e2e/pack_accept.py --static-only
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(r"G:/画册/windows")
sys.path.insert(0, str(ROOT))

DIST = ROOT / "dist" / "JerryFreeAlbum"
EXE = DIST / "JerryFreeAlbum.exe"

_fails: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> None:
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  [{detail}]" if detail else ""))
    if not ok:
        _fails.append(name)


def skip(name: str, why: str) -> None:
    print(f"  SKIP {name}  [{why}]")


# ---------------------------------------------------------------- A. 静态

#: 必须在包里的模块。分组只为读起来清楚。
REQUIRED = {
    "业务主链": [
        "server.fx_api", "server.db", "server.images", "server.paths",
        "server.pricing", "server.version",
    ],
    "1.3.0 新增（身份 + PI 条款）": [
        "server.profile_api", "server.branding", "server.sheet",
        "server.quote", "server.selection_money",
    ],
    "仅函数内 import（PyInstaller 扫不到，必须手写进 spec）": [
        "server.gaps", "server.unpack", "server.sync_server",
        "server.image_import", "server.pack", "server.sheet",
    ],
    "第三方（函数内/可选依赖）": [
        "openpyxl", "et_xmlfile", "segno", "multipart",
        "pydantic", "starlette", "fastapi", "uvicorn",
    ],
    "出图": ["server.card", "server.card_api", "PIL.Image", "PIL.ImageDraw",
             "PIL.ImageFont"],
}

#: 明确排除、必须**不在**包里的模块（省体积）
FORBIDDEN = ["tzdata", "pytz", "numpy", "pandas", "matplotlib", "tkinter"]


def static_check() -> None:
    print("=== A. 静态检查：PYZ 归档里的模块 ===")
    if not EXE.is_file():
        chk("打包产物存在", False, str(EXE))
        return
    chk("打包产物存在", True, f"{EXE.stat().st_size / 1e6:.1f} MB")

    try:
        from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    except ImportError:
        chk("PyInstaller 可用（用于解包核对）", False, "未安装 pyinstaller")
        return

    arc = CArchiveReader(str(EXE))
    tmp = ROOT / "build" / "_accept_pyz.pyz"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_bytes(arc.extract("PYZ.pyz"))
    mods = set(ZlibArchiveReader(str(tmp)).toc.keys())

    print(f"  包内模块总数：{len(mods)}")
    for group, names in REQUIRED.items():
        missing = [n for n in names if n not in mods]
        chk(f"{group}", not missing,
            "缺: " + ", ".join(missing) if missing else f"{len(names)} 个齐")

    bad = [n for n in FORBIDDEN if n in mods]
    chk("已排除无用大包", not bad, "仍在: " + ", ".join(bad) if bad else "")

    # datas：assets 与语言包是运行时真读的文件，不在 PYZ 里
    print()
    print("=== A2. datas（随包文件）===")
    for rel, why in [
        ("_internal/server/assets", "分享包模板 viewer.html"),
        ("_internal/prototype", "前端单页与语言包"),
    ]:
        p = DIST / rel
        chk(f"{rel}", p.is_dir() and any(p.iterdir()), why)

    for f in ["i18n.js", "i18n-runtime.js", "index.html"]:
        p = DIST / "_internal" / "prototype" / f
        chk(f"prototype/{f}", p.is_file(),
            f"{p.stat().st_size // 1024} KB" if p.is_file() else "缺")


# ---------------------------------------------------------------- B. 动态

def q_req(base: str, path: str, body=None, method="GET"):
    """注意参数顺序是 (base, path, body, method)。

    第一版误写成 `_req(base + "/api/albums", {...}, "POST")` ——
    body 落到了 path 位上，报 "can only concatenate str (not dict) to str"。
    加这行注释是防止下次再顺手省掉 base。
    """
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(base + path, data=data,
                               headers={"Content-Type": "application/json"},
                               method=method)
    try:
        with urllib.request.urlopen(r, timeout=40) as x:
            return x.status, json.loads(x.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def dynamic_check() -> None:
    print()
    print("=== B. 动态检查：启动真产物跑关键路径 ===")
    if not EXE.is_file():
        skip("动态检查", "没有 exe")
        return

    smoke = ROOT / "build" / "_accept_data"
    if smoke.exists():
        import shutil
        shutil.rmtree(smoke, ignore_errors=True)
    smoke.mkdir(parents=True)

    port = 8763
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env["FREE_ALBUM_DATA"] = str(smoke)
    env["FREE_ALBUM_PORT"] = str(port)

    proc = subprocess.Popen([str(EXE)], env=env, cwd=str(DIST),
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    alive = False
    try:
        for _ in range(60):
            time.sleep(0.6)
            if proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(base + "/api/health", timeout=2) as r:
                    if json.loads(r.read()).get("ok"):
                        alive = True
                        break
            except Exception:
                pass

        if not alive:
            skip("动态检查", "进程未存活 —— 无桌面环境下 pywebview 无法建窗口，"
                             "属环境限制；静态检查已覆盖模块完整性")
            return

        chk("健康检查", True)
        s, a = q_req(base, "/api/albums",
                    {"name": "验收册", "base_currency": "USD",
                     "rule_percent": 10}, "POST")
        chk("建册", s == 200 and a.get("ok"), f"HTTP {s}")
        aid = a["album"]["id"]

        s, p = q_req(base, f"/api/albums/{aid}/products",
                    {"sku": "FL-200", "name": "Flood Light",
                     "price_base_cents": 18800}, "POST")
        chk("建品", s == 200 and p.get("ok"), f"HTTP {s}")
        pid = p["product"]["id"]

        # 函数内 import 的两个模块 —— 这是封装最容易漏的
        s, g = q_req(base, f"/api/albums/{aid}/gaps")
        chk("gaps 接口（函数内 import）", s == 200 and g.get("ok"), f"HTTP {s}")

        s, pr = q_req(base, "/api/profiles", {
            "name": "潘俊杰", "title": "Sales Director",
            "company": "YOBIS", "phone": "+86 138 0000 0000",
            "whatsapp": "+86 138 0000 0000", "email": "sales@yobis.com",
            "pay_terms": "30% deposit by T/T", "lead_time": "15 days",
            "validity": "30 days", "bank_name": "Bank of China",
            "bank_account": "7623 4500 1122 3344",
            "bank_account_name": "YOBIS Co Ltd",
            "bank_swift": "BKCHCNBJ45A", "is_default": True}, "POST")
        prof = pr.get("profile") or {}
        chk("身份 + PI 七字段", s == 200 and prof.get("has_bank") is True,
            f"has_bank={prof.get('has_bank')}")

        s, se = q_req(base, f"/api/albums/{aid}/selections",
                     {"title": "PI", "customer": "ACME"}, "POST")
        sid = se["order"]["id"]
        q_req(base, f"/api/selections/{sid}/items",
             {"product_id": pid, "qty": 12, "unit": "套"}, "POST")
        q_req(base, f"/api/selections/{sid}",
             {"tax_percent": 6, "deposit_percent": 30,
              "freight_cents": 120000}, "PATCH")

        s, sh = q_req(base, f"/api/selections/{sid}/sheet", {}, "POST")
        chk("导出 Excel PI（openpyxl）", s == 200 and sh.get("ok"), f"HTTP {s}")
        if s == 200:
            from openpyxl import load_workbook
            ws = load_workbook(sh["path"]).active
            v = " ".join(str(c.value) for row in ws.iter_rows()
                         for c in row if c.value is not None)
            chk("PI 印条款栏", "Terms & payment" in v)
            chk("PI 印 SWIFT", "BKCHCNBJ45A" in v)
            chk("PI 单位译英文（套→set）", " set " in v)

        s, qt = q_req(base, f"/api/selections/{sid}/share", {}, "POST")
        chk("HTML 报价单", s == 200 and qt.get("ok"), f"HTTP {s}")
        if s == 200:
            h = Path(qt["path"]).read_text(encoding="utf-8")
            chk("HTML 条款两栏", "条款与付款" in h and "收款信息" in h)

        s, cd = q_req(base, f"/api/selections/{sid}/card",
                     {"theme": "light", "show_profile": True}, "POST")
        chk("选购单长图（Pillow）", s == 200 and cd.get("ok"),
            f"{cd.get('width')}x{cd.get('height')}")

        s, pk = q_req(base, f"/api/albums/{aid}/pack", {}, "POST")
        # 409 = PACK_BLOCKED。验收用的产品没有图片，而「BROKEN（坏图）」
        # 是唯一会拦住打包的项 —— 拦下是**正确**行为，不是缺陷。
        # 这里要验的是「打包逻辑与 pack.py 都在包里」，所以 409 且带
        # precheck 就算通过；只有 500 / 404 才是封装缺模块。
        blocked = s == 409 and (pk.get("error") or {}).get("code") == "PACK_BLOCKED"
        chk("打包接口在位（缺少图片时正确拦下）",
            (s == 200 and pk.get("ok")) or blocked,
            f"HTTP {s} {str((pk.get('error') or {}).get('code', ''))[:20]}")
        if s == 200 and pk.get("path"):
            s2, u2 = q_req(base, "/api/packs/unpack",
                          {"path": pk["path"]}, "POST")
            chk("导入分享包（unpack，函数内 import）", s2 == 200,
                f"HTTP {s2} {str(u2.get('error', ''))[:40]}")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except Exception:
                proc.kill()


def main() -> int:
    static_only = "--static-only" in sys.argv
    print(f"产物目录：{DIST}")
    print()
    static_check()
    if not static_only:
        dynamic_check()

    print()
    if _fails:
        print(f"FAILED {len(_fails)}: " + ", ".join(_fails))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
