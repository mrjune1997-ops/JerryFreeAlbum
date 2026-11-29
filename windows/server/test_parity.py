"""
前后端换算一致性测试。

为什么需要
----------
前端 prototype/index.html 里的 project() 是给用户看预览的，
服务端 server/db.py 的 _migrate_amount() 才是真正落库的。
两边算法一旦漂移，用户看到的数字和实际存下的数字就会不一致，
而这种差异在界面上完全看不出来 —— 只能靠测试守住。

做法
----
从 index.html 里抽出含 project() 的脚本块，在 Node 里用最小 DOM mock 加载，
跑一批用例，把结果交给 Python 对比。
若环境没有 Node，测试自动跳过，不误报失败。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "prototype" / "index.html"
sys.path.insert(0, str(ROOT))

from server.db import _migrate_amount  # noqa: E402

NODE = shutil.which("node")

# 与快照一致的牌价，单位：人民币 / 100 外币
RATES = {
    "USD": 665.45,
    "EUR": 730.17,
    "JPY": 4.1659,
    "TWD": 19.41,
    "KRW": 0.4946,
    "GBP": 876.79,
}

CASES = [
    (32800, "CNY", "USD"),
    (128800, "CNY", "USD"),
    (5600, "CNY", "USD"),
    (100, "CNY", "USD"),
    (4929, "USD", "EUR"),
    (10000, "USD", "CNY"),
    (66545, "CNY", "USD"),
    (32800, "CNY", "TWD"),
    (37720, "CNY", "JPY"),
    (100000, "GBP", "JPY"),
    (12345, "EUR", "KRW"),
]

# ---- 最小 DOM mock，让前端脚本能在 Node 里加载 ----
DOM_MOCK = """
const __mkEl = () => {
  const cls = new Set();
  return {
    value:'', textContent:'', className:'', innerHTML:'', placeholder:'',
    disabled:false, dataset:{}, style:{ setProperty(){} },
    classList:{ add:c=>cls.add(c), remove:c=>cls.delete(c),
      contains:c=>cls.has(c),
      toggle:(c,f)=>{ const h = f===undefined ? !cls.has(c) : f;
        h ? cls.add(c) : cls.delete(c); return h; } },
    addEventListener(){}, appendChild(c){ return c; },
    querySelector(){ return null; }, querySelectorAll(){ return []; },
    getAttribute(){ return null; }, setAttribute(){}, focus(){}
  };
};
const els = {};
const document = {
  getElementById(id){ if(!els[id]) els[id]=__mkEl(); return els[id]; },
  createElement(){ return __mkEl(); },
  querySelector(){ return __mkEl(); },
  querySelectorAll(){ return []; },
  addEventListener(){},
  body: __mkEl(),
  documentElement:{ style:{ setProperty(){} } }
};
const window = {};
const navigator = { userAgent:'node' };
const location = { href:'' };
"""


def _extract_project_js() -> str:
    """
    抽出让 project() 能跑起来的最小前端代码。

    直接整块执行行不通：数据块末尾会调用 fxRender()，
    而渲染函数定义在别的块里、依赖大量 DOM。这里只截取到
    「变量声明结束、渲染开始之前」，即取 FX 初始化那一段。
    """
    src = HTML.read_text(encoding="utf-8")
    blocks = re.findall(r"<script[^>]*>(.*?)</script>", src, re.S)

    dep = None
    for b in blocks:
        if "var FX" in b and "function project(" not in b:
            dep = b
            break          # 取第一个：块 0 才是 FX_RAW / FX 数据层
    main = None
    for b in blocks:
        if "function project(" in b:
            main = b
            break

    if dep is None:
        raise AssertionError("index.html 里找不到 FX 数据层")
    if main is None:
        raise AssertionError("index.html 里找不到 project() 函数")

    # 数据块末尾会调用 fxRender()（定义在别的块里、依赖大量 DOM）。
    # 不去截断源码（容易切坏函数体），而是预先放一个空壳函数把它兜住。
    return "function fxRender(){};\n" + dep + "\n" + main


def _run_node(script: str) -> object:
    proc = subprocess.run([NODE, "-e", script],
                          capture_output=True, text=True, timeout=40)
    if proc.returncode != 0:
        raise AssertionError(f"Node 执行失败：\n{proc.stderr[:2500]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(NODE is None, reason="环境里没有 Node，跳过前后端一致性校验")
def test_frontend_and_backend_agree():
    js = _extract_project_js()

    script = (
        DOM_MOCK
        + "\n" + js + "\n"
        + "const RATES = " + json.dumps(RATES) + ";\n"
        + """
// 覆盖成与服务端完全相同的牌价。
// 注意必须整体赋值，不能用 push：数据块结尾会 FX.rows = FX_RAW.map(...)，
// 直接 push 会被后续初始化冲掉，导致用的还是文件里的旧快照。
FX.rows = Object.keys(RATES).map(code => {
  const row = { name: CUR_NAME[code] };
  ['cash_buy','note_buy','cash_sell','note_sell','mid'].forEach(f => row[f] = null);
  row.cash_buy = RATES[code];
  return row;
});
FX.ts = '2026-11-18 00:00:00';
const cases = """ + json.dumps(CASES) + """;
const out = cases.map(c => {
  const r = project(c[0], c[1], c[2]);
  return r.ok ? Math.round(r.value * 100) : null;
});
console.log(JSON.stringify(out));
"""
    )
    fe = _run_node(script)
    be = [
        _migrate_amount(c, f, t, "convert", RATES.get(f), RATES.get(t))
        for c, f, t in CASES
    ]

    mismatches = [
        f"  {c/100:.2f} {f}->{t}: 前端={a} 服务端={b}"
        for (c, f, t), a, b in zip(CASES, fe, be) if a != b
    ]
    assert not mismatches, (
        "前后端换算结果不一致（单位：分）：\n" + "\n".join(mismatches)
    )


@pytest.mark.skipif(NODE is None, reason="环境里没有 Node")
def test_frontend_rejects_missing_rate():
    """前端缺汇率时必须返回 ok=false，不能拿 0 当汇率算出天价。"""
    js = _extract_project_js()
    script = (
        DOM_MOCK
        + "\n" + js + "\n"
        + """
FX.rows = [];
FX.ts = '';
const r = project(32800, 'CNY', 'ZZZ');
console.log(JSON.stringify({ ok:r.ok, value:r.value }));
"""
    )
    out = _run_node(script)
    assert out["ok"] is False
    assert out["value"] is None


@pytest.mark.skipif(NODE is None, reason="环境里没有 Node")
def test_backend_rejects_missing_rate():
    """服务端缺汇率必须抛 MigrateError，不能静默算出错误金额。"""
    from server.db import MigrateError
    with pytest.raises(MigrateError):
        _migrate_amount(32800, "CNY", "USD", "convert", None, None)
