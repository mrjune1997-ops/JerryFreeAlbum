from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def edit(name, pairs, encoding="utf-8"):
    p = ROOT / name
    s = p.read_text(encoding=encoding)
    for old, new in pairs:
        if old not in s:
            raise ValueError(f"Missing in {name}: {old[:100]}")
        s = s.replace(old, new)
    p.write_text(s, encoding=encoding)


edit("prototype/index.html", [
    ("[['profPayTerms','pay_terms']", "[['profAddress','address'], ['profPayTerms','pay_terms']"),
    ("toast('出表币种已改为 ' + v + '，金额数字未换算');", "toast('清单金额已换算为 ' + v);"),
    ("/* 出表币种。只改单子的 currency 字段，不动任何单价数字 ——\n   换算整本画册的价格是册级动作（走改币种弹窗那三条路），\n   在一张单子上做换算会立刻和册子里的价格对不上。 */", "/* 出表币种由 pi141.js 接管：统一换算金额并固定汇率快照。 */"),
])
edit("prototype/features140.js", [
    ("field(BASE_CUR+' 单价',input('fNegotiated'", "field(((SEL.data&&SEL.data.currency)||BASE_CUR)+' 单价',input('fNegotiated'"),
])
edit("desktop/build.ps1", [
    ('Copy-Item "prototype\\comparison.js"', 'Copy-Item "prototype\\pi141.js" "$OutputRoot\\JerryFreeAlbum\\prototype\\" -Force\nCopy-Item "prototype\\comparison.js"'),
    ('& $PY "i18n\\build.py"', '& $PY "tools\\build_export_i18n.py"\nif ($LASTEXITCODE -ne 0) { throw "Export vocabulary compilation failed" }\n& $PY "i18n\\build.py"'),
], encoding="utf-8-sig")
edit("server/test_selection_money.py", [
    ('def test_currency_switch_keeps_cents(env):', 'def test_currency_switch_converts_cents(env):'),
    ('换币种只改符号，不改「分」数值 —— 换算属于册级动作，单子上不做。', '按本单汇率换算金额，不再只替换币种符号。'),
    ('patch(sid, currency="USD")', 'patch(sid, currency="USD", fx_rate=8)'),
    ('assert d["total_cents"] == before == 40000', 'assert before == 40000\n    assert d["total_cents"] == 5000'),
    ('6. 币种切换只改显示符号，不改「分」数值。', '6. 币种切换按汇率换算所有金额。'),
])
edit("server/test_sheet.py", [('db.update_selection(conn, env["sid"], currency="USD")', 'db.update_selection(conn, env["sid"], currency="USD", fx_rate=8)')])
edit("server/quote.py", [
    ('.hd .right{text-align:right;font-size:12px;color:#6e6e73;line-height:1.8;white-space:nowrap}', '.hd .right{text-align:right;font-size:12px;color:#6e6e73;line-height:1.8;white-space:normal;max-width:46%;overflow-wrap:anywhere}'),
    ('<h1>{_esc(order.get("title") or "选购单")}</h1>', '<h1>形式发票</h1><div class="sub">{_esc(order.get("title") or "选购单")}</div>'),
])
print("PI final integration patches applied")
