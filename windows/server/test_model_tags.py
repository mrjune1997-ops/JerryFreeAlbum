import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import catalogue_api, db


def setup_album(tmp_path, monkeypatch):
    path = tmp_path / "model-tags.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", path)
    conn = db.connect(path)
    with db.transaction(conn):
        album_id = db.create_album(conn, "型号标签测试", "CNY", 0)
        first = db.create_product(conn, album_id, "A")
        second = db.create_product(conn, album_id, "B")
        variant_id = db.create_variant(conn, first, "H4", price_base_cents=1200)
    conn.close()
    return path, album_id, first, second, variant_id


def test_existing_model_codes_seed_shared_picker_and_duplicate_labels_are_reused(tmp_path, monkeypatch):
    _, album_id, first, second, first_variant = setup_album(tmp_path, monkeypatch)

    created = catalogue_api.model_tag_create(album_id, {"code": "HB3"})
    duplicate = catalogue_api.model_tag_create(album_id, {"code": " hb3 "})
    assert created["created"] is True
    assert duplicate["created"] is False
    assert duplicate["modelTag"]["id"] == created["modelTag"]["id"]

    conn = db.connect()
    try:
        with db.transaction(conn):
            second_variant = db.create_variant(conn, second, "H4", price_base_cents=2400)
        tags = catalogue_api.model_tag_list(album_id)["modelTags"]
        h4 = next(tag for tag in tags if tag["code"].casefold() == "h4")
        assert h4["used_count"] == 2
        assert {tag["code"].casefold() for tag in tags} == {"h4", "hb3"}

        deleted = catalogue_api.model_tag_delete(h4["id"])
        assert deleted["ok"]
        assert all(tag["code"].casefold() != "h4" for tag in catalogue_api.model_tag_list(album_id)["modelTags"])
        assert conn.execute("SELECT price_base_cents FROM product_variants WHERE id=?", (first_variant,)).fetchone()[0] == 1200
        assert conn.execute("SELECT price_base_cents FROM product_variants WHERE id=?", (second_variant,)).fetchone()[0] == 2400
    finally:
        conn.close()


def test_schema_14_upgrade_seeds_model_tags_without_touching_variant_prices(tmp_path, monkeypatch):
    path, album_id, _, _, variant_id = setup_album(tmp_path, monkeypatch)
    conn = db.connect(path)
    with db.transaction(conn):
        conn.execute("DELETE FROM model_tag WHERE album_id=?", (album_id,))
        conn.execute("PRAGMA user_version=14")
    conn.close()

    upgraded = db.connect(path)
    try:
        assert upgraded.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        tag = upgraded.execute("SELECT code FROM model_tag WHERE album_id=?", (album_id,)).fetchone()
        assert tag["code"] == "H4"
        assert upgraded.execute("SELECT price_base_cents FROM product_variants WHERE id=?", (variant_id,)).fetchone()[0] == 1200
    finally:
        upgraded.close()
    assert list(tmp_path.glob("model-tags.db.bak-*"))
