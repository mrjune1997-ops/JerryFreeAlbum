"""
打包配置与源码依赖的对账。

为什么需要这个脚本
------------------
PyInstaller 的静态分析**只看顶格 import**。写在函数里的
`from . import gaps` 它完全扫不到 —— 结果是：开发机上（源码目录里）
怎么点都正常，打包后那个功能静默消失或 500，且不提示原因。

1.2.0 的 sheet.py、1.2.1 的 sync_server 都踩过这个坑，
每次都是「客户拿到成品才发现」。靠人记不可靠，让机器每轮扫一遍。

检查项
------
1. server/ 下每个被 `from . import X` / `from .X import` 引用的模块，
   是否出现在 spec 的 hiddenimports 或 datas 里
2. spec 里列的 hiddenimports 是否都真实存在（拼错的模块名不会报错，
   只会被 PyInstaller 静默忽略）
3. 函数内导入（缩进的 import）单独列表 —— 这是风险最高的一类
4. requirements.txt 覆盖了所有第三方 import

跑法：
    python desktop/tools/check_pack_spec.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
SPEC = ROOT / "desktop" / "JerryFreeAlbum.spec"

_fails: list[str] = []
_warns: list[str] = []


def fail(msg: str) -> None:
    _fails.append(msg)
    print("  FAIL " + msg)


def warn(msg: str) -> None:
    _warns.append(msg)
    print("  WARN " + msg)


def ok(msg: str) -> None:
    print("  OK   " + msg)


def _src_files() -> list[Path]:
    """server/ 下的业务模块（排除测试与 __init__）。"""
    return sorted(p for p in SERVER.glob("*.py")
                  if not p.name.startswith("test_")
                  and p.name != "__init__.py")


#: 模块级（顶格）导入。两个分支：
#:   `from . import x`   → 捕获 x
#:   `from .x import y`  → 捕获 x
#:   `import x`          → 捕获 x
#:
#: 注意 `from .x import y` 的 y 是**符号名不是模块名**。第一版两边写成一个
#: 正则的同一组，结果把 `from .unpack import UnpackError` 里的 UnpackError
#: 当成了模块，unpack 反而漏报 —— 对账脚本自己漏报，比没有更糟。
_RE_TOP = re.compile(
    r"^from \. import (\w+)|^from \.(\w+) import|^import (\w+)", re.M)
_RE_LAZY = re.compile(
    r"^\s+from \. import (\w+)|^\s+from \.(\w+) import", re.M)


def collect_imports() -> tuple[set[str], set[str]]:
    """
    返回 (顶格导入的 server 模块集合, 函数内导入的 server 模块集合)。
    """
    top: set[str] = set()
    lazy: set[str] = set()

    for p in _src_files():
        text = p.read_text(encoding="utf-8", errors="replace")

        # 先剔除注释行，避免把 `# from . import x` 当成真导入
        lines = [ln for ln in text.splitlines()
                 if not ln.lstrip().startswith("#")]
        body = "\n".join(lines)

        for m in _RE_TOP.finditer(body):
            name = next((g for g in m.groups() if g), None)
            if name and (SERVER / f"{name}.py").is_file():
                top.add(name)

        for m in _RE_LAZY.finditer(body):
            name = next((g for g in m.groups() if g), None)
            if name and (SERVER / f"{name}.py").is_file():
                lazy.add(name)

    # 函数内导入里也可能有顶格的同名，去掉
    lazy -= top
    return top, lazy


def spec_modules() -> tuple[set[str], set[str]]:
    """spec 里声明的 server 模块名，分 hiddenimports 与 datas。"""
    text = SPEC.read_text(encoding="utf-8")
    hidden = set(re.findall(r'"(server\.\w+)"', text))
    hidden = {h.split(".", 1)[1] for h in hidden}
    # datas 里出现的是目录/文件路径，用 server/assets 这种
    datas = set(re.findall(r'"server/(\w+)"', text))
    return hidden, datas


def third_party_imports() -> set[str]:
    """
    第三方顶层包名。只取 `import x` / `from x import` 里不是相对导入的。

    白名单：标准库由 PyInstaller 自己处理，不用管。
    """
    stdlib = set(sys.stdlib_module_names)
    local = {p.stem for p in _src_files()} | {"server", "__future__"}
    pkgs: set[str] = set()

    for p in _src_files():
        text = p.read_text(encoding="utf-8", errors="replace")
        for ln in text.splitlines():
            s = ln.strip()
            if s.startswith("#"):
                continue
            m = re.match(r"^(?:import|from)\s+([A-Za-z_]\w*)", s)
            if not m:
                continue
            name = m.group(1)
            if name in stdlib or name in local or name == "server":
                continue
            pkgs.add(name)
    return pkgs


def requirements_pkgs() -> set[str]:
    text = (SERVER / "requirements.txt").read_text(encoding="utf-8")
    names = set()
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        # uvicorn[standard]>=0.27 → uvicorn
        n = re.split(r"[<>=!\[\s]", ln, maxsplit=1)[0].strip().lower()
        if n:
            names.add(n.replace("-", "_"))
    return names


#: 第三方包名 → import 名不一致的映射（requirements 里写的是发行名）
_DIST_TO_IMPORT = {
    "pillow": "pil",
    "python_multipart": "multipart",
    "beautifulsoup4": "bs4",
    "pywebview": "webview",
    "pyinstaller": "pyinstaller",
}


def main() -> int:
    if not SPEC.is_file():
        print(f"找不到 spec：{SPEC}")
        return 1

    print("spec:", SPEC.relative_to(ROOT))
    print()

    top, lazy = collect_imports()
    hidden, datas = spec_modules()

    print("=== 1. 模块级导入是否都在 spec 里 ===")
    # 有顶格导入的模块，PyInstaller 自己能扫到；漏了也不算错，
    # 但显式列出更稳（本项目一直这么写）。
    missing_top = sorted(top - hidden - datas)
    if missing_top:
        warn("顶格导入但未在 spec 显式列出（能被自动发现，仅为提示）："
             + ", ".join(missing_top))
    else:
        ok(f"顶格导入 {len(top)} 个模块，全部已列出")

    print()
    print("=== 2. 函数内导入是否都在 spec 里（最高风险）===")
    if not lazy:
        ok("没有函数内导入的 server 模块")
    else:
        missing_lazy = sorted(lazy - hidden - datas)
        if missing_lazy:
            for m in missing_lazy:
                fail(f"函数内导入但 spec 缺：server.{m}"
                     " —— 打包后该功能会静默失效")
        else:
            ok(f"函数内导入 {len(lazy)} 个模块，全部已声明："
               + ", ".join(sorted(lazy)))

    print()
    print("=== 3. spec 里列的模块是否真实存在 ===")
    bogus = sorted(h for h in hidden
                   if not (SERVER / f"{h}.py").is_file()
                   and not (ROOT / h.replace(".", "/")).exists())
    if bogus:
        for b in bogus:
            fail(f"spec 声明了不存在的模块：server.{b}")
    else:
        ok(f"spec 声明的 {len(hidden)} 个 server 模块都存在")

    print()
    print("=== 4. 第三方依赖是否都在 requirements.txt ===")
    tp = third_party_imports()
    req = requirements_pkgs()
    # import 名 → 发行名的反向查
    req_as_import = set()
    for r in req:
        req_as_import.add(r)
        for dist, imp in _DIST_TO_IMPORT.items():
            if dist == r:
                req_as_import.add(imp)
    uncovered = sorted(x for x in tp
                       if x.lower() not in req_as_import
                       and x.lower().replace("_", "") not in
                       {r.replace("_", "") for r in req_as_import})
    # 这些是 PyInstaller / pywebview 的运行时依赖，由 build.ps1 单独装，
    # 不进 requirements.txt（否则服务器端部署也会装上桌面壳）
    desktop_only = {"webview", "pyinstaller", "clr_loader", "pythonnet"}
    # fastapi 的直接依赖，装 fastapi 时一定带上，不必在 requirements 重复写。
    # 写进去反而容易和 fastapi 锁的版本打架。
    transitive = {"pydantic", "starlette", "anyio", "typing_extensions",
                  "annotated_types", "click", "h11"}
    real = [x for x in uncovered if x not in desktop_only and x not in transitive]
    if real:
        for x in real:
            warn(f"第三方 import 未在 requirements.txt：{x}")
    else:
        ok(f"第三方依赖 {len(tp)} 个，requirements.txt 已覆盖"
           f"（桌面专用 {sorted(tp & desktop_only)} 由 build.ps1 装，"
           f"传递依赖 {sorted(tp & transitive)} 由 fastapi 带入）")

    print()
    if _fails:
        print(f"FAILED {len(_fails)} 项")
        return 1
    print(f"通过（{len(_warns)} 条提示）" if _warns else "全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
