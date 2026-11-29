"""构建辅助：抽取 prototype/index.html 内联脚本做语法检查。

单独成文件的原因：把这段 Python 内联在 build.ps1 里，
PowerShell 5.1 对引号与 $ 的处理会把它拆碎，报一堆莫名其妙的语法错误。
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def extract_js(html: Path, out: Path) -> int:
    src = html.read_text(encoding="utf-8")
    blocks = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", src, re.S)
    out.write_text("\n".join(blocks), encoding="utf-8")
    return len(blocks)


def main() -> int:
    html = ROOT / "prototype" / "index.html"
    if not html.is_file():
        print(f"缺少 {html}", file=sys.stderr)
        return 1

    # 中间产物写进 build/，不要落在工程根目录：
    # 每次打包都在根目录留一个 170KB 的 _js_check.mjs，久了分不清哪些是源码。
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "_js_check.mjs"
    out.parent.mkdir(parents=True, exist_ok=True)
    n = extract_js(html, out)
    print(f"抽取 {n} 段内联脚本 → {out}")

    # node 不存在时跳过，不让构建卡在工具缺失上
    import shutil
    if not shutil.which("node"):
        print("未安装 node，跳过语法检查")
        return 0

    r = subprocess.run(["node", "--check", str(out)], capture_output=True, text=True)
    if r.returncode != 0:
        print("前端脚本语法错误：", file=sys.stderr)
        print(r.stderr, file=sys.stderr)
        return 2
    print("前端脚本语法通过")

    # 外链脚本单独查：它们不经过上面的抽取，语法错了页面只会静默少一块功能
    # （语言包坏了的表现就是「切语言没反应」，控制台都不一定报错）。
    for name in ("i18n.js", "i18n-runtime.js", "features140.js", "comparison.js", "pi141.js", "customers.js", "feedback.js"):
        f = ROOT / "prototype" / name
        if not f.is_file():
            print(f"缺少 {f}", file=sys.stderr)
            return 1
        rr = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        if rr.returncode != 0:
            print(f"{name} 语法错误：", file=sys.stderr)
            print(rr.stderr, file=sys.stderr)
            return 2
        print(f"{name} 语法通过")

    return 0


if __name__ == "__main__":
    sys.exit(main())
