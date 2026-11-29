"""
删除画册的回归测试。

删除是全流程里唯一「一次性带走整册」的动作，而且不可撤销。
这里锁四件事：
  1. 不带 confirm 一律拒绝（前端忘了加确认也不能真删）；
  2. 库里的级联真的发生了（产品 / 型号 / 图片 / 审计 / 打包记录）；
  3. 磁盘上的图片目录与分享包文件被清掉，不留孤儿；
  4. 别的画册一根汗毛都不动 —— 删错册是最坏的结果。
"""

import asyncio
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image
from starlette.datastructures import UploadFile

from server import db, fx_api, images, pack


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "api.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx_latest.json")
    monkeypatch.setattr(images, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(pack, "PACKS_DIR", tmp_path / "packs")

    conn = db.connect(dbp)
    with db.transaction(conn):
        keep = db.create_album(conn, "要留着的册", "CNY", 0)
        drop = db.create_album(conn, "要删掉的册", "CNY", 0)
        for aid in (keep, drop):
            for i in range(2):
                db.create_product(conn, aid, f"S{i}", name=f"产品{i}",
                                  price_base_cents=10000)
    conn.close()
    return {"db": dbp, "keep": keep, "drop": drop, "root": tmp_path}


def jpeg(color=(180, 80, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (600, 400), color).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def upload(album_id, name="a.jpg"):
    data = jpeg()
    up = [UploadFile(file=io.BytesIO(data), filename=name, size=len(data))]
    return asyncio.run(fx_api.album_images_upload(album_id, up))


def q(sql, args=()):
    c = db.connect()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def test_delete_requires_confirm(env):
    out = fx_api.album_delete(env["drop"])
    assert out.status_code == 400
    assert b"NOT_CONFIRMED" in out.body
    # 没确认就必须原样还在
    assert q("SELECT id FROM albums WHERE id=?", (env["drop"],)) != []


def test_delete_missing_album(env):
    out = fx_api.album_delete(9999, confirm=1)
    assert out.status_code == 404


def test_preview_counts_before_delete(env):
    aid = env["drop"]
    upload(aid)
    p = fx_api.album_delete_preview(aid)
    assert p["ok"] is True
    assert p["products"] == 2
    assert p["images"] == 1
    assert p["packs"] == 0


def test_delete_cascades_rows_and_files(env):
    aid = env["drop"]
    res = upload(aid)
    iid = res["items"][0]["id"]
    stored = q("SELECT stored FROM images WHERE id=?", (iid,))[0]["stored"]

    c = db.connect()
    with db.transaction(c):
        db.create_variant(c, q("SELECT id FROM products WHERE album_id=?",
                               (aid,))[0]["id"], "H1", price_base_cents=9900)
        c.execute("INSERT INTO currency_changes (album_id, from_currency,"
                  " to_currency, mode, affected, cleared, note, created_at)"
                  " VALUES (?,?,?,?,?,?,?,?)",
                  (aid, "CNY", "USD", "keep", 0, 0, "", "2026-01-01T00:00:00"))
    c.close()

    # 伪造一个打包记录 + 包文件，验证会一起清掉
    packdir = pack.PACKS_DIR
    packdir.mkdir(parents=True, exist_ok=True)
    zpath = packdir / "fake_r1.zip"
    zpath.write_bytes(b"PK\x03\x04fake")
    c = db.connect()
    with db.transaction(c):
        c.execute("INSERT INTO pack_records (album_id, revision, product_count,"
                  " size_bytes, pack_path, created_at)"
                  " VALUES (?,?,?,?,?,?)",
                  (aid, 1, 2, 8, str(zpath), "2026-01-01T00:00:00"))
    c.close()

    vdir = images.album_dir(aid)
    assert vdir.is_dir() and images.path_of(aid, stored, "v").is_file()

    out = fx_api.album_delete(aid, confirm=1)
    assert out["ok"] is True
    assert out["deleted_products"] == 2
    assert out["deleted_images"] == 1
    assert out["deleted_packs"] == 1

    # 库里干净
    for table in ("products", "images", "currency_changes", "pack_records"):
        assert q(f"SELECT * FROM {table} WHERE album_id=?", (aid,)) == [], table
    assert q(
        "SELECT v.* FROM product_variants v JOIN products p ON p.id=v.product_id"
        " WHERE p.album_id=?", (aid,)) == []
    assert q("SELECT id FROM albums WHERE id=?", (aid,)) == []

    # 磁盘干净
    assert not vdir.exists()
    assert not zpath.exists()


def test_delete_leaves_other_albums_alone(env):
    keep, drop = env["keep"], env["drop"]
    res = upload(keep, "keep.jpg")
    keep_stored = q("SELECT stored FROM images WHERE id=?",
                    (res["items"][0]["id"],))[0]["stored"]
    keep_file = images.path_of(keep, keep_stored, "v")
    assert keep_file.is_file()

    fx_api.album_delete(drop, confirm=1)

    assert q("SELECT id FROM albums WHERE id=?", (keep,)) != []
    assert q("SELECT * FROM products WHERE album_id=?", (keep,)) != []
    assert keep_file.is_file()
