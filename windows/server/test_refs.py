"""
跨画册产品引用（1.3.0 包装盒模块）与画册类型。

覆盖三件容易错的事：

1. **金额按源画册算**。包装盒画册定了 15%，灯画册定 10%，
   同一款灯在两边的对外价必须不同 —— 引用的是产品行，不是它的价。
2. **引用不是复制**。改源产品的价，包装盒画册里读到的价跟着变；
   删源产品，引用自动消失（级联），不会留一个点不开的空行。
3. **引用不进打包产物、不递增 revision**。需求写明「非出表必要」，
   增删引用不该让用户重打一个 90MB 的包。

为什么这些测试都要自己建两本画册
-------------------------------
只建一本时，「按源画册规则算」这条根本测不出来：两本规则一样，
用谁的都对，测试会永远绿。
"""

from __future__ import annotations

import pytest

from . import db


@pytest.fixture()
def two_albums(tmp_path, monkeypatch):
    """一本灯画册（10% 规则）+ 一本包装盒画册（15% 规则）。"""
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "album.db")
    conn = db.connect()
    try:
        with db.transaction(conn):
            lamp_id = db.create_album(conn, "灯具", "CNY", rule_percent=10)
            box_id = db.create_album(conn, "包装盒", "CNY", rule_percent=15)
            pid = db.create_product(conn, lamp_id, "FL-200",
                                    name="LED投光灯", price_base_cents=100000)
        yield conn, lamp_id, box_id, pid
    finally:
        conn.close()


def test_new_album_is_normal_kind(two_albums):
    conn, lamp_id, box_id, _pid = two_albums
    assert db.album_kind(conn, lamp_id) == "normal"
    assert db.album_summary(conn, lamp_id)["kind"] == "normal"


def test_set_album_kind_roundtrip(two_albums):
    conn, _lamp, box_id, _pid = two_albums
    with db.transaction(conn):
        db.set_album_kind(conn, box_id, "packaging")
    assert db.album_kind(conn, box_id) == "packaging"

    with db.transaction(conn):
        db.set_album_kind(conn, box_id, "normal")
    assert db.album_kind(conn, box_id) == "normal"


def test_set_album_kind_rejects_unknown(two_albums):
    conn, _lamp, box_id, _pid = two_albums
    with pytest.raises(db.MigrateError) as ei:
        db.set_album_kind(conn, box_id, "carton")
    assert ei.value.code == "BAD_KIND"


def test_album_kind_does_not_bump_revision(two_albums):
    """类型只决定界面入口，不改变打包内容。"""
    conn, _lamp, box_id, _pid = two_albums
    before = db.album_summary(conn, box_id)["revision"]
    with db.transaction(conn):
        db.set_album_kind(conn, box_id, "packaging")
    assert db.album_summary(conn, box_id)["revision"] == before


def test_ref_price_uses_source_album_rule(two_albums):
    """
    灯画册 10%：100000 → 110000。盒画册 15% 不该参与。
    这条是「引用而非复制」的核心断言。
    """
    conn, _lamp, box_id, pid = two_albums
    with db.transaction(conn):
        db.add_refs(conn, box_id, [pid])

    refs = db.list_refs(conn, box_id)
    assert len(refs) == 1
    row = refs[0]
    assert row["final_cents"] == 110000          # 100000 × 1.10
    assert row["rule_percent"] == 10             # 报的是源册规则
    assert row["src_album_name"] == "灯具"
    assert row["unpriced"] is False


def test_ref_does_not_copy_price(two_albums):
    """改源产品的价，盒画册里读到的价立刻跟着变 —— 没有第二份数字。"""
    conn, _lamp, box_id, pid = two_albums
    with db.transaction(conn):
        db.add_refs(conn, box_id, [pid])

    with db.transaction(conn):
        db.update_product_prices(conn, pid, price_base_cents=200000)

    assert db.list_refs(conn, box_id)[0]["final_cents"] == 220000


def test_ref_cascades_on_product_delete(two_albums):
    conn, _lamp, box_id, pid = two_albums
    with db.transaction(conn):
        db.add_refs(conn, box_id, [pid])

    with db.transaction(conn):
        db.delete_product(conn, pid)

    assert db.list_refs(conn, box_id) == []


def test_add_refs_is_idempotent(two_albums):
    conn, _lamp, box_id, pid = two_albums
    with db.transaction(conn):
        first = db.add_refs(conn, box_id, [pid])
    with db.transaction(conn):
        second = db.add_refs(conn, box_id, [pid])

    assert first["added"] == [pid]
    assert second["added"] == []
    assert second["skipped"] == [pid]
    assert len(db.list_refs(conn, box_id)) == 1


def test_add_refs_rejects_own_album_product(two_albums):
    """自己册里的产品不需要引用 —— 它本来就在册里。"""
    conn, lamp_id, _box, pid = two_albums
    with pytest.raises(db.MigrateError) as ei:
        db.add_refs(conn, lamp_id, [pid])
    assert ei.value.code == "REF_SELF_ALBUM"


