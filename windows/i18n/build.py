"""
把 i18n/ 下的源数据编译成 prototype/i18n.js。

为什么要有这个脚本
------------------
语言包是数据，不是代码。手改一两万行生成的 JS 迟早会漏一种语言、
或者某条 key 只翻了三门 —— 那类问题在界面上表现为「切到俄语还有一句中文」，
极难靠肉眼巡检发现。所以：

    i18n/base.json      键式词典（手机端在用）+ 产品参数术语
    i18n/ui.json        桌面端「中文原文 → 译文」词典
    i18n/patterns.json  带数字的动态文案模板
        ↓  python i18n/build.py
    prototype/i18n.js   两端共用的运行时数据

生成前会做覆盖率检查：任何一种语言少了任何一条 key 都会报出来并退出非零，
不会产出一个「看起来没事」的半成品。

用法：
    python i18n/build.py            # 编译 + 校验
    python i18n/build.py --check    # 只校验，不写文件（CI / 提交前）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent / "prototype" / "i18n.js"

HEADER = """/* 自动生成，请勿手工编辑。
   源文件：i18n/base.json、i18n/ui.json、i18n/patterns.json
   重新生成：python i18n/build.py
   两端共用同一套数据，保证 PC 与手机显示一致。 */
"""


def _load(name: str) -> dict:
    p = ROOT / name
    if not p.is_file():
        sys.exit(f"缺少源文件: {p}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        sys.exit(f"{name} 不是合法 JSON: {e}")


def _strip_comments(d: dict) -> dict:
    """去掉 _comment 之类的说明键，它们不该进产物。"""
    return {k: v for k, v in d.items() if not k.startswith("_")}


def check(base: dict, ui: dict, patterns: dict) -> list[str]:
    """
    返回问题清单。空清单 = 可以编译。

    检查三件事，都是「生成完看着正常、上线才炸」的类型：
      1. 每种语言在 strings 里要有全部 key —— 缺了会回退中文，用户以为没翻译
      2. ui 词典的译文不能为空串/纯空白 —— 会出现一片空白按钮
      3. patterns 每条规则每种语言都要有模板 —— 阿拉伯语会突然冒出中文数字句
    """
    problems: list[str] = []
    langs = base["langs"]

    src = base["strings"][base["default"]]
    for lang in langs:
        table = base["strings"].get(lang)
        if table is None:
            problems.append(f"strings 缺少语言 {lang}")
            continue
        missing = [k for k in src if k not in table]
        if missing:
            problems.append(f"strings[{lang}] 缺 {len(missing)} 条: {missing[:5]}")

    src_terms = base["terms"][base["default"]]
    for lang in langs:
        table = base["terms"].get(lang) or {}
        missing = [k for k in src_terms if k not in table]
        if missing:
            problems.append(f"terms[{lang}] 缺 {len(missing)} 条: {missing[:5]}")

    for lang, table in ui.items():
        if lang == base["default"]:
            continue
        if lang not in langs:
            problems.append(f"ui 里有未知语言 {lang}")
            continue
        blank = [k for k, v in table.items() if not str(v).strip()]
        if blank:
            problems.append(f"ui[{lang}] 有 {len(blank)} 条译文为空: {blank[:5]}")

    for i, rule in enumerate(patterns.get("rules", [])):
        for lang in langs:
            if lang == base["default"]:
                continue
            if not str(rule.get(lang, "")).strip():
                problems.append(f"patterns.rules 第 {i} 条缺 {lang}")

    for i, rule in enumerate(patterns.get("inline", [])):
        for lang in langs:
            if lang == base["default"]:
                continue
            if not str(rule.get(lang, "")).strip():
                problems.append(f"patterns.inline 第 {i} 条缺 {lang}")

    return problems


def coverage(ui: dict) -> str:
    """各语言的词条数，编译时打一行，防止某次改动悄悄少翻一半。"""
    parts = [f"{lang}={len(t)}" for lang, t in ui.items() if lang != "zh-Hans"]
    return " ".join(parts)


def build(check_only: bool = False) -> int:
    base = _load("base.json")
    ui = _strip_comments(_load("ui.json"))
    patterns = _strip_comments(_load("patterns.json"))

    problems = check(base, ui, patterns)
    if problems:
        print("语言包校验未通过：", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1

    data = {
        "version": 2,
        "langs": base["langs"],
        "rtl": base["rtl"],
        "names": base["names"],
        "englishNames": base["englishNames"],
        "default": base["default"],
        "strings": base["strings"],
        "terms": base["terms"],
        "ui": ui,
        "patterns": patterns.get("rules", []),
        "inline": patterns.get("inline", []),
    }

    payload = HEADER + "window.I18N_DATA = " + json.dumps(
        data, ensure_ascii=False, indent=1, sort_keys=False) + ";\n"

    print(f"ui 词条: {coverage(ui)}")
    print(f"输出体量: {len(payload) / 1024:.1f} KB")

    if check_only:
        print("仅校验，未写文件")
        return 0

    OUT.write_text(payload, encoding="utf-8")
    print(f"已生成 {OUT.relative_to(ROOT.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(build("--check" in sys.argv))
