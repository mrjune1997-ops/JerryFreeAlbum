"""
打包状态与未打包变更追踪的测试。

为什么这块必须有测试
--------------------
「未打包变更数」算错的后果不是界面难看，而是业务事故：
  - 少算 → 用户以为已是最新，把改过的画册拿旧包发出去
  - 多算 → 用户反复打包，浪费时间也可能覆盖掉正在用的版本
这类 bug 在界面上几乎看不出来，只能靠测试守住。

验证重点
--------
1. 新建产品默认是脏的（还没打包过）
2. 打包后脏标记清零，状态变 packed
3. 打包后任何改动都会重新变脏
4. 改币种会让整册变脏（即使 keep 模式数字没变，币种符号变了）
5. revision 单调递增
6. 老库缺列时能自动补
"""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def add_products(conn, album_id, prices):
    ids = []
    with db.transaction(conn):
        for i, p in enumerate(prices):
            cur = conn.execute(
                "INSERT INTO products (album_id, sku, name, price_base_cents,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, 'x', 'x')",
                (album_id, f"S{i}", f"产品{i}", p),
            )
            ids.append(int(cur.lastrowid))
        db.bump_revision(conn, album_id)
    return ids


def make_album(conn, cur="CNY", prices=(32800, 128800)):
    with db.transaction(conn):
        aid = db.create_album(conn, "测试画册", cur, 15.0)
    ids = add_products(conn, aid, list(prices))
    return aid, ids


# ------------------------------------------------------------ 初始状态

def test_new_album_is_never_packed(conn):
    aid, _ = make_album(conn)
    s = db.album_summary(conn, aid)
    assert s["pack_state"] == "never"
    assert s["packed_revision"] == -1
    assert s["dirty_count"] == 2
    assert s["product_count"] == 2


def test_new_products_default_dirty(conn):
    """新建产品默认是脏的——它还没进入任何一个包。"""
    aid, ids = make_album(conn)
    rows = conn.execute(
        "SELECT dirty FROM products WHERE album_id = ?", (aid,)
    ).fetchall()
    assert all(r["dirty"] == 1 for r in rows)


# ------------------------------------------------------------ 打包

def test_pack_clears_dirty(conn):
    aid, _ = make_album(conn)
    with db.transaction(conn):
        db.mark_packed(conn, aid, product_count=2, size_bytes=1024)

    s = db.album_summary(conn, aid)
    assert s["pack_state"] == "packed"
    assert s["dirty_count"] == 0
    assert s["packed_at"] is not None


def test_edit_after_pack_marks_dirty_again(conn):
    """打包后改一个产品，状态必须立刻回到 dirty。"""
    aid, ids = make_album(conn)
    with db.transaction(conn):
        db.mark_packed(conn, aid, product_count=2)
    assert db.album_summary(conn, aid)["pack_state"] == "packed"

    with db.transaction(conn):
        db.update_product_prices(conn, ids[0], price_base_cents=99900)

    s = db.album_summary(conn, aid)
    assert s["pack_state"] == "dirty"
    assert s["dirty_count"] == 1, "只有被改的那一个该变脏"


def test_visibility_toggle_marks_dirty(conn):
    aid, ids = make_album(conn)
    with db.transaction(conn):
        db.mark_packed(conn, aid, product_count=2)
    with db.transaction(conn):
        db.update_product_prices(conn, ids[1], price_visible=False)
    assert db.album_summary(conn, aid)["dirty_count"] == 1


def test_clear_override_marks_dirty(conn):
    """
    清空覆盖价必须能生效。
    如果只用 price_override_cents=None 表示「不改」，
    覆盖价就永远删不掉——所以专门有 clear_override 开关。
    """
    aid, ids = make_album(conn)
    with db.transaction(conn):
        db.update_product_prices(conn, ids[0], price_override_cents=40000)
    row = conn.execute(
        "SELECT price_override_cents FROM products WHERE id = ?", (ids[0],)
    ).fetchone()
    assert row["price_override_cents"] == 40000

    with db.transaction(conn):
        db.mark_packed(conn, aid, product_count=2)
    with db.transaction(conn):
        db.update_product_prices(conn, ids[0], clear_override=True)

    row = conn.execute(
        "SELECT price_override_cents FROM products WHERE id = ?", (ids[0],)
    ).fetchone()
    assert row["price_override_cents"] is None
    assert db.album_summary(conn, aid)["pack_state"] == "dirty"


# ------------------------------------------------------------ 改币种

def test_currency_change_marks_whole_album_dirty(conn):
    """改币种影响整册产出，即使 keep 模式下数字没变。"""
    aid, _ = make_album(conn)
    with db.transaction(conn):
        db.mark_packed(conn, aid, product_count=2)
    assert db.album_summary(conn, aid)["dirty_count"] == 0

    with db.transaction(conn):
        db.change_currency(conn, aid, "USD", "keep")

    s = db.album_summary(conn, aid)
    assert s["dirty_count"] == 2, "keep 模式币种符号变了，整册都该变脏"
    assert s["pack_state"] == "dirty"


def test_currency_change_bumps_revision(conn):
    aid, _ = make_album(conn)
    before = db.album_summary(conn, aid)["revision"]
    with db.transaction(conn):
        db.change_currency(conn, aid, "USD", "keep")
    after = db.album_summary(conn, aid)["revision"]
    assert after > before


