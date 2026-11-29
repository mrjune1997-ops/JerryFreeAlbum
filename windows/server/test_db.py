"""
数据层测试：改币种的事务语义与三种迁移方式。

重点验证
--------
1. 三种模式算得对（keep / convert / clear）
2. 交叉换算 USD→EUR 经人民币中转
3. 未定价（None）永远不会变成 0
4. 失败时整体 ROLLBACK，不留半截状态
5. 审计记录正确写入
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db


@pytest.fixture
def conn(tmp_path):
    p = tmp_path / "test.db"
    db.init_db(p)
    c = db.connect(p)
    yield c
    c.close()


def make_album(conn, cur="CNY", n=3, price=32800, with_unpriced=False):
    """建一个画册 + n 个产品。price 单位是分。"""
    with db.transaction(conn):
        aid = db.create_album(conn, "测试画册", cur, 15.0, now="2026-01-01T00:00:00")
        for i in range(n):
            cents = None if (with_unpriced and i == n - 1) else price
            conn.execute(
                "INSERT INTO products (album_id, sku, name, price_base_cents,"
                " price_override_cents, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (aid, f"SKU{i}", f"产品{i}", cents, None,
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
    return aid


def prices(conn, aid):
    rows = conn.execute(
        "SELECT price_base_cents FROM products WHERE album_id = ? ORDER BY id",
        (aid,),
    ).fetchall()
    return [r["price_base_cents"] for r in rows]


# ------------------------------------------------------------ keep

def test_keep_only_changes_symbol(conn):
    aid = make_album(conn, "CNY", n=3, price=32800)
    with db.transaction(conn):
        r = db.change_currency(conn, aid, "USD", "keep")

    assert prices(conn, aid) == [32800, 32800, 32800]
    assert db.get_album(conn, aid).base_currency == "USD"
    assert r["affected"] == 0          # 数字没变
    assert r["cleared"] == 0


# ------------------------------------------------------------ convert

def test_convert_cny_to_usd(conn):
    """328.00 CNY，牌价 665.45 → 328 / 6.6545 = 49.2894... → 49.29"""
    aid = make_album(conn, "CNY", n=1, price=32800)
    with db.transaction(conn):
        r = db.change_currency(conn, aid, "USD", "convert", rate_to=665.45)

    assert prices(conn, aid) == [4929]
    assert r["from_currency"] == "CNY"
    assert r["to_currency"] == "USD"


def test_convert_usd_to_cny(conn):
    """100.00 USD，牌价 665.45 → 100 × 6.6545 = 665.45"""
    aid = make_album(conn, "USD", n=1, price=10000)
    with db.transaction(conn):
        db.change_currency(conn, aid, "CNY", "convert", rate_from=665.45)

    assert prices(conn, aid) == [66545]


def test_convert_cross_currency_usd_to_eur(conn):
    """
    交叉换算必须经人民币中转。
    100 USD → 665.45 CNY → 665.45 / 7.3017 = 91.14 EUR
    若错误地直接用 rate_to 乘，会得到 100 × 7.3017 = 730.17 欧元，差 8 倍。
    """
    aid = make_album(conn, "USD", n=1, price=10000)
    with db.transaction(conn):
        r = db.change_currency(
            conn, aid, "EUR", "convert", rate_from=665.45, rate_to=730.17
        )

    assert prices(conn, aid) == [9114], "交叉换算必须经人民币中转"
    assert r["rate_from"] == 665.45
    assert r["rate_to"] == 730.17


def test_convert_requires_rate(conn):
    """convert 缺汇率必须整体拒绝，绝不做部分换算。"""
    aid = make_album(conn, "CNY", n=3, price=32800)
    with pytest.raises(db.MigrateError) as ei:
        with db.transaction(conn):
            db.change_currency(conn, aid, "USD", "convert")

    assert ei.value.code == "NO_RATE"
    # 事务已回滚，价格和币种都没变
    assert prices(conn, aid) == [32800, 32800, 32800]
    assert db.get_album(conn, aid).base_currency == "CNY"


def test_convert_rolls_back_on_partial_failure(conn):
    """
    事务中途失败 → 整体回滚。
    模拟方式：让 change_currency 成功后，外层故意抛错。
    """
    aid = make_album(conn, "CNY", n=5, price=32800)

    with pytest.raises(RuntimeError):
        with db.transaction(conn):
            db.change_currency(conn, aid, "USD", "convert", rate_to=665.45)
            raise RuntimeError("模拟写盘失败")

    # 5 个产品价格和画册币种都必须回到原样
    assert prices(conn, aid) == [32800] * 5
    assert db.get_album(conn, aid).base_currency == "CNY"
    # 审计记录也不该留下
    assert db.list_currency_changes(conn, aid) == []


# ------------------------------------------------------------ clear

def test_clear_empties_all_prices(conn):
    aid = make_album(conn, "CNY", n=3, price=32800)
    with db.transaction(conn):
        r = db.change_currency(conn, aid, "USD", "clear")

    assert prices(conn, aid) == [None, None, None]
    assert r["cleared"] == 3
    assert r["unpriced_after"] == 3


# ------------------------------------------------------------ 未定价

def test_unpriced_stays_none_in_all_modes(conn):
    """
    None 是「未定价」，不是 0 元。三种模式下都必须保持 None，
    否则会算出一个 0 元的报价发出去。
    """
    for mode, kw in [("keep", {}), ("convert", {"rate_to": 665.45}), ("clear", {})]:
        c = db.connect(conn.execute("PRAGMA database_list").fetchone()[2])
        aid = make_album(c, "CNY", n=2, price=32800, with_unpriced=True)
        with db.transaction(c):
            db.change_currency(c, aid, "USD", mode, **kw)
        ps = prices(c, aid)
        assert ps[-1] is None, f"{mode} 模式把未定价变成了 {ps[-1]}"
        c.close()


# ------------------------------------------------------------ 审计

def test_audit_record_written(conn):
    aid = make_album(conn, "CNY", n=2, price=32800)
    with db.transaction(conn):
        db.change_currency(
            conn, aid, "USD", "convert", rate_to=665.45, rate_field="cash_buy"
        )

    recs = db.list_currency_changes(conn, aid)
    assert len(recs) == 1
    r = recs[0]
    assert r["from_currency"] == "CNY"
    assert r["to_currency"] == "USD"
    assert r["mode"] == "convert"
    assert r["rate_field"] == "cash_buy"
    assert r["rate_value"] == 665.45
    assert r["affected"] == 2


# ------------------------------------------------------------ 参数校验

def test_same_currency_rejected(conn):
    aid = make_album(conn, "CNY", n=1)
    with pytest.raises(db.MigrateError) as ei:
        with db.transaction(conn):
            db.change_currency(conn, aid, "CNY", "keep")
    assert ei.value.code == "SAME_CURRENCY"


def test_bad_mode_rejected(conn):
    aid = make_album(conn, "CNY", n=1)
    with pytest.raises(db.MigrateError) as ei:
        with db.transaction(conn):
            db.change_currency(conn, aid, "USD", "whatever")
    assert ei.value.code == "BAD_MODE"


def test_no_album_rejected(conn):
    with pytest.raises(db.MigrateError) as ei:
        with db.transaction(conn):
            db.change_currency(conn, 99999, "USD", "keep")
    assert ei.value.code == "NO_ALBUM"


# ------------------------------------------------------------ 精度

def test_rounding_half_up(conn):
    """
    1.005 元这类边界必须按四舍五入进位到 1.01，不能用银行家舍入。
    这里用 100 分 = 1.00，牌价 99.0 → 1.00 / 0.99 = 1.0101... → 1.01
    """
    aid = make_album(conn, "CNY", n=1, price=100)
    with db.transaction(conn):
        db.change_currency(conn, aid, "USD", "convert", rate_to=99.0)
    assert prices(conn, aid) == [101]


def test_keep_preserves_override(conn):
    """keep 模式下单品覆盖价也要原样保留。"""
    with db.transaction(conn):
        aid = db.create_album(conn, "画册", "CNY", 0.0)
        conn.execute(
            "INSERT INTO products (album_id, sku, price_base_cents,"
            " price_override_cents, created_at, updated_at)"
            " VALUES (?, 'A', 32800, 40000, 'x', 'x')",
            (aid,),
        )
    with db.transaction(conn):
        db.change_currency(conn, aid, "USD", "keep")

    row = conn.execute(
        "SELECT price_base_cents, price_override_cents FROM products WHERE album_id = ?",
        (aid,),
    ).fetchone()
    assert row["price_base_cents"] == 32800
    assert row["price_override_cents"] == 40000


def test_conversion_round_trip_uses_exact_cny_price_anchors(conn):
    with db.transaction(conn):
        aid = db.create_album(conn, "人民币锚值", "CNY", 0)
        pid = db.create_product(conn, aid, "P-1", price_base_cents=10001)
        db.update_product_prices(conn, pid, price_override_cents=10003)
        db.update_product_pricing(conn, pid, {
            "pricing_mode": "lump_sum", "lump_type": "range",
            "lump_price_cents": 18001, "lump_min_cents": 20001,
            "lump_max_cents": 30003,
        })
        vid = db.create_variant(conn, pid, "H4", price_base_cents=4200,
                                price_override_cents=4301)
    original = {
        "product": tuple(conn.execute(
            "SELECT price_base_cents,price_override_cents,lump_price_cents,lump_min_cents,lump_max_cents "
            "FROM products WHERE id=?", (pid,)).fetchone()),
        "variant": tuple(conn.execute(
            "SELECT price_base_cents,price_override_cents FROM product_variants WHERE id=?",
            (vid,)).fetchone()),
    }
    with db.transaction(conn):
        db.change_currency(conn, aid, "USD", "convert", rate_to=718.0)
    with db.transaction(conn):
        db.change_currency(conn, aid, "EUR", "convert", rate_from=718.0, rate_to=730.17)
    with db.transaction(conn):
        db.change_currency(conn, aid, "CNY", "convert", rate_from=730.17)
    actual = {
        "product": tuple(conn.execute(
            "SELECT price_base_cents,price_override_cents,lump_price_cents,lump_min_cents,lump_max_cents "
            "FROM products WHERE id=?", (pid,)).fetchone()),
        "variant": tuple(conn.execute(
            "SELECT price_base_cents,price_override_cents FROM product_variants WHERE id=?",
            (vid,)).fetchone()),
    }
    assert actual == original


def test_editing_foreign_price_reanchors_only_that_price(conn):
    aid = make_album(conn, "CNY", n=1, price=10000)
    pid = conn.execute("SELECT id FROM products WHERE album_id=?", (aid,)).fetchone()[0]
    with db.transaction(conn):
        db.update_product_prices(conn, pid, price_override_cents=20000)
        db.change_currency(conn, aid, "USD", "convert", rate_to=500.0)
    with db.transaction(conn):
        db.update_product_prices(conn, pid, price_base_cents=2500)
    with db.transaction(conn):
        db.change_currency(conn, aid, "CNY", "convert", rate_from=500.0)
    row = conn.execute("SELECT price_base_cents,price_override_cents FROM products WHERE id=?", (pid,)).fetchone()
    assert tuple(row) == (12500, 20000)
    with db.transaction(conn):
        db.change_currency(conn, aid, "USD", "convert", rate_to=500.0)
    row = conn.execute("SELECT price_base_cents,price_override_cents FROM products WHERE id=?", (pid,)).fetchone()
    assert tuple(row) == (2500, 4000)


def test_schema_15_upgrade_backfills_cny_price_anchors(tmp_path):
    path = tmp_path / "schema15.db"
    conn = db.connect(path)
    with db.transaction(conn):
        aid = db.create_album(conn, "旧版画册", "CNY", 0)
        pid = db.create_product(conn, aid, "P-1", price_base_cents=12345)
        vid = db.create_variant(conn, pid, "H4", price_base_cents=6789)
    conn.close()

    legacy = db.sqlite3.connect(path)
    legacy.execute("DROP TABLE price_anchors")
    legacy.execute("PRAGMA user_version=15")
    legacy.commit()
    legacy.close()

    upgraded = db.connect(path)
    try:
        assert upgraded.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert upgraded.execute(
            "SELECT cny_cents FROM price_anchors WHERE owner_kind='product' AND owner_id=? AND field='price_base_cents'",
            (pid,),
        ).fetchone()[0] == 12345
        assert upgraded.execute(
            "SELECT cny_cents FROM price_anchors WHERE owner_kind='variant' AND owner_id=? AND field='price_base_cents'",
            (vid,),
        ).fetchone()[0] == 6789
        assert list(tmp_path.glob("schema15.db.bak-*"))
    finally:
        upgraded.close()
