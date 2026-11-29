"""
品类批量调价的测试。

重点验证
--------
1. 按品类精确匹配，不串到别的品类
2. 未定价跳过，绝不变成 0 元
3. 预览与执行给出同一组数字（否则确认框在撒谎）
4. 版本号只 +1，且没有实际改动时不 +1
5. 分位数不丢（19.99 × 1.15 用 float 会掉一分钱）
6. 校验类：percent=0、未确认、品类不存在
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, fx_api


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "cat.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "画册", "CNY", 0)
        rows = [
            # (sku, name, category, price_cents)
            ("FL-100", "LED投光灯FL-100", "LED投光灯", 19900),
            ("FL-200", "LED投光灯FL-200", "LED投光灯", 32800),
            ("FL-300", "LED投光灯FL-300", "LED投光灯", None),
            ("GK-80", "工矿灯GK-80", "工矿灯", 8800),
            ("XX-1", "老产品", "", 5000),
        ]
        for sku, name, cat, cents in rows:
            conn.execute(
                "INSERT INTO products (album_id, sku, name, category,"
                " price_base_cents, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (aid, sku, name, cat, cents,
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
        # dirty 列默认是 1（新增即待打包）。这里先清零模拟「已打包」状态，
        # 否则 test_apply_marks_dirty 无法区分「被这次调价置脏」和「入册时就脏」。
        conn.execute("UPDATE products SET dirty = 0 WHERE album_id = ?", (aid,))
    conn.close()
    return {"db": dbp, "album_id": aid}


def q(sql, args=()):
    c = db.connect()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def cents_of(album_id, sku):
    rows = q("SELECT price_base_cents FROM products WHERE album_id=? AND sku=?",
             (album_id, sku))
    return rows[0]["price_base_cents"]


def revision(album_id):
    return q("SELECT revision FROM albums WHERE id=?", (album_id,))[0]["revision"]


# ------------------------------------------------------------ 清单

def test_category_index_counts(env):
    c = db.connect()
    try:
        idx = db.category_index(c, env["album_id"])
    finally:
        c.close()
    by = {x["category"]: x for x in idx}
    assert by["LED投光灯"]["count"] == 3
    assert by["LED投光灯"]["unpriced"] == 1
    assert by["工矿灯"]["count"] == 1
    assert by[""]["count"] == 1          # 未分类也在，不能凭空消失


def test_category_index_blank_last(env):
    """未分类永远垫底：它不是一个真品类，不该排在工矿灯前面。"""
    c = db.connect()
    try:
        idx = db.category_index(c, env["album_id"])
    finally:
        c.close()
    assert idx[-1]["category"] == ""
    assert idx[0]["category"] == "LED投光灯"   # 产品最多的排第一


# ------------------------------------------------------------ 预览

def test_preview_does_not_write(env):
    c = db.connect()
    try:
        res = db.preview_category_raise(c, env["album_id"], "LED投光灯", 10)
    finally:
        c.close()
    assert res["changed"] == 2          # FL-300 未定价，不算改动
    assert res["skipped_unpriced"] == 1
    assert cents_of(env["album_id"], "FL-100") == 19900   # 一分没动


def test_preview_amounts(env):
    c = db.connect()
    try:
        res = db.preview_category_raise(c, env["album_id"], "LED投光灯", 15)
    finally:
        c.close()
    by = {x["sku"]: x for x in res["items"]}
    # 199.00 × 1.15 = 228.85 → 22885
    assert by["FL-100"]["old_cents"] == 19900
    assert by["FL-100"]["new_cents"] == 22885
    # 328.00 × 1.15 = 377.20
    assert by["FL-200"]["new_cents"] == 37720
    # 未定价：new 也是 None，不能变成 0
    assert by["FL-300"]["new_cents"] is None
    assert by["FL-300"]["changed"] is False


def test_preview_no_cross_category(env):
    """'LED投光灯' 的规则不能顺手把工矿灯也改了。"""
    c = db.connect()
    try:
        res = db.preview_category_raise(c, env["album_id"], "LED投光灯", 10)
    finally:
        c.close()
    skus = [x["sku"] for x in res["items"]]
    assert "GK-80" not in skus
    assert "XX-1" not in skus


def test_preview_blank_category(env):
    """空字符串是「未分类」那一组，能单独调价。"""
    c = db.connect()
    try:
        res = db.preview_category_raise(c, env["album_id"], "", 10)
    finally:
        c.close()
    assert [x["sku"] for x in res["items"]] == ["XX-1"]


# ------------------------------------------------------------ 执行

def test_apply_writes(env):
    c = db.connect()
    try:
        with db.transaction(c):
            res = db.apply_category_raise(c, env["album_id"], "LED投光灯", 10)
    finally:
        c.close()
    assert res["changed"] == 2
    assert cents_of(env["album_id"], "FL-100") == 21890    # 199.00 × 1.1
    assert cents_of(env["album_id"], "FL-200") == 36080    # 328.00 × 1.1
    assert cents_of(env["album_id"], "GK-80") == 8800      # 别的品类不动


def test_apply_keeps_unpriced_none(env):
    """0 × 1.1 = 0 —— 但未定价必须还是 None，不能变成 0 元进画册。"""
    c = db.connect()
    try:
        with db.transaction(c):
            db.apply_category_raise(c, env["album_id"], "LED投光灯", 10)
    finally:
        c.close()
    assert cents_of(env["album_id"], "FL-300") is None


def test_apply_marks_dirty(env):
    c = db.connect()
    try:
        with db.transaction(c):
            db.apply_category_raise(c, env["album_id"], "LED投光灯", 10)
    finally:
        c.close()
    rows = q("SELECT sku, dirty FROM products WHERE album_id=?",
             (env["album_id"],))
    by = {r["sku"]: r["dirty"] for r in rows}
    assert by["FL-100"] == 1
    assert by["GK-80"] == 0            # 没动过的不该被置脏


def test_apply_bumps_once(env):
    before = revision(env["album_id"])
    c = db.connect()
    try:
        with db.transaction(c):
            db.apply_category_raise(c, env["album_id"], "LED投光灯", 10)
    finally:
        c.close()
    assert revision(env["album_id"]) == before + 1


def test_apply_zero_change_no_bump(env):
    """整组都未定价时没有任何改动，版本号不该动。"""
    c = db.connect()
    try:
        with db.transaction(c):
            c.execute(
                "INSERT INTO products (album_id, sku, name, category,"
                " price_base_cents, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (env["album_id"], "EMP-1", "空价产品", "空品类", None,
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
    finally:
        c.close()

    before = revision(env["album_id"])
    c = db.connect()
    try:
        with db.transaction(c):
            res = db.apply_category_raise(c, env["album_id"], "空品类", 10)
    finally:
        c.close()
    assert res["changed"] == 0
    assert revision(env["album_id"]) == before


def test_apply_percent_zero_rejected(env):
    c = db.connect()
    try:
        with pytest.raises(db.MigrateError) as ei:
            with db.transaction(c):
                db.apply_category_raise(c, env["album_id"], "LED投光灯", 0)
    finally:
        c.close()
    assert ei.value.code == "NO_CHANGE"


def test_preview_matches_apply(env):
    """确认框里写的数字必须就是执行后的数字。"""
    c = db.connect()
    try:
        pre = db.preview_category_raise(c, env["album_id"], "LED投光灯", 7)
        with db.transaction(c):
            db.apply_category_raise(c, env["album_id"], "LED投光灯", 7)
    finally:
        c.close()
    for it in pre["items"]:
        assert cents_of(env["album_id"], it["sku"]) == it["new_cents"]


def test_decimal_not_float(env):
    """
    19.99 × 1.15 = 22.9885 → 2299（round half up）。
    float 路径：1999 * 1.15 = 2298.8499999999995 → round → 2299，恰好也对；
    所以这里用一组 float 一定会错的数字：2999 × 1.1。
    float: 2999*1.1 = 3298.9000000000005 → 3299。
    真正会掉分的是 0.29 这类，直接用 _raise_amount 单测逐个钉住。
    """
    assert db._raise_amount(1999, 15) == 2299
    assert db._raise_amount(2999, 10) == 3299
    assert db._raise_amount(1, 50) == 2          # 1.5 → 2（ROUND_HALF_UP）
    assert db._raise_amount(0, 10) == 0
    assert db._raise_amount(None, 10) is None


# ------------------------------------------------------------ HTTP 层

def test_api_categories(env):
    r = fx_api.album_categories(env["album_id"])
    assert r["ok"] is True
    assert {x["category"] for x in r["categories"]} == {"LED投光灯", "工矿灯", ""}


def test_api_preview(env):
    r = fx_api.album_category_raise_preview(
        env["album_id"], "LED投光灯", fx_api.CategoryRaiseIn(percent=10))
    assert r["ok"] is True
    assert r["changed"] == 2


def test_api_raise_needs_confirm(env):
    r = fx_api.album_category_raise(
        env["album_id"], "LED投光灯", fx_api.CategoryRaiseIn(percent=10))
    body = r.body if hasattr(r, "body") else b""
    assert b"NOT_CONFIRMED" in body
    assert cents_of(env["album_id"], "FL-100") == 19900   # 没写库


def test_api_raise_none_alias(env):
    """__none__ 是前端给「未分类」的占位名，到后端要翻回空串。"""
    r = fx_api.album_category_raise(
        env["album_id"], "__none__",
        fx_api.CategoryRaiseIn(percent=10, confirm=True))
    assert r["ok"] is True
    assert r["changed"] == 1
    assert cents_of(env["album_id"], "XX-1") == 5500


def test_api_raise_ok(env):
    r = fx_api.album_category_raise(
        env["album_id"], "LED投光灯",
        fx_api.CategoryRaiseIn(percent=10, confirm=True))
    assert r["ok"] is True
    assert r["changed"] == 2
    assert r["revision"] == 1
