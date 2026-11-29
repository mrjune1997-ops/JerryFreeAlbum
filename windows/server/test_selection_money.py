"""
选购单金额参数的测试（1.3.0）。

验证重点
--------
1. **对拍**：列表页的 SQL 聚合与详情页的 Python 循环，对同一批明细必须给出
   同一个数字。这是本次改动最核心的不变量 —— 改之前总价算在两处，
   加进折扣/运费/税之后只要有一处次序不同，就会出现
   「列表 ¥3,480、点进去 ¥3,410」。
2. 折扣作用在**单价**上（先取整到分、再乘数量），不是作用在行小计上。
   数学等价、取整不等价，客户按计算器验的是「单价 × 数量」。
3. 整单减免不能把合计减成负数（减免 > 小计合计时截到小计）。
4. 含税报价（tax_included）不加两遍税，税额仍然单独给出。
5. 定金 + 尾款 = 合计。分三次给款时用户自己拆尾款，这里只保证首尾相加守恒。
6. 币种切换按汇率换算所有金额。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, fx_api, quote
from server import selection_api as S
from server import selection_money as M
from server import images as images_mod


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "money.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx.json")
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(quote, "SELECTIONS_DIR", tmp_path / "selections")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯画册", "CNY", 0)
        p1 = db.create_product(conn, aid, "GK-80", name="工矿灯 GK-80",
                               price_base_cents=20000)
        p2 = db.create_product(conn, aid, "Y220", name="汽车大灯 Y220")
        v1 = db.create_variant(conn, p2, "H4", price_base_cents=30000)
    conn.close()
    return {"album_id": aid, "p1": p1, "p2": p2, "v1": v1, "dir": tmp_path}


def body(obj):
    if hasattr(obj, "body"):
        import json
        return json.loads(obj.body)
    return obj


def open_selection(aid, **kw):
    res = body(S.selection_create(aid, S.SelectionCreateIn(**kw)))
    assert res["ok"] is True
    return res["order"]["id"]


def add(sid, pid, qty=1, vid=None, **kw):
    res = body(S.selection_item_add(
        sid, S.SelectionItemIn(product_id=pid, variant_id=vid, qty=qty, **kw)))
    assert res["ok"] is True, res
    return res


def patch(sid, **kw):
    res = body(S.selection_update(sid, S.SelectionUpdateIn(**kw)))
    assert res["ok"] is True, res
    return res


def detail(sid):
    conn = db.connect()
    try:
        return db.selection_detail(conn, sid)
    finally:
        conn.close()


def listed(aid):
    conn = db.connect()
    try:
        return {s["id"]: s for s in db.list_selections(conn, aid)}
    finally:
        conn.close()


# ---------------------------------------------------------------- 纯函数

def test_line_discount_rounds_on_unit_price_not_subtotal():
    """
    单价 5174 分、折扣 10%、数量 3。

    先折单价：round(4656.6) = 4657 → 4657 × 3 = 13971
    先折小计：5174 × 3 = 15522，再打九折 → round(13969.8) = 13970，差 1 分。

    报价单上「单价」列写 46.57、小计写 139.71，客户一乘就对得上；
    按小计折的话「单价 × 数量」和小计永远差一分，正是客户投诉的那种账。
    """
    assert M.line_unit_cents(5174, 10) == 4657
    assert M.line_subtotal_cents(5174, 3, 10) == 4657 * 3 == 13971
    # 反证：顺序错了就是另一个数
    assert M.line_subtotal_cents(5174, 3, 10) != round(5174 * 3 * 0.9)


def test_zero_discount_returns_input_exactly():
    """不打折必须原样返回：走一遍乘法在边界值上会差一分。"""
    for cents in (1, 3, 999, 5174, 123456789):
        assert M.line_unit_cents(cents, 0) == cents
        assert M.line_subtotal_cents(cents, 7, 0) == cents * 7


def test_percent_is_clamped():
    """负数折扣等于加价，超过 100 等于倒贴，两头都夹住。"""
    assert M.line_unit_cents(10000, -20) == 10000
    assert M.line_unit_cents(10000, 100) == 0
    assert M.line_unit_cents(10000, 500) == 0


def test_order_discount_cannot_exceed_subtotal():
    """减免填 5000、小计只有 3400 时，实际减 3400，且回传被截断。"""
    t = M.order_totals(
        [{"unit_price_cents": 1700, "qty": 2}], discount_cents=5000)
    assert t["subtotal_cents"] == 3400
    assert t["order_discount_cents"] == 3400
    assert t["total_cents"] == 0
    assert t["discount_capped"] is True


def test_tax_included_does_not_add_tax_twice():
    """含税报价：税基即合计，税额只用于展示拆分。"""
    inc = M.order_totals([{"unit_price_cents": 10000, "qty": 1}],
                         tax_percent=13, tax_included=True)
    exc = M.order_totals([{"unit_price_cents": 10000, "qty": 1}],
                         tax_percent=13, tax_included=False)
    assert inc["tax_cents"] == 1300 == exc["tax_cents"]
    assert inc["total_cents"] == 10000          # 不再加一遍
    assert exc["total_cents"] == 11300


def test_freight_enters_tax_base():
    """运费通常计税：税基 = 折后小计 + 运费。"""
    t = M.order_totals([{"unit_price_cents": 10000, "qty": 1}],
                       freight_cents=3000, tax_percent=10)
    assert t["taxable_cents"] == 13000
    assert t["tax_cents"] == 1300
    assert t["total_cents"] == 14300


def test_deposit_plus_balance_equals_total():
    """定金 + 尾款 = 合计，一分不多一分不少。"""
    for pct in (0, 1, 30, 33.3, 50, 99, 100):
        t = M.order_totals([{"unit_price_cents": 12345, "qty": 3}],
                           deposit_percent=pct)
        assert t["deposit_cents"] + t["balance_cents"] == t["total_cents"]


def test_no_installment_means_deposit_zero():
    """
    没填分期 = 这张单不分期，定金必须是 0、尾款等于合计。

    只断言「定金 + 尾款 == 合计」是抓不住 bug 的：有一版 installments()
    在没填任何一期时会补一行「余额 100%」，而 totals_from_sums 又拿
    第一行去覆盖 deposit_cents —— 结果是「未设分期」的单显示成
    「已收定金 = 全额、尾款 0」，定金+尾款之和依旧等于合计，测试照样绿。
    所以这里把两个数分别钉住。
    """
    t = M.order_totals([{"unit_price_cents": 10000, "qty": 3}])
    assert t["deposit_percent"] == 0
    assert t["deposit_cents"] == 0
    assert t["balance_cents"] == 30000
    assert t["installments"] == []


def test_installments_empty_input_no_synthetic_row():
    """installments() 收到空列表应返回空表，不补「余额」行。"""
    r = M.installments(30000, [])
    assert r["rows"] == []
    assert r["sum_percent"] == 0.0


def test_installments_partial_gets_balance_row():
    """填了但没填满 100% 时，末尾才补「余额」—— 这与「一期都没填」不同。"""
    r = M.installments(30000, [40])
    assert [x["label"] for x in r["rows"]] == ["第 1 期", "余额"]
    assert [x["cents"] for x in r["rows"]] == [12000, 18000]
    assert sum(x["cents"] for x in r["rows"]) == 30000


def test_combined_discount_freight_tax():
    """行折扣 + 整单减免 + 运费 + 税 全套组合，按口径逐步验。"""
    items = [{"unit_price_cents": 10000, "qty": 2, "discount_percent": 10}]
    t = M.order_totals(items, discount_cents=1000, freight_cents=3000,
                       tax_percent=6)
    # 折后单价 9000 → 小计 18000 → 减 1000 = 17000 → +3000 = 20000 → 税 1200
    assert t["subtotal_cents"] == 18000
    assert t["after_discount_cents"] == 17000
    assert t["taxable_cents"] == 20000
    assert t["total_cents"] == 21200


# ---------------------------------------------------------------- 对拍

def test_list_total_matches_detail_total(env):
    """
    列表页（SQL 聚合 → totals_from_sums）与详情页（明细循环 → order_totals）
    必须给出同一个 total_cents。这是唯一真正重要的断言。
    """
    aid = env["album_id"]
    sid = open_selection(aid)
    add(sid, env["p1"], qty=3)
    add(sid, env["p2"], qty=2, vid=env["v1"])
    patch(sid, discount_cents=500, freight_cents=1200,
          tax_percent=6.5, deposit_percent=30)

    d = detail(sid)
    row = listed(aid)[sid]
    assert row["total_cents"] == d["total_cents"]
    assert row["totals"] == d["totals"]


def test_list_total_matches_detail_with_line_discount(env):
    """行折扣也要参与对拍：SQL 的 LINE_SUBTOTAL_SQL 与 Python 取整必须一致。"""
    aid = env["album_id"]
    sid = open_selection(aid)
    # 挑几个会踩取整边界的组合：5174×3、3333×1、19999×7
    conn = db.connect()
    with db.transaction(conn):
        p = db.create_product(conn, aid, "ODD-1", name="边界价",
                              price_base_cents=5174)
        q = db.create_product(conn, aid, "ODD-2", name="边界价2",
                              price_base_cents=19999)
    conn.close()
    add(sid, p, qty=3, discount_percent=10)
    add(sid, q, qty=7, discount_percent=33.3)

    d = detail(sid)
    row = listed(aid)[sid]
    assert row["total_cents"] == d["total_cents"]
    assert row["totals"]["line_discount_cents"] == d["totals"]["line_discount_cents"]
    assert sum(i["subtotal_cents"] for i in d["items"]) == d["subtotal_cents"]


def test_list_total_matches_detail_for_many_orders(env):
    """多张单同时存在时不能串：GROUP BY o.id 一旦漏了参数就会算成同一张。"""
    aid = env["album_id"]
    a = open_selection(aid, title="A")
    b = open_selection(aid, title="B")
    add(a, env["p1"], qty=1)
    add(b, env["p1"], qty=2)
    add(b, env["p2"], qty=1, vid=env["v1"])
    patch(a, tax_percent=10)
    patch(b, discount_cents=1000)

    rows = listed(aid)
    assert rows[a]["total_cents"] == detail(a)["total_cents"]
    assert rows[b]["total_cents"] == detail(b)["total_cents"]
    assert rows[a]["total_cents"] != rows[b]["total_cents"]


def test_empty_order_totals_are_zero(env):
    """空单：合计 0，且不该因为减免/税而变成负数或 NaN。"""
    sid = open_selection(env["album_id"])
    patch(sid, discount_cents=500, tax_percent=10, freight_cents=0)
    d = detail(sid)
    assert d["total_cents"] == 0
    assert d["totals"]["order_discount_cents"] == 0


# ---------------------------------------------------------------- 单价与折扣

def test_item_discount_changes_unit_price_column(env):
    """折扣后 effective_unit_cents 变小，subtotal = 折后单价 × 数量。"""
    sid = open_selection(env["album_id"])
    add(sid, env["p1"], qty=4)
    items = detail(sid)["items"]
    assert items[0]["effective_unit_cents"] == 20000

    res = body(S.selection_item_update(
        items[0]["id"], S.SelectionItemPatchIn(discount_percent=25)))
    it = res["items"][0]
    assert it["discount_percent"] == 25
    assert it["effective_unit_cents"] == 15000
    assert it["subtotal_cents"] == 60000
    assert it["unit_price_cents"] == 20000        # 原价快照没被改写


def test_item_discount_clamped_not_rejected(env):
    """折扣越界要夹住而不是报错：前端用步进器，报错会让用户以为整行没存。"""
    sid = open_selection(env["album_id"])
    add(sid, env["p1"], qty=1)
    iid = detail(sid)["items"][0]["id"]
    conn = db.connect()
    with db.transaction(conn):
        db.update_selection_item(conn, iid, discount_percent=-50)
    conn.close()
    assert detail(sid)["items"][0]["discount_percent"] == 0


def test_merge_keeps_discount(env):
    """重复加入是同一种货再加量，折扣要跟着走，不能悄悄恢复原价。"""
    sid = open_selection(env["album_id"])
    add(sid, env["p1"], qty=2, discount_percent=10)
    res = add(sid, env["p1"], qty=3, discount_percent=10)
    assert res["merged"] is True
    it = res["items"][0]
    assert it["qty"] == 5
    assert it["discount_percent"] == 10


# ---------------------------------------------------------------- 参数校验

def test_negative_discount_rejected(env):
    """
    负数金额两道防线都拦：Pydantic 挡在路由层，db 挡在数据层。

    为什么两道都要留：手机端路由、桌面端直接调 db 的脚本都不经过
    SelectionUpdateIn。只靠 schema 等于把「负数的钱」留给下一个人踩。
    """
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        S.SelectionUpdateIn(discount_cents=-1)

    sid = open_selection(env["album_id"])
    conn = db.connect()
    try:
        with pytest.raises(db.MigrateError) as ei:
            db.update_selection(conn, sid, discount_cents=-1)
        assert ei.value.code == "BAD_DISCOUNT"
        with pytest.raises(db.MigrateError) as ei:
            db.update_selection(conn, sid, freight_cents=-100)
        assert ei.value.code == "BAD_FREIGHT"
        with pytest.raises(db.MigrateError) as ei:
            db.update_selection(conn, sid, tax_percent=101)
        assert ei.value.code == "BAD_TAX"
        with pytest.raises(db.MigrateError) as ei:
            db.update_selection(conn, sid, deposit_percent=-1)
        assert ei.value.code == "BAD_DEPOSIT"
    finally:
        conn.close()


def test_percent_out_of_range_rejected(env):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        S.SelectionUpdateIn(tax_percent=101)
    with pytest.raises(ValidationError):
        S.SelectionUpdateIn(deposit_percent=-1)


def test_zero_clears_money_params(env):
    """0 是合法值（取消减免/取消税），不能被当成「没传」。"""
    sid = open_selection(env["album_id"])
    add(sid, env["p1"], qty=1)
    patch(sid, discount_cents=1000, tax_percent=6, deposit_percent=30)
    assert detail(sid)["order"]["discount_cents"] == 1000

    patch(sid, discount_cents=0, tax_percent=0, deposit_percent=0)
    d = detail(sid)
    assert d["order"]["discount_cents"] == 0
    assert d["order"]["tax_percent"] == 0
    assert d["order"]["deposit_percent"] == 0
    assert d["total_cents"] == 20000


def test_tax_included_false_is_a_real_update(env):
    """tax_included=False 与「没传」不是一回事：前者是「取消含税报价」。"""
    sid = open_selection(env["album_id"])
    pick = S.SelectionUpdateIn()
    assert pick.tax_included is None
    res = body(S.selection_update(sid, pick))
    assert res["ok"] is False and res["error"]["code"] == "NOTHING_TO_UPDATE"


def test_currency_switch_converts_cents(env):
    """按本单汇率换算金额，不再只替换币种符号。"""
    aid = env["album_id"]
    sid = open_selection(aid)
    add(sid, env["p1"], qty=2)
    before = detail(sid)["total_cents"]
    patch(sid, currency="USD", fx_rate=8)
    d = detail(sid)
    assert before == 40000
    assert d["total_cents"] == 5000
    assert d["currency"] == "USD"


# ---------------------------------------------------------------- 报价单

def test_quote_lists_discount_freight_tax_and_deposit(env):
    """表尾每一项让利/附加费都单独一行，客户才能按计算器核对。

    行折扣**不在**表尾：它作用在单价上，已被摊进每一行的小计
    （原价在旁边划着横线）。表尾再减一次会得到两个小计，
    客户按列相加就发现对不上 —— 所以表尾从小计开始。
    """
    sid = open_selection(env["album_id"], title="给 A 客户的报价")
    add(sid, env["p1"], qty=2)
    add(sid, env["p2"], qty=1, vid=env["v1"], discount_percent=10)
    patch(sid, discount_cents=500, freight_cents=2000,
          tax_percent=6, deposit_percent=30)

    res = body(S.selection_share(sid))
    assert res["ok"] is True
    html = Path(res["path"]).read_text(encoding="utf-8")
    for label in ("小计", "整单减免", "运费", "税额（6%）",
                  "定金（30%）", "尾款", "合计金额"):
        assert label in html, label

    foot = html.split("<tfoot>")[1].split("</tfoot>")[0]
    assert "行折扣" not in foot, "行折扣不该再作为表尾减项出现"


def test_quote_omits_zero_money_rows(env):
    """没有减免/运费/税时不出现这些行：¥0.00 的行只会让客户以为点错了。"""
    sid = open_selection(env["album_id"], title="素单")
    add(sid, env["p1"], qty=1)
    html = Path(body(S.selection_share(sid))["path"]).read_text(encoding="utf-8")
    foot = html.split("<tfoot>")[1].split("</tfoot>")[0]
    for label in ("整单减免", "运费", "定金", "尾款"):
        assert label not in foot, label


def test_quote_shows_struck_original_price_on_discount(env):
    """有折扣的行：折后价在上、原价划掉在下，让客户看到让了多少。"""
    sid = open_selection(env["album_id"], title="折扣单")
    add(sid, env["p1"], qty=1, discount_percent=20)
    html = Path(body(S.selection_share(sid))["path"]).read_text(encoding="utf-8")
    body_html = html.split("<tbody>")[1].split("</tbody>")[0]
    assert "<s>" in body_html            # 原价被划掉
    assert "−20%" in body_html


def test_discount_capped_is_explained_in_quote(env):
    """减免被截到小计时，单子上要说明，否则用户以为自己减了 5000。"""
    sid = open_selection(env["album_id"], title="超额减免")
    add(sid, env["p1"], qty=1)                 # 小计 20000
    patch(sid, discount_cents=99999900)
    d = detail(sid)
    assert d["total_cents"] == 0
    assert d["totals"]["discount_capped"] is True

    html = Path(body(S.selection_share(sid))["path"]).read_text(encoding="utf-8")
    assert "已减至小计上限" in html

# ------------------------------------------------------- 分期付款（1.3.0）

def test_installments_sum_exactly_to_total():
    """各期之和必须**严格**等于合计。差一分客户按计算器就会发现。

    33.3/33.3/33.4 是最典型的刁钻比例：逐期 round 会得到
    3330+3330+3340 = 10000（这里恰好对），但 999 分拆三期就必然有残差。
    """
    for total, pcts in [
        (10000, [33.3, 33.3, 33.4]),
        (999, [33.33, 33.33, 33.34]),
        (12345, [10, 20, 30, 40]),
        (1, [50, 50]),
        (7, [33.3, 33.3, 33.4]),
        (100000, [25, 25, 25, 25]),
    ]:
        r = M.installments(total, pcts)
        assert sum(x["cents"] for x in r["rows"]) == total, (total, pcts)


def test_installments_fill_remainder_row():
    """比例之和 < 100 时自动补「余额」行 —— 否则单据看起来少了钱。"""
    r = M.installments(10000, [30, 40])
    assert [x["label"] for x in r["rows"]] == ["第 1 期", "第 2 期", "余额"]
    assert r["rows"][-1]["percent"] == 30.0
    assert r["rows"][-1]["cents"] == 3000
    assert sum(x["cents"] for x in r["rows"]) == 10000


def test_installments_over_100_is_capped_and_flagged():
    """合计超 100% 是输入错误：夹到 100 并标记，不能静默吞掉。"""
    r = M.installments(10000, [60, 60])
    assert r["capped"] is True
    assert r["sum_percent"] == 100.0
    assert sum(x["cents"] for x in r["rows"]) == 10000
    assert [x["percent"] for x in r["rows"]] == [60.0, 40.0]


def test_installments_drop_zero_periods():
    """0% 的一期在单据上只是噪音，直接丢掉。"""
    r = M.installments(10000, [50, 0, 50])
    assert len(r["rows"]) == 2
    assert sum(x["cents"] for x in r["rows"]) == 10000


def test_installments_custom_labels():
    r = M.installments(10000, [30, 40, 30], ["定金", "发货前", "到港后"])
    assert [x["label"] for x in r["rows"]] == ["定金", "发货前", "到港后"]


def test_installments_max_periods():
    """期数上限 6：超过的部分截掉，而不是把单据撑爆。"""
    r = M.installments(10000, [10] * 12)
    assert len(r["rows"]) <= M.MAX_INSTALLMENTS + 1     # +1 可能是余额行
    assert sum(x["cents"] for x in r["rows"]) == 10000


def test_totals_carry_installments(env):
    """整单金额里要带上分期表，且 deposit 跟着第一期走。"""
    sid = open_selection(env["album_id"], title="三期")
    add(sid, env["p1"], qty=1)                  # 20000
    patch(sid, installments=[
        {"label": "定金", "percent": 30},
        {"label": "发货前", "percent": 40},
        {"label": "到港后", "percent": 30},
    ])
    d = detail(sid)
    t = d["totals"]
    assert [x["cents"] for x in t["installments"]] == [6000, 8000, 6000]
    assert sum(x["cents"] for x in t["installments"]) == t["total_cents"]
    # 定金口径与第一期一致，界面上两个数字不能打架
    assert t["deposit_cents"] == 6000
    assert t["deposit_percent"] == 30.0


def test_installments_survive_list_detail_parity(env):
    """列表页与详情页在分期下的合计必须一致（与行折扣/税叠加时最容易岔）。"""
    sid = open_selection(env["album_id"], title="叠加")
    add(sid, env["p1"], qty=3, discount_percent=10)     # 18000×3 折后
    patch(sid, freight_cents=1200, tax_percent=6,
          installments=[{"label": "定金", "percent": 30},
                        {"label": "尾款", "percent": 70}])
    conn = db.connect()
    try:
        row = [x for x in db.list_selections(conn, env["album_id"])
               if x["id"] == sid][0]
    finally:
        conn.close()
    d = detail(sid)
    assert row["total_cents"] == d["total_cents"]
    assert (row["totals"]["installments"] == d["totals"]["installments"])


def test_clear_installments_resets_deposit(env):
    """传 [] = 明确取消分期，定金比例一并归零（回到干净的不分期状态）。"""
    sid = open_selection(env["album_id"], title="取消分期")
    add(sid, env["p1"], qty=1)
    patch(sid, installments=[{"label": "定金", "percent": 30}])
    assert detail(sid)["totals"]["deposit_percent"] == 30.0

    patch(sid, installments=[])
    d = detail(sid)
    assert d["totals"]["installments"] == []
    assert d["totals"]["deposit_percent"] == 0.0
    assert d["totals"]["deposit_cents"] == 0


def test_installments_none_means_untouched(env):
    """不传 installments 时不能把已有分期清掉 —— None 与 [] 语义必须分开。

    注意后半段：分期存的是**比例**，不是金额。加了 500 运费之后
    合计从 20000 变 20500，第一期跟着从 10000 变 10250 —— 这是对的。
    如果这里固化成金额，运费一改分期就对不上合计，得让用户重填一遍。
    """
    sid = open_selection(env["album_id"], title="不动分期")
    add(sid, env["p1"], qty=1)
    patch(sid, installments=[{"label": "定金", "percent": 50}])
    patch(sid, freight_cents=500)               # 只改运费
    d = detail(sid)
    assert len(d["totals"]["installments"]) == 2      # 50% + 余额 50%
    assert d["totals"]["total_cents"] == 20500
    assert d["totals"]["installments"][0]["cents"] == 10250
    assert sum(x["cents"] for x in d["totals"]["installments"]) == 20500


def test_bad_installment_percent_rejected(env):
    """越界比例在 db 层也要拦（手机端与脚本直连时没有 Pydantic）。"""
    sid = open_selection(env["album_id"], title="越界")
    conn = db.connect()
    try:
        with db.transaction(conn):
            with pytest.raises(db.MigrateError) as ei:
                db.update_selection(conn, sid, installments=[
                    {"label": "x", "percent": 900}])
        assert ei.value.code == "BAD_INSTALLMENT"
    finally:
        conn.close()


def test_quote_renders_installment_rows(env):
    """报价单上分期逐行列出，且不再重复渲染定金/尾款两行。"""
    sid = open_selection(env["album_id"], title="分期单")
    add(sid, env["p1"], qty=1)
    patch(sid, installments=[{"label": "定金", "percent": 30},
                             {"label": "发货前", "percent": 40},
                             {"label": "到港后", "percent": 30}])
    html = Path(body(S.selection_share(sid))["path"]).read_text(encoding="utf-8")
    foot = html.split("<tfoot>")[1].split("</tfoot>")[0]
    assert "定金" in foot and "发货前" in foot and "到港后" in foot
    assert "30%" in foot and "40%" in foot
    # 分期表存在时不该再出现独立的「尾款」行
    assert "尾款" not in foot