# ------------------------------------------------------------ revision

def test_revision_monotonic(conn):
    aid, ids = make_album(conn)
    seen = [db.album_summary(conn, aid)["revision"]]
    for _ in range(3):
        with db.transaction(conn):
            db.update_product_prices(conn, ids[0], price_base_cents=10000)
        seen.append(db.album_summary(conn, aid)["revision"])
    assert seen == sorted(seen), f"revision 必须单调递增，实际 {seen}"
    assert len(set(seen)) == len(seen), f"每次改动都该+1，实际 {seen}"


def test_pack_records_revision_at_pack_time(conn):
    """packed_revision 记的是打包那一刻的版本号，之后改动不影响它。"""
    aid, ids = make_album(conn)
    rev_at_pack = db.album_summary(conn, aid)["revision"]
    with db.transaction(conn):
        db.mark_packed(conn, aid, product_count=2)

    with db.transaction(conn):
        db.update_product_prices(conn, ids[0], price_base_cents=1)

    s = db.album_summary(conn, aid)
    assert s["packed_revision"] == rev_at_pack
    assert s["revision"] > s["packed_revision"]


# ------------------------------------------------------------ 打包记录

def test_blocked_pack_recorded_but_not_counted_as_packed(conn):
    """
    被拦下的打包也要留记录，但不能算「已打包」。
    否则用户会看到一个从没生成成功的包被标成已打包。
    """
    aid, _ = make_album(conn)
    with db.transaction(conn):
        db.record_blocked_pack(
            conn, aid,
            blockers=[{"type": "UNPRICED", "message": "有产品未定价"}],
            product_count=2,
        )

    s = db.album_summary(conn, aid)
    assert s["pack_state"] == "never", "拦下的打包不能算已打包"

    recs = db.list_pack_records(conn, aid)
    assert len(recs) == 1
    assert recs[0]["blocked"] == 1
    assert "UNPRICED" in recs[0]["blockers"]


def test_pack_record_written(conn):
    aid, _ = make_album(conn)
    with db.transaction(conn):
        db.mark_packed(conn, aid, product_count=2, size_bytes=2048)
    recs = db.list_pack_records(conn, aid)
    assert len(recs) == 1
    assert recs[0]["blocked"] == 0
    assert recs[0]["size_bytes"] == 2048


# ------------------------------------------------------------ 列表

def test_list_albums_orders_by_updated(conn):
    with db.transaction(conn):
        a1 = db.create_album(conn, "旧画册", "CNY", now="2026-01-01T00:00:00")
        a2 = db.create_album(conn, "新画册", "USD", now="2026-06-01T00:00:00")

    rows = db.list_albums(conn)
    assert [r["id"] for r in rows] == [a2, a1], "最近更新的排前面"


def test_list_albums_includes_counts(conn):
    aid, _ = make_album(conn, prices=(32800, None, 5600))
    rows = db.list_albums(conn)
    r = [x for x in rows if x["id"] == aid][0]
    assert r["product_count"] == 3
    assert r["unpriced_count"] == 1
    assert r["base_currency"] == "CNY"


def test_empty_album_counts_zero(conn):
    """没有产品的画册不能因为 LEFT JOIN 返回 NULL 而崩。"""
    with db.transaction(conn):
        aid = db.create_album(conn, "空画册", "CNY")
    s = db.album_summary(conn, aid)
    assert s["product_count"] == 0
    assert s["unpriced_count"] == 0
    assert s["dirty_count"] == 0


# ------------------------------------------------------------ 老库升级

def test_migration_adds_missing_columns(tmp_path):
    """
    模拟一个老版本库：albums 没有 revision / packed_revision，
    products 没有 dirty。connect() 必须自动补上，不能报错。
    """
    p = tmp_path / "old.db"
    raw = sqlite3.connect(str(p))
    raw.executescript("""
        CREATE TABLE albums (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            base_currency TEXT NOT NULL,
            rule_percent REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            album_id INTEGER NOT NULL,
            sku TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            price_base_cents INTEGER,
            price_override_cents INTEGER,
            price_visible INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO albums (name, base_currency, rule_percent, created_at, updated_at)
          VALUES ('老画册', 'CNY', 0, 'x', 'x');
        INSERT INTO products (album_id, sku, price_base_cents, created_at, updated_at)
          VALUES (1, 'A', 32800, 'x', 'x');
    """)
    raw.commit()
    raw.close()

    c = db.connect(p)          # 这里应自动补列
    try:
        cols = {r["name"] for r in
                c.execute("PRAGMA table_info(albums)").fetchall()}
        assert "revision" in cols
        assert "packed_revision" in cols

        pcols = {r["name"] for r in
                 c.execute("PRAGMA table_info(products)").fetchall()}
        assert "dirty" in pcols

        s = db.album_summary(c, 1)
        assert s["pack_state"] == "never"
        assert s["product_count"] == 1
    finally:
        c.close()


def test_migration_idempotent(tmp_path):
    """反复 connect 不该重复加列或报错。"""
    p = tmp_path / "t.db"
    for _ in range(3):
        c = db.connect(p)
        c.close()
    c = db.connect(p)
    try:
        cols = [r["name"] for r in
                c.execute("PRAGMA table_info(albums)").fetchall()]
        assert cols.count("revision") == 1
    finally:
        c.close()
