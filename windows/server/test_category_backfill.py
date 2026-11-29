"""
品类回填的测试。

重点验证
--------
1. 只填空白品类，绝不覆盖已有值（人录的比自动拆的可信）
2. 拆不出品类的产品跳过，不硬编一个假分类
3. 回填后同一个品类只有一种写法（'LED 投光灯' 与 'LED投光灯' 合并）
4. 回填不置脏、不加版本号 —— 它不改任何产出内容
5. 幂等：连跑两次第二次没有任何改动
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, fx_api
from server.image_match import split_folder_name, normalize_category


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "bf.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "画册", "CNY", 0)
        rows = [
            # (sku, name, category) — 全部是画册 4 里真实的那种写法
            ("FL-200", "LED 投光灯 FL-200", ""),      # 名字里带空格
            ("FL-100", "LED 投光灯 FL-100", ""),
            ("GK-80",  "工矿灯 GK-80",      ""),
            ("SL-60",  "太阳能路灯 SL-60",  ""),
            ("XX-1",   "老产品",            ""),      # 拆不出型号
            ("YY-2",   "投光灯系列 YY-2",   "人工录的"),  # 已有品类，不许覆盖
        ]
        for sku, name, cat in rows:
            conn.execute(
                "INSERT INTO products (album_id, sku, name, category,"
                " price_base_cents, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (aid, sku, name, cat, 10000,
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
        conn.execute("UPDATE products SET dirty = 0 WHERE album_id = ?", (aid,))
    conn.close()
    return {"db": dbp, "album_id": aid}


def q(sql, args=()):
    c = db.connect()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def cats(album_id):
    return {r["sku"]: r["category"] for r in
            q("SELECT sku, category FROM products WHERE album_id=?", (album_id,))}


def revision(album_id):
    return q("SELECT revision FROM albums WHERE id=?", (album_id,))[0]["revision"]


# ------------------------------------------------------------ 归一化

def test_space_in_category_removed():
    """'LED 投光灯 FL-200' 和 'LED投光灯FL-200' 必须是同一个品类。"""
    a, _ = split_folder_name("LED 投光灯 FL-200")
    b, _ = split_folder_name("LED投光灯FL-200")
    assert a == b == "LED投光灯"


def test_no_sku_no_category():
    """拆不出型号就不能把整个名字当品类。"""
    assert split_folder_name("老产品") == ("", "")
    assert split_folder_name("产品3") == ("", "")
    assert split_folder_name("杂图") == ("", "")
    assert split_folder_name("") == ("", "")


def test_normalize_category_fullwidth():
    assert normalize_category("ＬＥＤ　投光灯") == "LED投光灯"


# ------------------------------------------------------------ 预览

def test_preview_counts(env):
    c = db.connect()
    try:
        res = db.preview_category_backfill(c, env["album_id"])
    finally:
        c.close()
    assert res["total"] == 6
    assert res["filled"] == 4          # FL-200/FL-100/GK-80/SL-60
    assert res["skipped_blank"] == 1   # 老产品
    assert res["skipped_has_cat"] == 1 # 投光灯系列 YY-2 已有品类


def test_preview_does_not_write(env):
    c = db.connect()
    try:
        db.preview_category_backfill(c, env["album_id"])
    finally:
        c.close()
    assert cats(env["album_id"])["FL-200"] == ""
    assert cats(env["album_id"])["FL-100"] == ""


def test_preview_lists_cannot_infer(env):
    c = db.connect()
    try:
        res = db.preview_category_backfill(c, env["album_id"])
    finally:
        c.close()
    assert [x["sku"] for x in res["cannot_infer"]] == ["XX-1"]


def test_preview_categories_after(env):
    """回填后的分布：LED投光灯 2、工矿灯 1、太阳能路灯 1、人工录的 1、未分类 1"""
    c = db.connect()
    try:
        res = db.preview_category_backfill(c, env["album_id"])
    finally:
        c.close()
    by = {x["category"]: x["count"] for x in res["categories_after"]}
    assert by.get("LED投光灯") == 2
    assert by.get("工矿灯") == 1
    assert by.get("太阳能路灯") == 1
    assert by.get("人工录的") == 1
    assert by.get("") == 1          # 老产品仍在未分类


def test_preview_no_split_category_leak(env):
    """'LED 投光灯' 不能作为独立品类出现在分布里。"""
    c = db.connect()
    try:
        res = db.preview_category_backfill(c, env["album_id"])
    finally:
        c.close()
    names = [x["category"] for x in res["categories_after"]]
    assert "LED 投光灯" not in names


# ------------------------------------------------------------ 执行

def test_apply_fills(env):
    c = db.connect()
    try:
        with db.transaction(c):
            res = db.apply_category_backfill(c, env["album_id"])
    finally:
        c.close()
    assert res["filled"] == 4
    by = cats(env["album_id"])
    assert by["FL-200"] == "LED投光灯"
    assert by["FL-100"] == "LED投光灯"
    assert by["GK-80"] == "工矿灯"
    assert by["SL-60"] == "太阳能路灯"


def test_apply_never_overwrites(env):
    """已有品类是人确认过的，自动拆名没有资格覆盖它。"""
    c = db.connect()
    try:
        with db.transaction(c):
            db.apply_category_backfill(c, env["album_id"])
    finally:
        c.close()
    assert cats(env["album_id"])["YY-2"] == "人工录的"


def test_apply_leaves_blank_alone(env):
    c = db.connect()
    try:
        with db.transaction(c):
            db.apply_category_backfill(c, env["album_id"])
    finally:
        c.close()
    assert cats(env["album_id"])["XX-1"] == ""


def test_apply_no_dirty_no_revision(env):
    """回填不改产出内容，不该让整册变成「未打包」。"""
    rev_before = revision(env["album_id"])
    c = db.connect()
    try:
        with db.transaction(c):
            db.apply_category_backfill(c, env["album_id"])
    finally:
        c.close()
    assert revision(env["album_id"]) == rev_before
    dirty = {r["sku"]: r["dirty"] for r in
             q("SELECT sku, dirty FROM products WHERE album_id=?", (env["album_id"],))}
    assert all(v == 0 for v in dirty.values()), dirty


def test_apply_idempotent(env):
    c = db.connect()
    try:
        with db.transaction(c):
            first = db.apply_category_backfill(c, env["album_id"])
        with db.transaction(c):
            second = db.apply_category_backfill(c, env["album_id"])
    finally:
        c.close()
    assert first["filled"] == 4
    assert second["filled"] == 0


def test_preview_matches_apply(env):
    c = db.connect()
    try:
        pre = db.preview_category_backfill(c, env["album_id"])
        with db.transaction(c):
            db.apply_category_backfill(c, env["album_id"])
    finally:
        c.close()
    by = cats(env["album_id"])
    for it in pre["items"]:
        assert by[it["sku"]] == it["category"]


# ------------------------------------------------------------ HTTP 层

def test_api_preview(env):
    r = fx_api.album_category_backfill_preview(env["album_id"])
    assert r["ok"] is True
    assert r["filled"] == 4


def test_api_backfill(env):
    r = fx_api.album_category_backfill(env["album_id"], fx_api.BackfillIn())
    assert r["ok"] is True
    assert r["filled"] == 4
    # 回填之后再调一次品类清单，应该只有 4 个真品类 + 未分类
    idx = fx_api.album_categories(env["album_id"])["categories"]
    names = [x["category"] for x in idx]
    assert "LED投光灯" in names
    assert "LED 投光灯" not in names


def test_backfill_route_not_swallowed():
    """backfill 不能被 /categories/{category}/raise 的路径匹配吃掉。"""
    paths = fx_api.route_paths()
    assert "/api/albums/{album_id}/categories/backfill" in paths
    assert "/api/albums/{album_id}/categories/backfill/preview" in paths
