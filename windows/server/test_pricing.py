"""
定价单一实现的回归测试。

这里锁死三件事：
  1. 价格算法的边界（覆盖价优先、型号取最低、0.5 分向上舍入）
  2. 「是否缺价」的 SQL 版本与 Python 版本逐条等价
  3. 同一个产品在列表接口、打包产物、手机端下发的金额完全一致

第 2 条尤其重要：UNPRICED_SQL 是 Python 版的第二实现（聚合查询没法用循环替代），
两者一旦分叉，就会出现「列表页说都定了、打包说还差一个」这种没法自证的问题。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, pack as P, pricing


# ------------------------------------------------------------------ 算法本身

def test_override_wins_over_base():
    assert pricing.final_cents(10000, 8000, 0) == 8000


def test_rule_percent_applied():
    assert pricing.final_cents(10000, None, 15) == 11500


def test_round_half_up_not_bankers():
    """0.5 分的位置必须向上。银行家舍入会让客户对账差一分。"""
    # 1001 * 1.005 = 1006.005 → 1006（half-up）；如果用 Python 默认 round 会得到 1006 也一样，
    # 取一个能区分的：1005 * 1.005 = 1010.025 → 1010
    assert pricing.final_cents(1005, None, 0.5) == 1010
    # 直接构造 .5 结尾：200 * (1 + 0.25%) = 200.5 → 201
    assert pricing.final_cents(200, None, 0.25) == 201


def test_none_stays_none():
    assert pricing.final_cents(None, None, 15) is None


def test_zero_is_a_real_price():
    """0 是「已定价为 0」，不是「未定价」。"""
    assert pricing.final_cents(0, None, 0) == 0
    assert pricing.product_final({"price_base_cents": 0, "variants": []}) == 0
    assert pricing.is_unpriced({"price_base_cents": 0, "variants": []}) is False


# ------------------------------------------------------------------ 型号层级

def test_product_final_uses_lowest_variant():
    p = {"price_base_cents": None, "variants": [
        {"price_base_cents": 18800}, {"price_base_cents": 19800}, {"price_base_cents": 20800}]}
    assert pricing.product_final(p, 0) == 18800


def test_product_final_skips_unpriced_variants():
    p = {"price_base_cents": None, "variants": [
        {"price_base_cents": None}, {"price_base_cents": 19800}]}
    assert pricing.product_final(p, 0) == 19800


def test_product_final_all_variants_empty():
    p = {"price_base_cents": 30000, "variants": [{"price_base_cents": None}]}
    # 1.3.0 反转：型号全没填价时，回落到产品级录入价。
    #
    # 旧断言是 None，理由是「有型号时产品级价格不参与，否则会出现
    # 型号没价但列表有价的矛盾」。那条理由在「型号各有各的价」时成立，
    # 但在「挂了一堆型号、一个都没填价」时会导致更糟的结果：
    # 列表显示「—」、打包显示「询价」，而用户明明填了录入价 ——
    # 他会认为自己填的价丢了。
    #
    # 用户的原话是「细分了型号后，如果没有填各自的报价，就按录入价统一价格」。
    # 所以这里改成回落。矛盾用另一条不变量解掉：
    # 只要**有一个**型号有价，就严格按型号价，产品级完全不参与
    # （见 test_product_final_skips_unpriced_variants 与下面的断言）。
    assert pricing.product_final(p, 0) == 30000

    # 这一条保证「型号各有价时产品级绝不掺和」仍然成立
    p2 = {"price_base_cents": 30000, "variants": [
        {"price_base_cents": 45000}, {"price_base_cents": 52000}]}
    assert pricing.product_final(p2, 0) == 45000


# ------------------------------------------------------------------ 缺价判定

def test_unpriced_matrix():
    assert pricing.is_unpriced({"price_base_cents": None, "variants": []}) is True
    assert pricing.is_unpriced({"price_base_cents": 1, "variants": []}) is False
    # 成本价空、但填了单品覆盖价 —— 已经能报价，不算缺
    assert pricing.is_unpriced(
        {"price_base_cents": None, "price_override_cents": 9000, "variants": []}) is False
    assert pricing.is_unpriced(
        {"price_base_cents": None, "variants": [{"price_base_cents": 1}]}) is False

    # 1.3.0 语义变更：型号部分缺价不再算「整品询价」。
    # 真实业务里「H1 有价、H4 沿用同价」远多于「H4 真的还没谈」，
    # 旧规则逼用户给 H4 填假价，反而制造了错误数据。
    assert pricing.is_unpriced(
        {"price_base_cents": None, "variants": [
            {"price_base_cents": 1}, {"price_base_cents": None}]}) is False
    # 型号全缺价、产品级有价 → 按录入价统一，不算询价
    assert pricing.is_unpriced(
        {"price_base_cents": 5000, "variants": [
            {"price_base_cents": None}, {"price_base_cents": None}]}) is False
    # 型号全缺价、产品级也没价 → 才是真询价
    assert pricing.is_unpriced(
        {"price_base_cents": None, "variants": [
            {"price_base_cents": None}, {"price_base_cents": None}]}) is True
    # 只有一个型号缺价、另一个有价 → 不算询价（同上一条理由）
    assert pricing.is_unpriced(
        {"price_base_cents": None, "variants": [
            {"price_base_cents": None}, {"price_base_cents": 800}]}) is False


def test_product_final_falls_back_to_product_price():
    """
    型号全没填价时，「起价」要回落到产品级录入价，而不是回到 None。
    列表页显示「—」会让用户以为这个产品压根没定价。
    """
    p = {"price_base_cents": 5000, "price_override_cents": None,
         "variants": [{"price_base_cents": None}, {"price_base_cents": None}]}
    assert pricing.product_final(p, 0) == 5000
    # 带册级规则时同样回落，且只乘一次
    assert pricing.product_final(p, 10) == 5500

    # 有一个型号有价 → 取型号价最低，不再看产品级
    p2 = {"price_base_cents": 5000, "price_override_cents": None,
          "variants": [{"price_base_cents": 8000}, {"price_base_cents": None}]}
    assert pricing.product_final(p2, 0) == 8000


# ------------------------------------------------------------------ SQL 与 Python 等价

CASES = [
    # (说明, 产品级成本价, 产品级覆盖价, 型号价列表, 期望是否缺价)
    #
    # 1.3.0：判定基准从「每个型号都填了价」改成「有没有价可用」。
    # 「型号部分缺价」这一行从 True 翻了 —— 部分型号缺价会回落产品级价格，
    # 产品级也没有时才是询价。
    ("无型号·有价", 10000, None, [], False),
    ("无型号·无价", None, None, [], True),
    ("无型号·只有覆盖价", None, 9000, [], False),
    ("型号全有价", None, None, [18800, 19800], False),
    ("型号部分缺价·产品级有价", 12000, None, [18800, None], False),
    ("型号部分缺价·产品级也无价", None, None, [18800, None], False),
    ("型号全缺价·产品级有价", 15000, None, [None, None], False),
    ("型号全缺价·产品级也无价", None, None, [None, None], True),
    ("零元定价", 0, None, [], False),
]


@pytest.fixture
def priced_db(tmp_path, monkeypatch):
    dbp = tmp_path / "pricing.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    conn = db.connect(dbp)
    made = []
    with db.transaction(conn):
        for label, base, over, vs, _expect in CASES:
            aid = db.create_album(conn, label, "CNY", 0)
            pid = p_db = db.create_product(conn, aid, "P0", name=label)
            if base is not None or over is not None:
                db.update_product_prices(
                    conn, pid,
                    price_base_cents=base,
                    price_override_cents=over,
                    clear_base=base is None,
                )
            for i, cents in enumerate(vs):
                vid = db.create_variant(conn, pid, f"M{i}")
                if cents is not None:
                    db.update_variant(conn, vid, price_base_cents=cents)
            made.append({"label": label, "album_id": aid, "product_id": pid,
                         "expect_unpriced": _expect})
    conn.close()
    return {"db": dbp, "cases": made}


def test_sql_and_python_agree_per_album(priced_db):
    """
    每个画册单独比对，不做总和对比 —— 总和相等可能是几个 +1 和 -1 互相抵消。
    """
    conn = db.connect()
    try:
        for c in priced_db["cases"]:
            aid = c["album_id"]
            products = db.list_prices(conn, aid)
            py_count = pricing.count_unpriced(products)
            sql_count = db.unpriced_count(conn, aid)

            assert py_count == sql_count, (
                f"{c['label']}: Python 说 {py_count} 个缺价，SQL 说 {sql_count} 个")

            expect = 1 if c["expect_unpriced"] else 0
            assert py_count == expect, f"{c['label']}: 期望 {expect}，实际 {py_count}"

            # 画册汇总与列表页也必须同一个数
            assert db.album_summary(conn, aid)["unpriced_count"] == expect, c["label"]
            listed = [a for a in db.list_albums(conn) if a["id"] == aid][0]
            assert listed["unpriced_count"] == expect, c["label"]
    finally:
        conn.close()


def test_category_index_uses_same_rule(priced_db):
    """品类芯片上的缺价数，也该和上面同口径。"""
    conn = db.connect()
    try:
        for c in priced_db["cases"]:
            rows = db.category_index(conn, c["album_id"])
            total = sum(r["unpriced"] for r in rows)
            expect = 1 if c["expect_unpriced"] else 0
            assert total == expect, f"{c['label']}: 品类统计 {total}，期望 {expect}"
    finally:
        conn.close()


# ------------------------------------------------------------------ 跨出口一致

def test_list_and_pack_agree(tmp_path, monkeypatch):
    """
    列表接口与打包产物必须是同一个数字。
    这两个地方上一版各写了一遍价格计算，改一处忘一处就是这个测试要拦的。
    """
    dbp = tmp_path / "x.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯", "CNY", 15)
        # 有型号的
        p1 = db.create_product(conn, aid, "Y220", name="汽车大灯 Y220")
        for code, cents in (("H1", 18800), ("H4", 19800)):
            vid = db.create_variant(conn, p1, code)
            db.update_variant(conn, vid, price_base_cents=cents)
        # 无型号的
        p2 = db.create_product(conn, aid, "FL-200", name="投光灯")
        db.update_product_prices(conn, p2, price_base_cents=30000)

    rows = db.list_prices(conn, aid)
    data = P.collect(conn, aid)
    conn.close()

    by_sku = {r["sku"]: r for r in rows}
    items = {i["sku"]: i for i in data["products"]}

    # 册级 +15% 要作用到型号价上：18800 → 21620，19800 → 22770
    assert by_sku["Y220"]["final_cents"] == items["Y220"]["price_cents"] == 21620
    assert by_sku["FL-200"]["final_cents"] == items["FL-200"]["price_cents"] == 34500

    # 型号明细两边也要一致
    for v in items["Y220"]["variants"]:
        assert v["price_cents"] in (21620, 22770)


def test_pack_marks_inquiry_instead_of_refusing(tmp_path, monkeypatch):
    """
    反向验证：型号全缺价且产品级也没价时，打包**不再拒绝**，而是标 inquiry。

    旧版这里断言 P.collect 抛 PACK_UNPRICED。1.3.0 之后缺价是可以出包的：
    B2B 询盘里「几十款灯只有几款谈定了价」是常态，逼用户填假价更糟。
    现在要保证的是：包出得来，且每个缺价产品都带 inquiry=true，
    查看器据此渲染「询价」而不是 ¥0.00。
    """
    dbp = tmp_path / "y.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "询价册", "CNY", 0)
        pid = db.create_product(conn, aid, "Y220")
        v1 = db.create_variant(conn, pid, "H1")
        db.update_variant(conn, v1, price_base_cents=18800)
        v2 = db.create_variant(conn, pid, "H4")      # 故意不填价
        # 这一款真的谁都没定价
        pid2 = db.create_product(conn, aid, "Y300")
    try:
        data = P.collect(conn, aid)                  # 不再抛
        by_sku = {i["sku"]: i for i in data["products"]}

        # H1 有价、H4 缺价但产品级也没价 → 整品仍有价可显示（H1 的价），
        # 所以不算询价；H4 自己那条标 inquiry
        assert by_sku["Y220"]["inquiry"] is False
        h4 = [v for v in by_sku["Y220"]["variants"] if v["code"] == "H4"][0]
        assert h4["inquiry"] is True
        assert h4["price_cents"] is None

        # Y300 没有任何价格 → 整品询价
        assert by_sku["Y300"]["inquiry"] is True
        assert by_sku["Y300"]["price_cents"] is None

        assert db.unpriced_count(conn, aid) == 1      # 只有 Y300
    finally:
        conn.close()
