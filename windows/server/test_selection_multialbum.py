"""Desktop selections can mix albums and keep bound rows together."""
import json
import sqlite3
from pathlib import Path

import pytest

from server import album_archive, card, customers, db, export_locale, export_view
from server import quote, selection_api as api, selection_fx, sheet


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "library.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", db_path)
    monkeypatch.setattr(selection_fx, "data_root", lambda: tmp_path)
    conn = db.connect(db_path)
    with db.transaction(conn):
        main = db.create_album(conn, "灯具", "CNY", 0)
        packaging = db.create_album(conn, "包装", "CNY", 20)
        lamp = db.create_product(conn, main, "L-1", "工作灯", 10000,
                                 spec={"功率": "60W"})
        box = db.create_product(conn, packaging, "B-1", "纸箱", 5000,
                                spec={"材质": "瓦楞纸"})
        insert = db.create_product(conn, packaging, "B-2", "泡沫垫", 2500,
                                   spec={"材质": "EPE"})
        sid = db.create_selection(conn, main, "混合选品")
        db.update_selection(conn, sid, currency="USD", fx_rate=8)
    conn.close()
    return {"path": db_path, "dir": tmp_path, "main": main,
            "packaging": packaging, "lamp": lamp, "box": box,
            "insert": insert, "sid": sid}


def body(result):
    return json.loads(result.body) if hasattr(result, "body") else result


def test_cross_album_item_uses_source_rule_currency_and_specs(env):
    added = body(api.selection_item_add(env["sid"], api.SelectionItemIn(
        product_id=env["box"], qty=2)))
    assert added["ok"] is True
    item = added["items"][0]
    # 50 CNY × the source album's 20% rule = 60 CNY = 7.50 USD.
    assert item["unit_price_cents"] == 750
    assert item["current_unit_price_cents"] == 750
    assert item["source_album_id"] == env["packaging"]
    assert item["source_album_name"] == "包装"
    assert item["spec"] == {"材质": "瓦楞纸"}
    assert item["subtotal_cents"] == 1500

    conn = db.connect(env["path"])
    try:
        row = conn.execute("SELECT source_currency,source_unit_cents FROM selection_items WHERE id=?",
                           (item["id"],)).fetchone()
        assert tuple(row) == ("CNY", 6000)
    finally:
        conn.close()


def test_binding_groups_survive_detail_and_unbind_cleanly(env):
    body(api.selection_item_add(env["sid"], api.SelectionItemIn(product_id=env["box"])))
    body(api.selection_item_add(env["sid"], api.SelectionItemIn(product_id=env["lamp"])))
    b = body(api.selection_item_add(env["sid"], api.SelectionItemIn(product_id=env["insert"])))
    ids = [it["id"] for it in b["items"]]
    bound = body(api.selection_bind(env["sid"], api.SelectionBindIn(
        item_ids=[ids[0], ids[2]])))
    grouped = [it["product_name"] for it in bound["items"]]
    assert len({it["binding_group_id"] for it in bound["items"] if it["binding_group_id"] is not None}) == 1
    assert sum(it["binding_group_id"] is not None for it in bound["items"]) == 2
    html = quote.render_detail(bound, {})
    assert "绑定组合 1" in html
    assert "瓦楞纸" in html and "包装" in html
    assert html.index("纸箱") < html.index("泡沫垫") < html.index("工作灯")
    assert grouped == ["纸箱", "工作灯", "泡沫垫"]

    released = body(api.selection_bind(env["sid"], api.SelectionBindIn(
        item_ids=[ids[0]], action="unbind")))
    assert {it["binding_group_id"] for it in released["items"]} == {None}


