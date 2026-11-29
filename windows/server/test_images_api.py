"""
图片接口的测试。

直接调路由函数而不是起 HTTP：这些函数本身就是普通函数，
返回值里能看到「加了几个、跳了几个、为什么跳」，比起 HTTP 状态码更有用。
"""

import asyncio
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image
from starlette.datastructures import UploadFile

from server import db, fx_api, images


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "api.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx_latest.json")
    monkeypatch.setattr(images, "IMAGES_DIR", tmp_path / "images")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "图册", "CNY", 0)
        for sku in ("FL-200", "GK-80", "SL-60"):
            conn.execute(
                "INSERT INTO products (album_id, sku, name, price_base_cents,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (aid, sku, sku, 32800, "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
    conn.close()
    return {"db": dbp, "album_id": aid}


def jpeg(w=600, h=400, color=(200, 90, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=88)
    return buf.getvalue()


def up(files):
    """files: [(filename, bytes)] → UploadFile 列表"""
    return [UploadFile(file=io.BytesIO(data), filename=name, size=len(data))
            for name, data in files]


def upload(album_id, files):
    return asyncio.run(fx_api.album_images_upload(album_id, up(files)))


def q(sql, args=()):
    c = db.connect()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def pids(album_id):
    rows = q("SELECT id, sku FROM products WHERE album_id=? ORDER BY id", (album_id,))
    return {r["sku"]: r["id"] for r in rows}


# ---------------------------------------------------------------- 上传

def test_upload_matches_and_keeps_unmatched(env):
    aid = env["album_id"]
    res = upload(aid, [
        ("FL-200_01.jpg", jpeg(600, 400, (1, 2, 3))),
        ("FL-200_02.jpg", jpeg(600, 400, (4, 5, 6))),
        ("GK-80 侧面.jpg", jpeg(600, 400, (7, 8, 9))),
        ("封面.jpg", jpeg(600, 400, (10, 11, 12))),
    ])
    assert res["ok"] is True
    assert res["added"] == 4
    assert res["matched"] == 3
    assert res["unmatched"] == 1
    assert res["duplicates"] == 0 and res["rejected_count"] == 0

    p = pids(aid)
    by_name = {i["filename"]: i for i in res["items"]}
    assert by_name["FL-200_01.jpg"]["product_id"] == p["FL-200"]
    assert by_name["GK-80 侧面.jpg"]["product_id"] == p["GK-80"]
    assert by_name["封面.jpg"]["product_id"] is None

    assert res["stats"]["total"] == 4
    assert res["stats"]["unclaimed"] == 1


def test_upload_is_idempotent(env):
    aid = env["album_id"]
    files = [("FL-200_01.jpg", jpeg(600, 400))]
    first = upload(aid, files)
    second = upload(aid, files)
    assert first["added"] == 1
    assert second["added"] == 0 and second["duplicates"] == 1
    assert second["items"][0]["duplicate"] is True
    assert second["items"][0]["id"] == first["items"][0]["id"]


def test_upload_rejects_non_image(env):
    aid = env["album_id"]
    res = upload(aid, [
        ("FL-200.psd", b"fake photoshop"),
        ("readme.txt", b"hello"),
        ("FL-200_ok.jpg", jpeg(500, 500)),
    ])
    assert res["added"] == 1
    assert res["rejected_count"] == 2
    codes = {r["filename"]: r["code"] for r in res["rejected"]}
    assert codes["FL-200.psd"] == "UNSUPPORTED"
    assert codes["readme.txt"] == "UNSUPPORTED"


def test_upload_broken_jpeg_recorded(env):
    aid = env["album_id"]
    res = upload(aid, [("FL-200_1.jpg", b"\xff\xd8\xff\xe0garbage")])
    assert res["added"] == 0
    assert res["rejected"][0]["code"] in ("BAD_IMAGE", "EMPTY_FILE")


def test_upload_bumps_revision_once(env):
    """上传 5 张只该 +1，不该按张数跳号。"""
    aid = env["album_id"]
    before = q("SELECT revision FROM albums WHERE id=?", (aid,))[0]["revision"]
    upload(aid, [(f"FL-200_{i}.jpg", jpeg(500 + i, 400, (i, i, i))) for i in range(5)])
    after = q("SELECT revision FROM albums WHERE id=?", (aid,))[0]["revision"]
    assert after == before + 1


def test_upload_marks_only_affected_products_dirty(env):
    aid = env["album_id"]
    c = db.connect()
    with db.transaction(c):
        c.execute("UPDATE products SET dirty=0")
    c.close()

    upload(aid, [("FL-200_01.jpg", jpeg(600, 400))])

    rows = q("SELECT sku, dirty FROM products WHERE album_id=? ORDER BY id", (aid,))
    got = {r["sku"]: r["dirty"] for r in rows}
    assert got["FL-200"] == 1
    assert got["GK-80"] == 0 and got["SL-60"] == 0


def test_upload_only_unmatched_does_not_bump(env):
    """只收到一张认不出的图，产品内容没变，不该把整册标成未打包。"""
    aid = env["album_id"]
    c = db.connect()
    with db.transaction(c):
        c.execute("UPDATE products SET dirty=0")
    c.close()
    before = q("SELECT revision FROM albums WHERE id=?", (aid,))[0]["revision"]

    upload(aid, [("封面.jpg", jpeg(600, 400))])

    after = q("SELECT revision FROM albums WHERE id=?", (aid,))[0]["revision"]
    assert after == before, "待认领的图还没归属任何产品，不该影响打包状态"


def test_upload_ambiguous_goes_unclaimed(env):
    aid = env["album_id"]
    res = upload(aid, [("FL-200 与 GK-80 对比.jpg", jpeg(600, 400))])
    assert res["ambiguous"] == 1
    item = res["items"][0]
    assert item["product_id"] is None
    assert set(item["candidates"]) == {"FL-200", "GK-80"}


def test_upload_missing_album(env):
    res = upload(9999, [("a.jpg", jpeg(400, 400))])
    assert res.status_code == 404


def test_upload_empty_list(env):
    res = asyncio.run(fx_api.album_images_upload(env["album_id"], []))
    assert res.status_code == 400


def test_upload_too_many(env, monkeypatch):
    monkeypatch.setattr(fx_api, "MAX_FILES_PER_POST", 2)
    res = upload(env["album_id"], [(f"a{i}.jpg", jpeg(300, 300, (i, i, i)))
                                   for i in range(3)])
    assert res.status_code == 413


def test_upload_sort_order_by_filename(env):
    """'10' 排在 '2' 后面，按数字大小而不是字符串。"""
    aid = env["album_id"]
    upload(aid, [
        ("FL-200_10.jpg", jpeg(600, 400, (1, 1, 1))),
        ("FL-200_2.jpg", jpeg(600, 400, (2, 2, 2))),
        ("FL-200_1.jpg", jpeg(600, 400, (3, 3, 3))),
    ])
    pid = pids(aid)["FL-200"]
    rows = q("SELECT filename FROM images WHERE product_id=? ORDER BY sort_order", (pid,))
    assert [r["filename"] for r in rows] == [
        "FL-200_1.jpg", "FL-200_2.jpg", "FL-200_10.jpg"]


# ---------------------------------------------------------------- 读

def test_album_products_carries_images(env):
    aid = env["album_id"]
    # 两张图内容必须不同：同内容会被 sha1 去重，第二张根本进不了库
    upload(aid, [("FL-200_01.jpg", jpeg(600, 400, (1, 2, 3))),
                 ("封面.jpg", jpeg(600, 400, (9, 8, 7)))])
    res = fx_api.album_products(aid)
    pid = str(pids(aid)["FL-200"])
    assert pid in res["images"]
    assert len(res["images"][pid]) == 1
    assert res["image_stats"]["unclaimed"] == 1
    assert "封面" not in str(res["images"]), "待认领的图不该混进产品分组"


def test_list_unclaimed(env):
    aid = env["album_id"]
    upload(aid, [("FL-200_01.jpg", jpeg(600, 400, (1, 2, 3))),
                 ("封面.jpg", jpeg(600, 400, (9, 8, 7)))])
    res = fx_api.album_images(aid, unclaimed=1)
    assert res["count"] == 1
    assert res["images"][0]["filename"] == "封面.jpg"
    assert res["images"][0]["thumb_url"].endswith("/thumb")


def test_serve_view_and_thumb(env):
    aid = env["album_id"]
    res = upload(aid, [("FL-200_01.jpg", jpeg(2000, 1000))])
    iid = res["items"][0]["id"]

    v = fx_api.image_view(iid)
    assert v.status_code == 200 and v.media_type == "image/jpeg"
    assert Path(v.path).name.endswith("_v.jpg")

    t = fx_api.image_thumb(iid)
    assert t.status_code == 200
    assert Path(t.path).name.endswith("_t.jpg")

    with Image.open(t.path) as im:
        assert max(im.size) <= images.THUMB_MAX


def test_serve_missing_image(env):
    assert fx_api.image_view(424242).status_code == 404


def test_serve_missing_file(env):
    aid = env["album_id"]
    res = upload(aid, [("FL-200_01.jpg", jpeg(600, 400))])
    item = res["items"][0]
    images.remove(aid, q("SELECT stored FROM images WHERE id=?", (item["id"],))[0]["stored"])
    assert fx_api.image_view(item["id"]).status_code == 410


# ---------------------------------------------------------------- 认领 / 删除

def test_claim(env):
    aid = env["album_id"]
    res = upload(aid, [("封面.jpg", jpeg(600, 400))])
    iid = res["items"][0]["id"]
    pid = pids(aid)["SL-60"]

    out = fx_api.image_claim(iid, fx_api.ImageClaimIn(product_id=pid))
    assert out["ok"] is True
    assert out["to_product_id"] == pid
    assert out["stats"]["unclaimed"] == 0

    prods = fx_api.album_products(aid)
    assert str(pid) in prods["images"]


def test_claim_back_to_unclaimed(env):
    aid = env["album_id"]
    res = upload(aid, [("FL-200_01.jpg", jpeg(600, 400))])
    iid = res["items"][0]["id"]
    out = fx_api.image_claim(iid, fx_api.ImageClaimIn(product_id=None))
    assert out["stats"]["unclaimed"] == 1


def test_claim_cross_album_rejected(env):
    aid = env["album_id"]
    c = db.connect()
    with db.transaction(c):
        other = db.create_album(c, "另一本", "CNY", 0)
        c.execute("INSERT INTO products (album_id, sku, name, price_base_cents,"
                  " created_at, updated_at) VALUES (?,?,?,?,?,?)",
                  (other, "XX-1", "x", 100, "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
        foreign = c.execute("SELECT id FROM products WHERE album_id=?", (other,)).fetchone()["id"]
    c.close()

    res = upload(aid, [("封面.jpg", jpeg(600, 400))])
    out = fx_api.image_claim(res["items"][0]["id"],
                             fx_api.ImageClaimIn(product_id=foreign))
    assert out.status_code == 400
    assert b"CROSS_ALBUM" in out.body


def test_delete_removes_file_and_row(env):
    aid = env["album_id"]
    res = upload(aid, [("FL-200_01.jpg", jpeg(600, 400))])
    iid = res["items"][0]["id"]
    stored = q("SELECT stored FROM images WHERE id=?", (iid,))[0]["stored"]
    vpath = images.path_of(aid, stored, "v")
    assert vpath.is_file()

    out = fx_api.image_delete(iid)
    assert out["ok"] is True
    assert not vpath.exists()
    assert not images.path_of(aid, stored, "t").exists()
    assert q("SELECT * FROM images WHERE id=?", (iid,)) == []


def test_delete_missing(env):
    assert fx_api.image_delete(999999).status_code == 404


# ---------------------------------------------------------------- 老库兼容

def test_old_db_gets_images_table(tmp_path):
    """老库没有 images 表，打开时应该自动补上，而不是 500。"""
    p = tmp_path / "old.db"
    conn = db.connect(p)
    conn.execute("DROP TABLE images")
    conn.commit()
    conn.close()

    conn = db.connect(p)
    names = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "images" in names
    conn.close()
