"""Route-level customer workflow checks using isolated SQLite databases."""
from server import customer_api as api
from server import db
from server.fx_api import route_paths


def test_customer_routes_and_assets_are_registered():
    routes = set(route_paths())
    assert "/api/customers" in routes
    assert "/api/customers/{customer_id}/orders" in routes
    assert "/api/selections/{selection_id}/copy" in routes
    assert "/customers.js" in routes and "/customers.css" in routes


def test_customer_endpoints_create_order_filter_copy_and_link(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "api-customers.db")
    conn = db.connect()
    try:
        with db.transaction(conn):
            album = db.create_album(conn, "API 客户画册", "CNY", 0)
            product = db.create_product(conn, album, "API-1", name="灯", price_base_cents=1250)
        customer = api.customer_create(api.CustomerFields(name="API 客户", company="Client Co", phone="555-0100"))["customer"]
        assert customer["name"] == "API 客户"

        created = api.new_order(customer["id"], api.NewOrder(album_id=album, title="API PI"))
        sid = created["order"]["id"]
        with db.transaction(conn):
            db.add_selection_item(conn, sid, product, qty=4)
        filtered = api.customer_orders(customer["id"], q="API PI", currency="CNY", limit=10, offset=0)
        assert filtered["total"] == 1 and filtered["orders"][0]["total_cents"] == 5000

        copy = api.copy_order(sid)
        assert copy["order"]["customer_id"] == customer["id"]
        assert copy["order"]["source_order_no"] == created["order"]["no"]
        assert copy["total_cents"] == 5000

        with db.transaction(conn):
            legacy = db.create_selection(conn, album, title="Legacy PI", customer="Old client name")
        before = db.selection_detail(conn, legacy)["order"]
        linked = api.link_orders(customer["id"], api.LinkOrders(order_ids=[legacy]))
        assert linked["linked"] == 1
        after = db.selection_detail(conn, legacy)["order"]
        assert after["customer_id"] == customer["id"]
        assert after["customer"] == before["customer"]

        summary = api.customer_get(customer["id"])
        assert summary["summary"]["order_count"] == 3
    finally:
        conn.close()