def test_schema_16_upgrade_adds_binding_column_and_keeps_rows(env):
    conn = db.connect(env["path"])
    with db.transaction(conn):
        db.add_selection_item(conn, env["sid"], env["lamp"])
    conn.close()

    raw = sqlite3.connect(env["path"])
    raw.execute("ALTER TABLE selection_items DROP COLUMN binding_group_id")
    raw.execute("PRAGMA user_version=16")
    raw.commit()
    raw.close()

    upgraded = db.connect(env["path"])
    try:
        columns = {row["name"] for row in upgraded.execute("PRAGMA table_info(selection_items)")}
        assert "binding_group_id" in columns
        assert upgraded.execute("SELECT COUNT(*) FROM selection_items").fetchone()[0] == 1
        assert int(upgraded.execute("PRAGMA user_version").fetchone()[0]) == db.SCHEMA_VERSION
    finally:
        upgraded.close()
    assert list(Path(env["dir"]).glob("library.db.bak-*"))


def test_foreign_source_prices_sync_and_recover_original_currency(env):
    conn = db.connect(env["path"])
    with db.transaction(conn):
        euro = db.create_album(conn, "EUR packaging", "EUR", 10)
        product = db.create_product(conn, euro, "EUR-1", "Box", 5000)
        conn.execute("UPDATE selection_orders SET fx_snapshot_json=? WHERE id=?",
                     (json.dumps({"rates": {"CNY": "1", "USD": "8", "EUR": "10"}}), env["sid"]))
    conn.close()
    added = body(api.selection_item_add(env["sid"], api.SelectionItemIn(product_id=product)))
    assert added["items"][0]["unit_price_cents"] == 6875
    conn = db.connect(env["path"])
    with db.transaction(conn):
        db.update_product_prices(conn, product, price_base_cents=6000)
    conn.close()
    synced = body(api.selection_sync_prices(env["sid"]))
    assert synced["changed"] == 1
    assert synced["items"][0]["unit_price_cents"] == 8250
    conn = db.connect(env["path"])
    try:
        with db.transaction(conn):
            db.update_selection(conn, env["sid"], currency="EUR")
        assert db.selection_detail(conn, env["sid"])["items"][0]["unit_price_cents"] == 6600
        with db.transaction(conn):
            db.update_selection(conn, env["sid"], currency="CNY")
        assert db.selection_detail(conn, env["sid"])["items"][0]["unit_price_cents"] == 66000
    finally:
        conn.close()


def test_groups_copy_archive_and_export_as_one_contiguous_block(env):
    conn = db.connect(env["path"])
    try:
        with db.transaction(conn):
            box = db.add_selection_item(conn, env["sid"], env["box"])["item_id"]
            db.add_selection_item(conn, env["sid"], env["insert"])
            lamp = db.add_selection_item(conn, env["sid"], env["lamp"])["item_id"]
            db.bind_selection_items(conn, env["sid"], [box, lamp])
            copied = customers.copy_order(conn, env["sid"])
        assert sum(it["binding_group_id"] is not None for it in copied["items"]) == 2
        missing = set()
        with export_locale.scope("en", missing=missing):
            view = export_view.selection(copied)
        assert "绑定组合" not in missing
        assert [it["product_id"] for it in view["items"]] == [env["box"], env["lamp"], env["insert"]]
        assert view["items"][0]["binding_group_label"] == "Bundle 1"
        rows = card._sel_rows(view["items"], 968)
        assert [r["binding_title"] for r in rows] == ["Bundle 1", "", ""]
        workbook = sheet.build(copied, dest_dir=env["dir"] / "exports")
        from openpyxl import load_workbook
        ws = load_workbook(workbook["path"]).active
        titles = [cell.value for row in ws for cell in row if cell.value == "绑定组合 1"]
        assert len(titles) == 1
        package = album_archive.export_archive(conn, env["main"], env["dir"] / "exports")
        target = db.connect(env["dir"] / "restored.db")
        try:
            restored = album_archive.restore_archive(target, package["path"])
            orders = db.list_selections(target, restored["album_id"])
            assert len(orders) == 2
            data = db.selection_detail(target, orders[0]["id"])
            assert sum(it["binding_group_id"] is not None for it in data["items"]) == 2
            assert len({it["source_album_id"] for it in data["items"]}) == 2
            assert data["total_cents"] == copied["total_cents"]
        finally:
            target.close()
    finally:
        conn.close()
