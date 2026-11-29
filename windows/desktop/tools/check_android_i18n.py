"""核对 Android 端「代码用到的语言键」与 `assets/i18n.json` 是否齐平。

为什么需要这个脚本
------------------
桌面端有 `test_i18n.py` 兜底（按中文原文匹配，漏词会红）。Android 端是
**按 key 取**，取不到时 `Strings` 会回落成 key 本身 ——
界面不报错、只是显示 `sel.bd_title` 这样的裸键。这种问题在单测里看不见，
在截图里也会被当成「占位文案」放过，只有逐键比对能抓。

反过来也要查：JSON 里有、代码里没人用的键。留着不致命，
但会让人以为某个功能已经接上了。

跑法：
    python desktop/tools/check_android_i18n.py
退出码非 0 表示有问题。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]      # windows/
# 仓库里安卓端目录名为 android；早期工作区拼成了 andriod，两种都认。
APP = next(p for p in (ROOT.parent / "android", ROOT.parent / "andriod") if p.is_dir())
KOTLIN = APP / "app/src/main/java"
JSON_PATH = APP / "app/src/main/assets/i18n.json"

# 形如 strings["a.b"] / strings["a.b"] / strings.get(...) 之外的常量键
USE_RE = re.compile(r'strings\[\s*"([a-zA-Z0-9_.]+)"\s*\]')
# formatNamed("a.b", ...)
FMT_RE = re.compile(r'formatNamed\(\s*"([a-zA-Z0-9_.]+)"')
# 代码里以字符串常量直接抛出的错误码，也走同一张表。
# 命名空间必须写全：`album.` 会误命中 Room 的数据库文件名 "album.db"。
ERR_RE = re.compile(
    r'"((?:error|sel|pair|nav|albums|action|sync|detail|grid|compare)\.[a-zA-Z0-9_.]+)"')


def main() -> int:
    data = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    langs = data["langs"]
    table = data["strings"]

    used: set[str] = set()
    for f in KOTLIN.rglob("*.kt"):
        src = f.read_text(encoding="utf-8", errors="replace")
        used.update(USE_RE.findall(src))
        used.update(FMT_RE.findall(src))
        used.update(ERR_RE.findall(src))

    # 键必须六个语言齐全，缺一个就会在切到该语言时露裸键
    bad: list[str] = []
    for lang in langs:
        have = set(table.get(lang, {}))
        missing = sorted(used - have)
        if missing:
            print(f"[{lang}] 缺 {len(missing)} 个键：")
            for k in missing:
                print("   ", k)
            bad.append(lang)

    for lang in langs:
        n = len(table.get(lang, {}))
        print(f"{lang}: {n} 条")

    unused = sorted(set(table[langs[0]]) - used)
    print(f"\n代码引用 {len(used)} 个键；未引用 {len(unused)} 个"
          "（历史上留给桌面端/后续功能的，不致命）")
    if unused:
        print("   " + ", ".join(unused[:40]) + (" …" if len(unused) > 40 else ""))

    # 各语言条数必须一致：多一条少一条都说明某次编辑只改了一种语言
    counts = {lang: len(table.get(lang, {})) for lang in langs}
    if len(set(counts.values())) != 1:
        print("\n各语言条数不一致：", counts)
        bad.append("counts")

    if bad:
        print("\n失败。")
        return 1
    print("\n通过：六语言覆盖代码用到的全部键。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
