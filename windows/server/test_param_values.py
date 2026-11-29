import json

from server import db
from server.param_values import bucket_values, parse_param_value, parse_query


def test_parse_parameter_values_and_units():
    assert parse_param_value("12伏特")["unit"] == "V"
    assert parse_param_value("5000-6000lm")["value_min"] == 5000
    assert parse_param_value("面议")["value_num"] is None
    assert parse_param_value("IP66") is None


def test_parse_query_examples():
    tags = [
        {"id": "volt", "name": "电压", "aliases": ["Voltage"], "unit": "V", "use_count": 4},
        {"id": "lumen", "name": "流明", "aliases": [], "unit": "lm", "use_count": 2},
        {"id": "color", "name": "色温", "aliases": [], "unit": "K", "use_count": 2},
        {"id": "watt", "name": "瓦数", "aliases": [], "unit": "W", "use_count": 2},
    ]
    assert parse_query("12 v", tags)["tagFilters"] == [{"tagId": "volt", "valueNum": 12.0}]
    assert parse_query("电压 12", tags)["tagFilters"] == [{"tagId": "volt", "valueNum": 12.0}]
    assert parse_query("5000-6000lm", tags)["tagFilters"][0] == {
        "tagId": "lumen", "min": 5000.0, "max": 6000.0}
    assert parse_query("200以下", tags)["priceFilter"] == {"max": 200.0}
    query = parse_query("电压 12 6000K H7", tags)
    assert len(query["tagFilters"]) == 2
    assert query["textTokens"] == ["H7"]


def test_bucket_values_are_numeric_and_fixed_width():
    got = bucket_values([5, 50, 48], 5, "W")
    assert [x["min"] for x in got] == [5, 45, 50]
    assert got[0]["label"] == "5–10W"
    assert len(bucket_values([5500, 6000, 6500], 500, "K")) == 3


def test_schema_migration_imports_json_without_losing_source(tmp_path):
    path = tmp_path / "legacy.db"
    conn = db.connect(path)
    now = "2026-01-01T00:00:00"
    with db.transaction(conn):
        aid = db.create_album(conn, "legacy", "CNY", 0, now=now)
        pid = db.create_product(conn, aid, "P1", spec={}, now=now)
        vid = db.create_variant(conn, pid, "V1", spec=None, now=now)
        conn.execute("UPDATE products SET spec_json=? WHERE id=?",
                     (json.dumps({"Volt": "DC9-36V", "Lumen": "12000lm"}), pid))
        conn.execute("UPDATE product_variants SET spec_json=? WHERE id=?",
                     (json.dumps({"Color": "6000K"}), vid))
        conn.execute("DELETE FROM product_param")
        conn.execute("DELETE FROM variant_param")
        conn.execute("PRAGMA user_version=7")
    conn.close()

    conn = db.connect(path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM product_param").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM variant_param").fetchone()[0] == 1
        assert db.product_spec(conn, pid)["Volt"] == "DC9-36V"
        assert db.list_variants(conn, pid)[0]["spec"] == {"Color": "6000K"}
        assert conn.execute("SELECT spec_json FROM products WHERE id=?", (pid,)).fetchone()[0]
        assert list(tmp_path.glob("legacy.db.bak-*"))
        report = json.loads((tmp_path / "migration_report.json").read_text(encoding="utf-8"))
        assert report["parse_failures"]
    finally:
        conn.close()


def test_pricing_mode_keeps_both_price_sets(tmp_path):
    path = tmp_path / "pricing.db"
    conn = db.connect(path)
    now = "2026-01-01T00:00:00"
    with db.transaction(conn):
        aid = db.create_album(conn, "prices", "CNY", 0, now=now)
        pid = db.create_product(conn, aid, "P1", now=now)
        for code, cents in (("128", 12800), ("158", 15800), ("188", 18800)):
            db.create_variant(conn, pid, code, price_base_cents=cents, now=now)
        db.update_product_pricing(conn, pid, {"pricing_mode": "lump_sum",
                                              "lump_type": "fixed",
                                              "lump_price_cents": 32000})
        db.update_product_pricing(conn, pid, {"pricing_mode": "per_variant"})
    try:
        assert [v["price_base_cents"] for v in db.list_variants(conn, pid)] == [12800, 15800, 18800]
        assert conn.execute("SELECT lump_price_cents FROM products WHERE id=?", (pid,)).fetchone()[0] == 32000
        assert db.list_prices(conn, aid)[0]["final_cents"] == 12800
    finally:
        conn.close()