def test_add_refs_rejects_missing_product(two_albums):
    conn, _lamp, box_id, _pid = two_albums
    with pytest.raises(db.MigrateError) as ei:
        db.add_refs(conn, box_id, [99999])
    assert ei.value.code == "NO_PRODUCT"


def test_add_refs_validates_before_writing(two_albums):
    """
    一批里混着合法与非法 id 时，必须一行都不写。

    add_refs 会被脚本无事务直接调用，边插边校验会留下半批数据。
    """
    conn, _lamp, box_id, pid = two_albums
    with pytest.raises(db.MigrateError):
        db.add_refs(conn, box_id, [pid, 99999])
    assert db.list_refs(conn, box_id) == []


def test_remove_ref_is_idempotent(two_albums):
    conn, _lamp, box_id, pid = two_albums
    with db.transaction(conn):
        db.add_refs(conn, box_id, [pid])

    with db.transaction(conn):
        r1 = db.remove_ref(conn, box_id, pid)
    with db.transaction(conn):
        r2 = db.remove_ref(conn, box_id, pid)

    assert r1["changed"] == 1
    assert r2["changed"] == 0        # 再删一次不是错误


def test_clear_refs(two_albums):
    conn, lamp_id, box_id, pid = two_albums
    with db.transaction(conn):
        pid2 = db.create_product(conn, lamp_id, "FL-300",
                                 name="LED路灯", price_base_cents=50000)
        db.add_refs(conn, box_id, [pid, pid2])
    assert len(db.list_refs(conn, box_id)) == 2

    with db.transaction(conn):
        res = db.clear_refs(conn, box_id)
    assert res["cleared"] == 2
    assert db.list_refs(conn, box_id) == []


def test_refs_do_not_bump_revision(two_albums):
    """引用不进打包产物，增删不该把「已打包」弄脏。"""
    conn, _lamp, box_id, pid = two_albums
    before = db.album_summary(conn, box_id)["revision"]
    with db.transaction(conn):
        db.add_refs(conn, box_id, [pid])
    assert db.album_summary(conn, box_id)["revision"] == before


def test_refs_do_not_affect_product_count(two_albums):
    """
    album_summary 的 product_count 只数本册产品。

    若把引用也算进去，包装盒画册会显示「3 个产品」，点进去只有 1 个 ——
    用户会以为产品丢了。
    """
    conn, _lamp, box_id, pid = two_albums
    before = db.album_summary(conn, box_id)["product_count"]
    with db.transaction(conn):
        db.add_refs(conn, box_id, [pid])
    assert db.album_summary(conn, box_id)["product_count"] == before == 0


def test_refs_do_not_affect_unpriced_count(two_albums):
    """被引用产品的未定价状态属于源画册，不该算在盒画册头上。"""
    conn, lamp_id, box_id, _pid = two_albums
    with db.transaction(conn):
        naked = db.create_product(conn, lamp_id, "FL-900", name="无价产品")
        db.add_refs(conn, box_id, [naked])

    assert db.album_summary(conn, box_id)["unpriced_count"] == 0
    assert db.album_summary(conn, lamp_id)["unpriced_count"] == 1


def test_ref_candidates_exclude_own_album(two_albums):
    conn, lamp_id, box_id, pid = two_albums
    with db.transaction(conn):
        db.create_product(conn, box_id, "BOX-1", name="外箱",
                          price_base_cents=3000)

    rows = db.ref_candidates(conn, box_id)
    ids = [r["id"] for r in rows]
    assert pid in ids
    assert all(r["album_id"] != box_id for r in rows)
    assert len(rows) == 1            # 盒画册自己的 BOX-1 不出现


def test_ref_candidates_search(two_albums):
    conn, lamp_id, _box, _pid = two_albums
    with db.transaction(conn):
        db.create_product(conn, lamp_id, "FL-777", name="庭院灯",
                          price_base_cents=20000)

    assert len(db.ref_candidates(conn, _box, q="庭院")) == 1
    assert len(db.ref_candidates(conn, _box, q="FL-200")) == 1
    assert db.ref_candidates(conn, _box, q="不存在的东西") == []


def test_ref_candidates_report_source_rule(two_albums):
    conn, _lamp, box_id, pid = two_albums
    rows = db.ref_candidates(conn, box_id)
    row = next(r for r in rows if r["id"] == pid)
    assert row["final_cents"] == 110000      # 源册 10%
    assert row["album_name"] == "灯具"


def test_refs_keep_insertion_order(two_albums):
    conn, lamp_id, box_id, pid = two_albums
    with db.transaction(conn):
        second = db.create_product(conn, lamp_id, "FL-300", name="路灯",
                                   price_base_cents=50000)
        db.add_refs(conn, box_id, [second, pid])

    refs = db.list_refs(conn, box_id)
    assert [r["product_id"] for r in refs] == [second, pid]
