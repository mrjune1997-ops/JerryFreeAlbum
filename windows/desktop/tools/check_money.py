"""
前后端金额公式对拍。

为什么需要这个脚本
------------------
金额的权威实现在 server/selection_money.py，但前端的步进器不能每按一次
「＋」都等一次往返（那样步进器会变卡顿器），所以 prototype/index.html 里
有一份同构的 JS 实现。两份实现在一起，就有「改了一边忘了另一边」的风险 ——
而这正好是这个项目已经踩过的坑（price_engine 时代列表页和详情页各算一遍）。

这个脚本把同一批用例同时喂给 Python 与 JS，逐个字段比对。任何一边改了
取整位置、夹取范围或运算次序，这里都会立刻报出来。

怎么跑
------
    python desktop/tools/check_money.py

它不需要起服务、不需要数据库：JS 部分用 node 直接求值，Python 部分是纯函数。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from server import selection_money as M  # noqa: E402

INDEX = ROOT / "prototype" / "index.html"

#: 要比对的字段。qty_total 只是件数，一并比是为了顺手发现漏加的行。
FIELDS = [
    "qty_total", "gross_cents", "line_discount_cents", "subtotal_cents",
    "order_discount_cents", "discount_capped", "after_discount_cents",
    "freight_cents", "taxable_cents", "tax_percent", "tax_cents",
    "tax_included", "total_cents", "deposit_percent", "deposit_cents",
    "balance_cents",
]

#: 分期是数组，不能按标量比。整单里只对「期数」与「第一期金额」做粗检，
#: 逐期精确比对交给 INST_CASES（见下方）。
INST_FIELDS = ["deposit_percent", "deposit_cents"]

#: 用例。刻意覆盖取整边界（.5 上下）、夹取边界（0 / 100 / 超限）、
#: 以及「减免大于小计」这种会把总价压到 0 的情形。
CASES = [
    {"name":"每件减免与税费分期", "items":[{"unit_price_cents":12345,"qty":7,"unit_reduction_cents":345}], "opt":{"tax_percent":13,"freight_cents":500,"deposit_percent":30}},
    {"name":"每件全额减免", "items":[{"unit_price_cents":12345,"qty":7,"unit_reduction_cents":12345}], "opt":{}},
    {
        "name": "空单",
        "items": [],
        "opt": {},
    },
    {
        "name": "素单",
        "items": [{"unit_price_cents": 20000, "qty": 1}],
        "opt": {},
    },
    {
        "name": "行折扣取整边界",
        "items": [{"unit_price_cents": 5174, "qty": 3, "discount_percent": 10}],
        "opt": {},
    },
    {
        "name": "行折扣 33.3%",
        "items": [{"unit_price_cents": 19999, "qty": 7, "discount_percent": 33.3}],
        "opt": {},
    },
    {
        "name": "折扣 100% 归零",
        "items": [{"unit_price_cents": 9999, "qty": 2, "discount_percent": 100}],
        "opt": {},
    },
    {
        "name": "折扣越界夹取",
        "items": [{"unit_price_cents": 5000, "qty": 1, "discount_percent": 250}],
        "opt": {},
    },
    {
        "name": "多行混合折扣",
        "items": [
            {"unit_price_cents": 5174, "qty": 3, "discount_percent": 10},
            {"unit_price_cents": 19999, "qty": 7, "discount_percent": 33.3},
            {"unit_price_cents": 30000, "qty": 1},
        ],
        "opt": {"discount_cents": 2500, "freight_cents": 3200, "tax_percent": 6.5},
    },
    {
        "name": "减免超小计被截",
        "items": [{"unit_price_cents": 1700, "qty": 2}],
        "opt": {"discount_cents": 500000},
    },
    {
        "name": "含税报价",
        "items": [{"unit_price_cents": 10000, "qty": 5}],
        "opt": {"tax_percent": 13, "tax_included": True},
    },
    {
        "name": "运费计税 + 定金 30%",
        "items": [{"unit_price_cents": 10000, "qty": 2}],
        "opt": {"freight_cents": 3000, "tax_percent": 6, "deposit_percent": 30},
    },
    {
        "name": "定金 33.3% 取整",
        "items": [{"unit_price_cents": 12345, "qty": 3}],
        "opt": {"deposit_percent": 33.3},
    },
    {
        "name": "定金 100%",
        "items": [{"unit_price_cents": 999, "qty": 1}],
        "opt": {"deposit_percent": 100},
    },
    {
        "name": "全套参数",
        "items": [
            {"unit_price_cents": 5174, "qty": 3, "discount_percent": 10},
            {"unit_price_cents": 19999, "qty": 7, "discount_percent": 33.3},
        ],
        "opt": {"discount_cents": 500, "freight_cents": 1200,
                "tax_percent": 6.5, "deposit_percent": 30},
    },
    {
        "name": "税 100%",
        "items": [{"unit_price_cents": 1000, "qty": 1}],
        "opt": {"tax_percent": 100},
    },
    # ---- 分期：守恒是硬要求，取整边界全在这里 ----
    {
        "name": "三期 33.3/33.3/33.4",
        "items": [{"unit_price_cents": 10000, "qty": 1}],
        "opt": {"installments": [{"label": "定金", "percent": 33.3},
                                 {"label": "发货前", "percent": 33.3},
                                 {"label": "到港后", "percent": 33.4}]},
    },
    {
        "name": "三期 999 分（最刁钻的取整）",
        "items": [{"unit_price_cents": 999, "qty": 1}],
        "opt": {"installments": [{"label": "a", "percent": 33.33},
                                 {"label": "b", "percent": 33.33},
                                 {"label": "c", "percent": 33.34}]},
    },
    {
        "name": "两期 + 余额行",
        "items": [{"unit_price_cents": 20000, "qty": 1}],
        "opt": {"installments": [{"label": "定金", "percent": 30},
                                 {"label": "发货前", "percent": 40}]},
    },
    {
        "name": "分期比例超 100 夹取",
        "items": [{"unit_price_cents": 10000, "qty": 1}],
        "opt": {"installments": [{"label": "a", "percent": 60},
                                 {"label": "b", "percent": 60}]},
    },
    {
        "name": "分期带零值期",
        "items": [{"unit_price_cents": 10000, "qty": 1}],
        "opt": {"installments": [{"label": "a", "percent": 50},
                                 {"label": "b", "percent": 0},
                                 {"label": "c", "percent": 50}]},
    },
    {
        "name": "分期叠加折扣运费税",
        "items": [{"unit_price_cents": 5174, "qty": 3, "discount_percent": 10}],
        "opt": {"freight_cents": 1200, "tax_percent": 6,
                "installments": [{"label": "定金", "percent": 30},
                                 {"label": "尾款", "percent": 70}]},
    },
    {
        "name": "四期不等分",
        "items": [{"unit_price_cents": 12345, "qty": 2}],
        "opt": {"installments": [{"label": "1", "percent": 10},
                                 {"label": "2", "percent": 20},
                                 {"label": "3", "percent": 30},
                                 {"label": "4", "percent": 40}]},
    },
]

#: 单独比 line_unit_cents：它在整单里只以乘积形式出现，
#: 取整差一分有可能被数量或后续运算抵消，需要单独对。
UNIT_CASES = [(5174,10),(5174,0),(1,50),(3,50),(999,33.3),
              (19999, 7), (12345, 12.5), (100, 100), (0, 50), (7, 99)]

#: 单独比分期：整单字段里只看得到 deposit_cents（= 第一期），
#: 中间几期算错在上面体现不出来。这里逐期对拍并验守恒。
INST_CASES = [
    (10000, [33.3, 33.3, 33.4]),
    (999, [33.33, 33.33, 33.34]),
    (100, [33.3, 33.3, 33.4]),
    (12345, [10, 20, 30, 40]),
    (7, [20, 30]),
    (1, [50, 50]),
    (10000, [60, 60]),
    (10000, [50, 0, 50]),
    (100000, [25, 25, 25, 25]),
]


def _extract_js() -> str:
    """
    从 index.html 里抠出金额相关的那几个函数原文。

    直接读源码而不是重新实现：这里要验的就是「页面里跑的那份」，
    另写一份 JS 来对拍等于自己跟自己比。
    """
    src = INDEX.read_text(encoding="utf-8")
    #: 函数之间用到的顶层常量也要一并抠出来，否则在 node 里是 ReferenceError。
    #: 只认单行 `var X = ...;` 这种写法 —— 多行赋值说明它本身是个需要被
    #: 对拍的对象，不该在这里被当成常量悄悄带过去。
    consts: list[str] = []
    for cname in ("INST_MAX",):
        m = re.search(rf"^var {cname} = ([^\n;]+);", src, re.M)
        if m:
            consts.append(m.group(0))

    names = ["clampPct", "lineUnitCents", "lineSubtotalCents", "yuanToCents",
             "installments", "orderTotals"]
    chunks: list[str] = []
    for name in names:
        m = re.search(rf"^function {name}\([^)]*\)\{{", src, re.M)
        if not m:
            raise SystemExit(f"在 index.html 里找不到 function {name}(")
        i = m.start()
        depth = 0
        j = src.index("{", i)
        while j < len(src):
            if src[j] == "{":
                depth += 1
            elif src[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        chunks.append(src[i:j + 1])
    return "\n\n".join(consts + chunks)


def _run_js(js: str, payload: dict) -> dict:
    node = shutil.which("node")
    if not node:
        raise SystemExit(
            "需要 node 才能跑这个对拍脚本（JS 侧要在真引擎里求值）。\n"
            "装了 Node.js 之后重试；纯 python 环境可跳过，"
            "但那样 UI 的即时预览就没被验证过。")
    script = js + "\n" + f"""
