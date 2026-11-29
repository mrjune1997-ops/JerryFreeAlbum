"""Customer files, historical PI ledgers, and independent copy regressions."""
from datetime import date

import pytest

from server import customers, db


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "customers.db")
    conn = db.connect()
    with db.transaction(conn):
        album = db.create_album(conn, "车灯画册", "CNY", 0)
        product = db.create_product(conn, album, "Y220", name="汽车大灯", spec={"功率": "60W", "流明": "6000lm"}, price_base_cents=4000)
        customer = customers.save(conn, {
            "name": "Alice", "company": "ACME", "contact": "Alice Chen", "phone": "+1 555 0100",
            "email": "alice@example.test", "address": "1 Test Road", "language": "en",
            "trade_terms": "FOB", "payment_terms": "30% deposit", "bank_info": "Bank 1",
        })
        order_id = db.create_selection(conn, album, title="PI January", customer="Old name")
        db.add_selection_item(conn, order_id, product, qty=3)
        customers.attach(conn, order_id, customer["id"])
    yield {"conn": conn, "album": album, "product": product, "customer": customer, "order_id": order_id}
    conn.close()


def test_customer_detail_and_history_share_saved_totals(env):
    conn, customer, order_id = env["conn"], env["customer"], env["order_id"]
    result = customers.detail(conn, customer["id"])
    assert result["customer"]["company"] == "ACME"
    assert result["summary"]["order_count"] == 1
    assert result["summary"]["currencies"] == [{"currency": "CNY", "total_cents": 12000, "order_count": 1}]

    history = customers.orders(conn, customer["id"], limit=10)
    assert history["total"] == 1
    assert history["orders"][0]["id"] == order_id
    assert history["orders"][0]["total_cents"] == 12000
    assert history["orders"][0]["item_count"] == 1
    assert history["orders"][0]["currency"] == "CNY"


def test_filtering_by_number_date_currency_and_album(env):
    conn, customer, order_id = env["conn"], env["customer"], env["order_id"]
    with db.transaction(conn):
        db.update_selection(conn, order_id, order_no="ACME-100", order_date="2026-10-05")
    assert customers.orders(conn, customer["id"], query="ACME-100")["total"] == 1
    assert customers.orders(conn, customer["id"], query="S0001")["total"] == 1
    assert customers.orders(conn, customer["id"], from_date="2026-10-06")["total"] == 0
    assert customers.orders(conn, customer["id"], from_date="2026-10-01", to_date="2026-10-31", currency="cny", album_id=env["album"])["total"] == 1
    with pytest.raises(db.MigrateError, match="起始日期"):
        customers.orders(conn, customer["id"], from_date="2026-11-01", to_date="2026-10-01")


def test_copy_creates_separate_order_and_item_with_price_snapshot(env):
    conn, order_id = env["conn"], env["order_id"]
    original = db.selection_detail(conn, order_id)
    with db.transaction(conn):
        copied = customers.copy_order(conn, order_id)
    new_id = copied["order"]["id"]
    assert new_id != order_id
    assert copied["order"]["customer_id"] == env["customer"]["id"]
    assert copied["order"]["source_order_no"] == original["order"]["no"]
    assert copied["order"]["order_date"] == date.today().isoformat()
    assert copied["items"][0]["unit_price_cents"] == original["items"][0]["unit_price_cents"]
    assert copied["items"][0]["subtotal_cents"] == original["items"][0]["subtotal_cents"]
    assert copied["items"][0]["id"] != original["items"][0]["id"]

    with db.transaction(conn):
        db.update_selection_item(conn, original["items"][0]["id"], qty=8, unit_price_cents=9999)
    assert db.selection_detail(conn, new_id)["items"][0]["qty"] == 3
    assert db.selection_detail(conn, new_id)["items"][0]["unit_price_cents"] == 4000


def test_linking_existing_order_does_not_rewrite_old_pi_snapshot(env):
    conn, album, customer = env["conn"], env["album"], env["customer"]
    with db.transaction(conn):
        old_id = db.create_selection(conn, album, title="Legacy customer PI", customer="Old customer label")
        db.update_selection(conn, old_id, customer_info={"company": "Old company", "address": "Old address"})
        before = db.get_selection_row(conn, old_id)
        customers.link_orders(conn, customer["id"], [old_id, old_id])
        after = db.get_selection_row(conn, old_id)
    assert after["customer_id"] == customer["id"]
    assert after["customer"] == before["customer"]
    assert after["customer_info_json"] == before["customer_info_json"]


def test_unlinked_orders_are_searchable_and_customer_list_is_paginated(env):
    conn, album = env["conn"], env["album"]
    with db.transaction(conn):
        for index in range(1000):
            customer = customers.save(conn, {"name": "Customer %02d" % index, "company": "Shop %02d" % index})
            db.create_selection(conn, album, title="Legacy %02d" % index, customer=customer["name"])
        for index in range(31):
            history_id = db.create_selection(conn, album, title="Alice history %02d" % index)
            customers.attach(conn, history_id, env["customer"]["id"])
        unlinked_id = db.create_selection(conn, album, title="Unassigned Historic PI", customer="Former buyer")
    listing = customers.listing(conn, query="Shop 799", status="all", limit=10, offset=0)
    assert listing["total"] == 1
    assert listing["customers"][0]["name"] == "Customer 799"
    page = customers.orders(conn, None, query="Unassigned Historic", limit=1, offset=0)
    assert page["total"] == 1 and page["orders"][0]["id"] == unlinked_id
    all_customers = customers.listing(conn, status="all", limit=10, offset=990)
    assert len(all_customers["customers"]) == 10
    assert all_customers["total"] == 1001
    history = customers.orders(conn, env["customer"]["id"], limit=10, offset=20)
    assert history["total"] == 32 and len(history["orders"]) == 10


def test_archived_customer_keeps_ledger_but_cannot_start_or_copy_orders(env):
    conn, customer, album, order_id = env["conn"], env["customer"], env["album"], env["order_id"]
    with db.transaction(conn):
        customers.save(conn, {"status": "archived"}, customer["id"])
    assert customers.detail(conn, customer["id"])["summary"]["order_count"] == 1
    with pytest.raises(db.MigrateError, match="恢复"):
        customers.create_order(conn, customer["id"], album)
    with pytest.raises(db.MigrateError, match="恢复"):
        customers.copy_order(conn, order_id)

