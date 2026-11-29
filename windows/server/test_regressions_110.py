"""
1.1.0 修复的回归测试。

这里锁的是三个真实发生过的问题，都属于「界面看起来一切正常，
数据已经错了」的类型 —— 没有断言就只能等客户发现：

1. 改币种只换了产品级价格，型号价留在旧币种里。
   有型号的产品对外报价取的是型号价，于是整册报价差一个汇率倍数。
2. 删一张图时按文件名直接删物理文件，而同一张图可能同时挂在几个产品上。
   删完另一个产品立刻变成白框，打包被判「图片文件已丢失」，整册打不出包。
3. 删产品时级联删了图片记录，却没人清磁盘文件，肉眼看不出、磁盘越用越少。

另外锁一下版本号只有一个来源，避免升级时漏改某处。
"""

import asyncio
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image
from starlette.datastructures import UploadFile

from server import db, desktop_api, fx_api, images, mobile_api


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "api.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx_latest.json")
    monkeypatch.setattr(images, "IMAGES_DIR", tmp_path / "images")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "回归册", "CNY", 0)
        ids = []
        for sku in ("A-1", "A-2", "A-3"):
            cur = conn.execute(
                "INSERT INTO products (album_id, sku, name, price_base_cents,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (aid, sku, sku, 20000, "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
            ids.append(int(cur.lastrowid))
    conn.close()
    return {"db": dbp, "album_id": aid, "pids": ids}


def jpeg(color=(200, 90, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (600, 400), color).save(buf, "JPEG", quality=88)
    return buf.getvalue()


def upload(album_id, files):
    ups = [UploadFile(file=io.BytesIO(d), filename=n, size=len(d)) for n, d in files]
    return asyncio.run(fx_api.album_images_upload(album_id, ups))


def q(sql, args=()):
    c = db.connect()
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


# ------------------------------------------------------------ 改币种 × 型号价

def _make_variant(album_id, pid, price=10000):
    c = db.connect()
    try:
        with db.transaction(c):
            vid = db.create_variant(c, pid, "H1", price_base_cents=price)
        return vid
    finally:
        c.close()


def _only_product_priced(product_id):
    """把其余产品的价格清空，让「受影响产品数」只反映被测产品。"""
    c = db.connect()
    try:
        with db.transaction(c):
            c.execute("UPDATE products SET price_base_cents=NULL WHERE id<>?",
                      (product_id,))
    finally:
        c.close()


def test_currency_change_converts_variant_prices(env):
    """CNY 100.00 的型号价，改册币种为 USD 后必须是 15.03 美元，不是 100.00。"""
    aid, pid = env["album_id"], env["pids"][0]
    vid = _make_variant(aid, pid, 10000)
    _only_product_priced(pid)

    c = db.connect()
    try:
        with db.transaction(c):
            res = db.change_currency(c, aid, "USD", "convert", rate_to=665.45)
        v = c.execute(
            "SELECT price_base_cents FROM product_variants WHERE id=?", (vid,)
        ).fetchone()
    finally:
        c.close()

    # 100.00 CNY ÷ 6.6545 = 15.028… → 1503 分
    assert v["price_base_cents"] == 1503
    # 这个产品因为型号价被换算，必须计入受影响产品数
    assert res["affected"] == 1


def test_currency_change_marks_variants_dirty(env):
    """keep 模式数字不变，但币种符号变了，型号也必须置脏。"""
    aid, pid = env["album_id"], env["pids"][1]
    vid = _make_variant(aid, pid, 33000)

    c = db.connect()
    try:
        with db.transaction(c):
            c.execute("UPDATE product_variants SET dirty=0")
            c.execute("UPDATE products SET dirty=0")
            db.change_currency(c, aid, "USD", "keep")
        row = c.execute(
            "SELECT dirty FROM product_variants WHERE id=?", (vid,)
        ).fetchone()
    finally:
        c.close()
    assert row["dirty"] == 1


def test_currency_convert_with_variants_only(env):
    """产品级没有价、只有型号有价时，affected 不能算成 0。"""
    aid, pid = env["album_id"], env["pids"][2]
    _make_variant(aid, pid, 55500)
    _only_product_priced(pid)

    c = db.connect()
    try:
        with db.transaction(c):
            res = db.change_currency(c, aid, "USD", "convert", rate_to=655.0)
        v = c.execute(
            "SELECT price_base_cents FROM product_variants"
            " WHERE product_id=?", (pid,)
        ).fetchone()
    finally:
        c.close()

    assert res["affected"] == 1
    assert v["price_base_cents"] == 8473     # 555.00 ÷ 6.55 = 84.732…


# ------------------------------------------------------------ 共享图片的删除

def test_delete_shared_image_keeps_file_and_other_row(env):
    """
    同一张图挂在两个产品上时删掉其中一条：
    物理文件必须保留，另一个产品不能变成白框，整册也不能因此打不了包。
    """
    aid, (p1, p2) = env["album_id"], env["pids"][:2]
    data = jpeg()

    c = db.connect()
    try:
        with db.transaction(c):
            info = images.save(aid, "shared.jpg", data)
            i1 = db.add_image(c, aid, p1, "shared.jpg", info["stored"],
                              info["ext"], info["width"], info["height"],
                              info["bytes"])
            i2 = db.add_image(c, aid, p2, "shared.jpg", info["stored"],
                              info["ext"], info["width"], info["height"],
                              info["bytes"])
    finally:
        c.close()

    assert i1 != i2
    stored = info["stored"]
    assert images.path_of(aid, stored, "v").is_file()

    out = fx_api.image_delete(i1)
    assert out["ok"] is True

    # 还有引用 → 文件必须留着
    assert images.path_of(aid, stored, "v").is_file()
    assert images.path_of(aid, stored, "t").is_file()
    # 另一条记录还在，且不再被算成「图丢失」
    assert q("SELECT id FROM images WHERE id=?", (i2,)) != []
    from server import gaps
    c = db.connect()
    try:
        assert gaps.broken_images(c, aid) == []
    finally:
        c.close()


def test_delete_last_image_reference_removes_file(env):
    """删到最后一个引用时，文件该清掉，不能留孤儿。"""
    aid, p1 = env["album_id"], env["pids"][0]
    data = jpeg((10, 120, 200))

    c = db.connect()
    try:
        with db.transaction(c):
            info = images.save(aid, "only.jpg", data)
            iid = db.add_image(c, aid, p1, "only.jpg", info["stored"],
                               info["ext"], info["width"], info["height"],
                               info["bytes"])
    finally:
        c.close()

    fx_api.image_delete(iid)
    assert not images.path_of(aid, info["stored"], "v").exists()


def test_delete_product_releases_only_unreferenced_files(env):
    """
    删产品时：只属于它的图文件要清掉，与别的产品共用的要留着。
    """
    aid, (p1, p2) = env["album_id"], env["pids"][:2]
    shared, own = jpeg((1, 2, 3)), jpeg((90, 30, 30))

    c = db.connect()
    try:
        with db.transaction(c):
            s = images.save(aid, "s.jpg", shared)
            o = images.save(aid, "o.jpg", own)
            for pid, info in ((p1, s), (p2, s), (p1, o)):
                db.add_image(c, aid, pid, "x.jpg", info["stored"], info["ext"],
                             info["width"], info["height"], info["bytes"])
    finally:
        c.close()

    out = fx_api.product_delete(p1)
    assert out["ok"] is True
    # 共用的还在
    assert images.path_of(aid, s["stored"], "v").is_file()
    # 只属于被删产品的清掉了
    assert not images.path_of(aid, o["stored"], "v").exists()


# ------------------------------------------------------------ 版本号单一来源

def test_version_single_source():
    from server.version import __version__

    assert fx_api.APP_VERSION == __version__
    assert desktop_api.APP_VERSION == __version__
    assert mobile_api.SERVER_VERSION == __version__
    assert __version__.count(".") == 2
