"""构建辅助：把版本号写进 version_info.txt。

PowerShell 的正则替换遇到多行 UTF-16 文件容易出错，
用 Python 做这件事确定性更高，也更方便读。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


def apply(path: Path, version: str) -> None:
    parts = [int(x) for x in version.split(".")]
    while len(parts) < 4:
        parts.append(0)
    quad = tuple(parts[:4])
    quad_s = ",".join(str(x) for x in quad)

    text = path.read_text(encoding="utf-8")
    text = re.sub(r"filevers=\([^)]*\)", f"filevers=({quad_s})", text)
    text = re.sub(r"prodvers=\([^)]*\)", f"prodvers=({quad_s})", text)
    text = re.sub(r"StringStruct\('FileVersion',\s*'[^']*'\)",
                  f"StringStruct('FileVersion', '{version}')", text)
    text = re.sub(r"StringStruct\('ProductVersion',\s*'[^']*'\)",
                  f"StringStruct('ProductVersion', '{version}')", text)
    path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from server.version import __version__
    ver = sys.argv[1] if len(sys.argv) > 1 else __version__
    p = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("desktop/version_info.txt")
    apply(p, ver)
    print(f"版本号已写入 {p}: {ver}")
