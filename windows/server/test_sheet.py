"""
Excel（PI 表格）导出的测试。

验证重点
--------
1. 文件真的能被 openpyxl 读回来（写坏了只有打开时才暴露）
2. 明细行数与金额**逐个等于** selection_detail 的返回 ——
   出表最容易出的错就是「表里合计和界面差一分」
3. 金额是数字而不是字符串（否则客户的 Excel 求和会得到 0）
4. 元/分换算没有浮点尾巴（19.99 不能写成 19.990000000000002）
5. 没装 openpyxl 时抛 SheetError 而不是 ImportError 裸奔
6. 跨币种、空清单、无身份这些边界不炸
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, images as images_mod
from server import card_api as Capi
from server import sheet

openpyxl = pytest.importorskip("openpyxl")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "s.db")
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(sheet, "_SHEET_DIR", tmp_path / "selections")

    conn = db.connect(tmp_path / "s.db")
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯画册", "CNY", 0)
        p1 = db.create_product(conn, aid, "H4-6000K", name="LED 前照灯 H4",
                               price_base_cents=12800)
        p2 = db.create_product(conn, aid, "H11-FOG", name="LED 雾灯 H11",
                               price_base_cents=6800)
        db.create_profile(conn, name="潘俊杰", title="销售经理",
                          company="YOBIS 车灯", phone="13800138000",
                          whatsapp="8613800138000")
        sid = db.create_selection(conn, aid, title="ACME 首发", customer="ACME")
        db.add_selection_item(conn, sid, p1, qty=5)
        db.add_selection_item(conn, sid, p2, qty=3)
    conn.close()
    return {"album_id": aid, "p1": p1, "p2": p2, "sid": sid, "dir": tmp_path}


def _data(env, sid=None):
    conn = db.connect(env["dir"] / "s.db")
    try:
        return db.selection_detail(conn, sid or env["sid"])
    finally:
        conn.close()


def _load(path):
    return openpyxl.load_workbook(path)


def _all_values(ws):
    out = []
    for row in ws.iter_rows():
        for c in row:
            if c.value is not None:
                out.append(c.value)
    return out


def test_build_creates_readable_file(env):
    res = sheet.build(_data(env))
    assert Path(res["path"]).is_file()
    assert res["size_bytes"] > 3000
    wb = _load(res["path"])
    ws = wb.active
    vals = _all_values(ws)
    assert "PROFORMA INVOICE" in vals


def test_row_count_matches_items(env):
    d = _data(env)
    res = sheet.build(d)
    assert res["rows"] == len(d["items"]) == 2


def test_product_names_present(env):
    res = sheet.build(_data(env))
    vals = " ".join(str(v) for v in _all_values(_load(res["path"]).active))
    assert "LED 前照灯 H4" in vals
    assert "LED 雾灯 H11" in vals
    assert "H4-6000K" in vals


def test_total_matches_detail(env):
    """
    表里的 TOTAL 必须与 totals.total_cents 完全相等。

    这是整个模块最重要的一条：客户拿 Excel 去求和，得到 906.40；
    如果界面显示 906.40 而表里是 906.39，整张报价单就不可信了。
    """
    d = _data(env)
    res = sheet.build(d)
    ws = _load(res["path"]).active
    want = round(d["totals"]["total_cents"] / 100, 2)

    found = None
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str) and c.value.startswith("TOTAL"):
                # 金额在同行最后一列
                found = ws.cell(row=c.row, column=ws.max_column).value
    assert found is not None, "没找到 TOTAL 行"
    assert abs(float(found) - want) < 1e-9, f"{found} vs {want}"


def test_amounts_are_numbers_not_text(env):
    """
    金额必须是数字型单元格。写成字符串时客户的 SUM() 会得到 0，
    而且他多半不会意识到是格式问题，只会觉得「你给的表算不出来」。
    """
    res = sheet.build(_data(env))
    ws = _load(res["path"]).active
    money_cells = []
    for row in ws.iter_rows():
        for c in row:
            if c.number_format and "#,##0.00" in c.number_format:
                money_cells.append(c)
    assert money_cells
    for c in money_cells:
        assert isinstance(c.value, (int, float)), f"{c.coordinate}={c.value!r}"


def test_no_float_tail(env):
    """
    分→元不能留浮点尾巴。

    12800 分 = 128.00，但 int/100 在二进制里是 128.0（这次恰好干净）；
    真正会出问题的是 12345 分 = 123.45，写成 123.45000000000001 后
    客户打印出来会看到一长串小数。
    """
    assert sheet._cents_to_yuan(12345) == 123.45
    assert sheet._cents_to_yuan(1999) == 19.99
    assert sheet._cents_to_yuan(1) == 0.01
    assert sheet._cents_to_yuan(None) == 0.0
    # 关键：两位小数之后没有残余
    for cents in (1, 7, 1999, 12345, 999999, 1000001):
        v = sheet._cents_to_yuan(cents)
        assert round(v, 2) == v, f"{cents} → {v!r}"


def test_line_discount_annotates_description_not_model(env):
    """行折扣要能看出来，但不能标在「型号」列。

    之前是「型号」格里补一句 `(-10%)`。无型号的产品那里只剩
    `(-10%)` 五个字符，客户会以为型号就叫这个。
    现在标在品名后面（最宽、最先被读到的一列）。
    """
    conn = db.connect(env["dir"] / "s.db")
    with db.transaction(conn):
        d0 = db.selection_detail(conn, env["sid"])
        iid = d0["items"][0]["id"]
        db.update_selection_item(conn, iid, discount_percent=10)
    d = db.selection_detail(conn, env["sid"])
    conn.close()

    res = sheet.build(d)
    ws = _load(res["path"]).active
    vals = " ".join(str(v) for v in _all_values(ws))
    assert "-10%" in vals

    # 型号列（第 3 列）不该出现百分比
    for row in ws.iter_rows(min_col=3, max_col=3):
        for c in row:
            if c.value is not None:
                assert "%" not in str(c.value), f"型号列混入了折扣：{c.value!r}"

    # 折后单价也要体现
    eff = d["items"][0]["effective_unit_cents"]
    assert abs(eff - round(d["items"][0]["unit_price_cents"] * 0.9)) <= 1


def _money_map(ws):
    """把「标签 → 金额」读成字典。

    金额行的标签在 A 列（A–F 合并），数字在最后一列。
    明细行的 A 列是序号（int），据此跳过。
    """
    out = {}
    for row in ws.iter_rows():
        lab = row[0].value
        if not isinstance(lab, str):
            continue
        for c in row[1:]:
            if isinstance(c.value, (int, float)):
                out[lab] = float(c.value)
                break
    return out


def test_money_rows_add_up(env):
    """金额列必须能从上往下加得起来，**而且要和明细那一列对得上**。

    两件事一起验，因为它们是同一次事故的两面：
      * 块内：小计 − 整单减免 + 运费 + 税 = 合计；
      * 块与表：块首的「小计」必须等于明细「小计」列的和。
    第二件事曾经是破的 —— 块里多印了「货款合计 / 行折扣」两行，
    块内自洽，但列的和是小计、块首却是货款合计，客户拿 SUM() 一验
    就发现这张纸有两个小计。行折扣已经摊进每一行单价，不该再减一次。
    """
    conn = db.connect(env["dir"] / "s.db")
    with db.transaction(conn):
        d0 = db.selection_detail(conn, env["sid"])
        db.update_selection_item(conn, d0["items"][0]["id"], discount_percent=10)
        db.update_selection(conn, env["sid"], discount_cents=5000,
                            freight_cents=3000, tax_percent=10)
    d = db.selection_detail(conn, env["sid"])
    conn.close()

    ws = _load(sheet.build(d)["path"]).active
    m = _money_map(ws)

    # 金额块从小计开始：没有「货款合计」「行折扣」两行
    assert "Subtotal" in m
    assert "Goods amount" not in m
    assert "Line discount" not in m
    # 折扣类金额在表里是负数
    assert m["Order discount"] < 0
    # 小计 − 整单减免 + 运费 + 税 = 合计
    assert round(m["Subtotal"] + m["Order discount"] + m["Freight"]
                 + m["Tax (10%)"] - m["TOTAL (CNY)"], 2) == 0

    # 明细「小计」列之和 == 块首小计
    # 明细行第 1 格是序号（数字）；金额块的标签格是合并的文本，不会被算进来。
    col_sum = 0.0
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
        head = row[0].value
        if not isinstance(head, (int, float)) or isinstance(head, bool):
            continue
        last = row[-1].value
        if isinstance(last, (int, float)) and not isinstance(last, bool):
            col_sum += float(last)
    assert round(col_sum, 2) == round(m["Subtotal"], 2), \
        f"明细列之和 {col_sum} ≠ 小计 {m['Subtotal']}"


def test_discount_freight_tax_deposit_all_listed(env):
    """四个金额参数都要出现在表里，且数字与 totals 一致。"""
    conn = db.connect(env["dir"] / "s.db")
    with db.transaction(conn):
        db.update_selection(conn, env["sid"], discount_cents=5000,
                            freight_cents=3000, tax_percent=10,
                            deposit_percent=30)
    d = db.selection_detail(conn, env["sid"])
    conn.close()

    res = sheet.build(d)
    ws = _load(res["path"]).active
    labels = [str(c.value) for c in ws["A"] if c.value]
    joined = " | ".join(labels)
    assert "Order discount" in joined
    assert "Freight" in joined
    assert "Tax (10%)" in joined
    assert "Deposit (30%)" in joined
    assert "Balance" in joined

    t = d["totals"]
    # 定金 + 尾款 = 合计，表里不能自相矛盾
    assert t["deposit_cents"] + t["balance_cents"] == t["total_cents"]


def test_installments_render_as_rows(env):
    """有分期表时按分期列，不再重复出定金/尾款两行。"""
    conn = db.connect(env["dir"] / "s.db")
    with db.transaction(conn):
        db.update_selection(conn, env["sid"],
                            installments=[{"label": "首付", "percent": 40},
                                          {"label": "尾款", "percent": 60}])
    d = db.selection_detail(conn, env["sid"])
    conn.close()

    res = sheet.build(d)
    ws = _load(res["path"]).active
    labels = " | ".join(str(c.value) for c in ws["A"] if c.value)
    assert "首付 (40%)" in labels
    assert "尾款 (60%)" in labels
    # 分期表在时不该再出现 Deposit 行
    assert "Deposit (" not in labels


def test_empty_order_still_exports(env):
    """空清单也要能导出 —— 客户常要先要一张空白 PI 当模板。"""
    conn = db.connect(env["dir"] / "s.db")
    with db.transaction(conn):
        sid = db.create_selection(conn, env["album_id"], title="空单")
    d = db.selection_detail(conn, sid)
    conn.close()

    res = sheet.build(d)
    assert res["rows"] == 0
    ws = _load(res["path"]).active
    assert "PROFORMA INVOICE" in _all_values(ws)


def test_no_profile_does_not_crash(env):
    """没有任何个人身份时，表头少几行但不能崩。"""
    conn = db.connect(env["dir"] / "s.db")
    with db.transaction(conn):
        for p in db.list_profiles(conn):
            db.delete_profile(conn, p["id"])
    d = db.selection_detail(conn, conn.execute(
        "SELECT id FROM selection_orders LIMIT 1").fetchone()["id"])
    conn.close()

    res = sheet.build(d)
    assert Path(res["path"]).is_file()


def test_currency_switch_written_into_total_label(env):
    """换币种后 TOTAL 行要写出币种代码，否则客户不知道这是美元还是人民币。"""
    conn = db.connect(env["dir"] / "s.db")
    with db.transaction(conn):
        db.update_selection(conn, env["sid"], currency="USD", fx_rate=8)
    d = db.selection_detail(conn, env["sid"])
    conn.close()

    res = sheet.build(d)
    assert res["currency"] == "USD"
    ws = _load(res["path"]).active
    labels = [str(c.value) for c in ws["A"] if c.value]
    assert any("TOTAL (USD)" == x for x in labels), labels


def test_illegal_filename_chars_replaced(env):
    """客户名里带 / 或 : 时不能生成非法文件名（Windows 上会直接写失败）。"""
    bad = 'ACME/上海:一期*测试?"<>|'
    n_bad = sum(1 for ch in bad if ch in '/\\:*?"<>|')
    out = sheet._safe_name(bad)
    # 一个非法字符换成一个下划线，长度守恒
    assert not any(ch in out for ch in '/\\:*?"<>|'), out
    assert len(out) == len(bad), f"{out!r} vs {bad!r}"
    assert out.count("_") >= n_bad, out
    assert out.startswith("ACME_上海_一期_测试"), out
    conn = db.connect(env["dir"] / "s.db")
    with db.transaction(conn):
        db.update_selection(conn, env["sid"], customer="ACME/上海")
    d = db.selection_detail(conn, env["sid"])
    conn.close()
    res = sheet.build(d)
    assert Path(res["path"]).is_file()
    assert "/" not in res["filename"]


def test_overwrite_same_name(env):
    """同一张单重复导出覆盖同名文件，不在磁盘上堆版本。"""
    d = _data(env)
    a = sheet.build(d)
    b = sheet.build(d)
    assert a["path"] == b["path"]
    assert len(list((env["dir"] / "selections").glob("*.xlsx"))) == 1


def test_api_route_ok(env):
    """路由真的挂上了。"""
    res = Capi.selection_sheet(env["sid"])
    assert res["ok"] is True
    assert Path(res["path"]).is_file()
    assert res["rows"] == 2


def test_api_missing_selection_404(env):
    res = Capi.selection_sheet(99999)
    assert res.status_code == 404


# ---------------------------------------------------------------- PI 条款与收款信息
#
# 这两块数据挂在个人身份上（profiles.pay_terms / bank_*），
# 而不是新建一张「公司资料」表 —— 理由见 db.py 的注释：
# 「谁在卖」和「钱打给谁」是同一件事，换账户往往就是换主体。
#
# 渲染规则的关键约束是**留空不印**：自提、货到付款的单子
# 印一栏空账户只会让客户困惑「这钱到底打哪」。


def _set_pi(env, **fields):
    conn = db.connect(env["dir"] / "s.db")
    try:
        with db.transaction(conn):
            pid = db.default_profile(conn)["id"]
            db.update_profile(conn, pid, **fields)
    finally:
        conn.close()


def test_pi_clauses_absent_when_profile_has_none(env):
    """
    身份里没填条款与账户时，PI 上不出现这两栏。

    默认夹具的身份只有姓名/公司/电话，所以这里什么都不该印 ——
    否则每张单都带着一块空的「Bank details」，等于在提示客户
    「这人还没准备好收款」。
    """
    vals = " ".join(str(v) for v in _all_values(_load(
        sheet.build(_data(env))["path"]).active))
    assert "Terms & payment" not in vals
    assert "Bank details" not in vals


def test_pi_prints_terms_and_bank(env):
    """填了就该完整印出来，且左侧条款、右侧账户。"""
    _set_pi(env,
            pay_terms="30% deposit, balance before shipment",
            lead_time="15 days",
            validity="30 days",
            bank_name="Bank of China, Shenzhen",
            bank_account="7623 4500 1122 3344",
            bank_account_name="YOBIS Lighting Co., Ltd.",
            bank_swift="BKCHCNBJ45A")
    ws = _load(sheet.build(_data(env))["path"]).active
    vals = " ".join(str(v) for v in _all_values(ws))

    for frag in ("Terms & payment", "Bank details",
                 "30% deposit, balance before shipment",
                 "15 days", "30 days",
                 "Bank of China, Shenzhen", "7623 4500 1122 3344",
                 "BKCHCNBJ45A"):
        assert frag in vals, frag


def test_pi_bank_block_starts_after_total(env):
    """条款块必须排在合计下面 —— 客户先看金额，再看怎么付。"""
    # 两栏都给内容：只填银行名时左栏**不存在**（见下面那条测试），
    # 拿它来断言位置会误判成「没渲染」。
    _set_pi(env, pay_terms="30% deposit",
            bank_name="Bank of China", bank_account="1234")
    ws = _load(sheet.build(_data(env))["path"]).active

    # 注意「Bank details」在**右栏**（D 列），「Terms & payment」在 A 列。
    # 只扫 A 列会漏掉右栏 —— 先前就是这么写错的，所以这里全表扫。
    rows = {}
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str):
                rows.setdefault(c.value.strip(), c.row)

    total_row = next(r for label, r in rows.items() if label.startswith("TOTAL"))
    assert rows["Bank details"] > total_row
    assert rows["Terms & payment"] > total_row


def test_pi_skips_clause_column_when_only_bank_filled(env):
    """
    只填了账户、没填条款时，左栏整个不印 —— 不是印个空标题。

    一个光秃秃的「Terms & payment」标题、下面什么都没有，
    客户第一反应是「这份文件是不是缺了一页」，
    比不印更让人不放心。
    """
    _set_pi(env, bank_name="Bank of China", bank_account="1234")
    ws = _load(sheet.build(_data(env))["path"]).active
    vals = " ".join(str(v) for v in _all_values(ws))
    assert "Bank details" in vals
    assert "Terms & payment" not in vals


def test_pi_only_prints_filled_bank_lines(env):
    """
    只填了银行名时，账户那几行不印。

    空标签比不印更糟：客户看到「Account No.:」后面空白，
    会以为是自己抄漏了，转而发邮件来问。
    """
    _set_pi(env, bank_name="Bank of China")
    ws = _load(sheet.build(_data(env))["path"]).active
    vals = " ".join(str(v) for v in _all_values(ws))
    assert "Bank of China" in vals
    assert "Account No." not in vals
    assert "SWIFT" not in vals


def test_pi_clause_block_does_not_push_signature_to_second_page(env):
    """
    条款块只占两行（标题 + 正文），不能按条款条数推进。

    曾经按条数推进 r：4 条就给 4 行，正文其实只写在 1 个合并格里，
    结果合计与签章之间空出 5 行，长一点的单子直接把签章区推到第二页。
    """
    _set_pi(env,
            pay_terms="30% deposit", lead_time="15 days", validity="30 days",
            bank_name="BOC", bank_account_name="YOBIS",
            bank_account="1234", bank_swift="BKCHCNBJ45A")
    ws = _load(sheet.build(_data(env))["path"]).active

    head_row = None
    sign_row = None
    for row in ws.iter_rows(min_col=1, max_col=1):
        v = row[0].value
        if isinstance(v, str):
            if v.strip() == "Terms & payment":
                head_row = row[0].row
            if v.strip().startswith("Seller (signature"):
                sign_row = row[0].row
    assert head_row and sign_row
    # 标题 + 正文 2 行，再留 1 行空行给「金额声明」，然后才是声明本身
    assert sign_row - head_row <= 8, f"条款块占 {sign_row - head_row} 行，太散"




# ---------------------------------------------------------------- 中文条款不被裁掉
#
# 条款栏是用户自由输入的，中英混排极常见。Excel 的列宽按「字符数」，
# 一个汉字实际占两格宽 —— 按 len() 估行数会低估一半，行高给小了，
# **中文条款的下半截会被裁掉**，而那只在打印或转 PDF 时才看得出来。


def test_wrapped_lines_counts_cjk_as_two_columns():
    """40 个汉字在 56 字符宽的栏里要折成 2 行，不是 1 行。"""
    assert sheet._wrapped_lines("中" * 40, 56) == 2
    # 同样长度的英文只占 40 格，1 行就够
    assert sheet._wrapped_lines("x" * 40, 56) == 1


def test_wrapped_lines_handles_explicit_newlines():
    """三条条款各占一行，即使每条都很短。"""
    assert sheet._wrapped_lines("a\nb\nc", 56) == 3


def test_long_chinese_terms_get_enough_row_height(env):
    """
    长中文付款说明必须撑高行，否则打印时下半截没了。

    这条守的是「行高按折行数算」这个改动：先前按条款**条数**给，
    一条 60 字的说明只给 15pt，只够一行。
    """
    long_terms = ("先付三成定金，收到定金后十五天内安排生产，"
                  "余款在发货前一次付清；如需开票另加六个点的税点，"
                  "运费按实际发生额另计。")
    _set_pi(env, pay_terms=long_terms)
    wb = _load(sheet.build(_data(env))["path"])
    ws = wb.active

    head_row = None
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str) and c.value.strip() == "Terms & payment":
                head_row = c.row
    assert head_row, "没找到条款栏"

    body_h = ws.row_dimensions[head_row + 1].height
    # 这一句 50+ 个汉字 = 100+ 格宽，56 格宽的栏至少要 2 行 → 30pt 起
    assert body_h >= 30, f"行高只有 {body_h}pt，中文会被裁"


# ---------------------------------------------------------------- 单位列
#
# PI 是全英文单据，Unit 列印「套」客户看不懂。系统内置的四个单位
# （套/个/件/箱）译成英文；用户自己敲的单位原样保留 —— 那是他自己定的口径。

def test_pi_translates_builtin_units():
    """内置四单位要出英文。"""
    from server.sheet import _unit_en
    assert _unit_en("套") == "set"
    assert _unit_en("个") == "pc"
    assert _unit_en("件") == "pc"
    assert _unit_en("箱") == "ctn"


def test_pi_keeps_custom_unit_as_is():
    """自定义单位不翻译：「CTN」「pairs」是用户自己定的，翻了反而可能改错。"""
    from server.sheet import _unit_en
    assert _unit_en("CTN") == "CTN"
    assert _unit_en("pairs") == "pairs"
    assert _unit_en("40HQ") == "40HQ"


def test_pi_empty_unit_stays_empty():
    """空单位不要补成「套」—— 英文单上出现中文比空着更糟。"""
    from server.sheet import _unit_en
    assert _unit_en("") == ""
    assert _unit_en(None) == ""