const payload = {json.dumps(payload, ensure_ascii=False)};
const out = {{totals: [], units: [], insts: []}};
for (const c of payload.cases) out.totals.push(orderTotals(c.items, c.opt));
for (const [p, pct] of payload.units) out.units.push(lineUnitCents(p, pct));
for (const [total, pcts] of payload.insts) out.insts.push(installments(total, pcts));
process.stdout.write(JSON.stringify(out));
"""
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "probe.js"
        f.write_text(script, encoding="utf-8")
        res = subprocess.run([node, str(f)], capture_output=True, text=True,
                             encoding="utf-8")
    if res.returncode != 0:
        raise SystemExit("node 执行失败：\n" + res.stderr)
    return json.loads(res.stdout)


def main() -> int:
    js = _extract_js()
    payload = {"cases": [{"items": c["items"], "opt": c["opt"]} for c in CASES],
               "units": UNIT_CASES,
               "insts": INST_CASES}
    got = _run_js(js, payload)

    fails: list[str] = []

    # ---- 单行 ----
    for (price, pct), js_val in zip(UNIT_CASES, got["units"]):
        py_val = M.line_unit_cents(price, pct)
        if py_val != js_val:
            fails.append(f"line_unit_cents({price}, {pct}): py={py_val} js={js_val}")

    # ---- 整单 ----
    for case, js_t in zip(CASES, got["totals"]):
        # 用例里的键名与前端 opt 完全一致（installments 是 [{label,percent}]），
        # Python 侧同名接收，两边传的是同一份数据结构。
        py_t = M.order_totals(case["items"], **case["opt"])
        for f in FIELDS:
            a, b = py_t.get(f), js_t.get(f)
            if f in ("tax_percent", "deposit_percent"):
                # 浮点从 JS 回来会有 6.5 → 6.5 / 33.3 → 33.3 这种，按 1e-9 比
                if abs(float(a) - float(b)) > 1e-9:
                    fails.append(f"[{case['name']}] {f}: py={a} js={b}")
            elif bool(a) != bool(b) if isinstance(a, bool) else a != b:
                fails.append(f"[{case['name']}] {f}: py={a} js={b}")

    # ---- 分期 ----
    # 逐期对拍 + 守恒。守恒要在**两边各自**验：JS 少一期或取整位置不同，
    # 光看某一期的金额是看不出来的，必须加总才暴露。
    for (total, pcts), js_rows in zip(INST_CASES, got["insts"]):
        py_rows = M.installments(total, pcts)["rows"]
        if len(py_rows) != len(js_rows):
            fails.append(f"installments({total}, {pcts}): "
                         f"期数 py={len(py_rows)} js={len(js_rows)}")
            continue
        for py_r, js_r in zip(py_rows, js_rows):
            for f in ("label", "percent", "cents"):
                a, b = py_r.get(f), js_r.get(f)
                if f == "percent":
                    if abs(float(a) - float(b)) > 1e-9:
                        fails.append(f"installments({total}, {pcts}) 第"
                                     f"{py_r['index']}期 {f}: py={a} js={b}")
                elif a != b:
                    fails.append(f"installments({total}, {pcts}) 第"
                                 f"{py_r['index']}期 {f}: py={a} js={b}")
        if sum(r["cents"] for r in py_rows) != total:
            fails.append(f"installments({total}, {pcts}): Python 侧不守恒 "
                         f"Σ={sum(r['cents'] for r in py_rows)}")
        if sum(r["cents"] for r in js_rows) != total:
            fails.append(f"installments({total}, {pcts}): JS 侧不守恒 "
                         f"Σ={sum(r['cents'] for r in js_rows)}")

    if fails:
        print(f"对拍失败 {len(fails)} 处（python 与 index.html 的公式不一致）：")
        for x in fails:
            print("  ✗", x)
        return 1

    print(f"对拍通过：{len(CASES)} 个整单用例 × {len(FIELDS)} 个字段，"
          f"{len(UNIT_CASES)} 个单价用例，{len(INST_CASES)} 个分期用例（含守恒）")
    print(f"  python: server/selection_money.py")
    print(f"  js    : prototype/index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())