"""
图片存储层与图片表的测试。

图片全部用 PIL 现场造，不依赖任何外部素材 —— 测试要能在任何机器上跑。
重点验证「会静默出错」的几处：EXIF 方向、透明底、重复导入、跨画册认领。
"""

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image

from server import db, images


# ---------------------------------------------------------------- 造图

def jpeg(w, h, color=(200, 80, 60), quality=90) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def png_rgba(w, h) -> bytes:
    im = Image.new("RGBA", (w, h), (255, 0, 0, 0))
    for x in range(w // 2):
        for y in range(h // 2):
            im.putpixel((x, y), (0, 128, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def exif_rotated_jpeg(w, h) -> bytes:
    """像素是横的，EXIF 说「要顺时针转 90 度」—— 手机竖拍的典型情况。"""
    buf = io.BytesIO()
    im = Image.new("RGB", (w, h), (10, 120, 200))
    exif = im.getexif()
    exif[0x0112] = 6                      # Orientation = 顺时针 90°
    im.save(buf, "JPEG", exif=exif, quality=90)
    return buf.getvalue()


@pytest.fixture
def root(tmp_path):
    d = tmp_path / "images"
    d.mkdir()
    return d


@pytest.fixture
def conn(tmp_path):
    p = tmp_path / "test.db"
    db.init_db(p)
    c = db.connect(p)
    yield c
    c.close()


def make_album(conn, name="画册", n=2):
    with db.transaction(conn):
        aid = db.create_album(conn, name, "CNY", 0.0, now="2026-01-01T00:00:00")
        for i in range(n):
            conn.execute(
                "INSERT INTO products (album_id, sku, name, price_base_cents,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (aid, f"FL-{200 + i}", f"产品{i}", 10000,
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
    return aid


# ---------------------------------------------------------------- 落盘

def test_save_creates_two_sizes(root):
    info = images.save(1, "FL-200_01.jpg", jpeg(2000, 1500), root=root)
    v = images.path_of(1, info["stored"], "v", root)
    t = images.path_of(1, info["stored"], "t", root)
    assert v.is_file() and t.is_file()

    with Image.open(v) as im:
        assert max(im.size) == images.VIEW_MAX
        assert im.size == (1400, 1050)
    with Image.open(t) as im:
        assert max(im.size) <= images.THUMB_MAX

    assert info["width"] == 1400 and info["height"] == 1050
    assert info["orig_width"] == 2000


def test_small_jpeg_kept_byte_identical(root):
    """小图不重编码，避免二次压缩糊掉细节。"""
    src = jpeg(800, 600, quality=95)
    info = images.save(1, "a.jpg", src, root=root)
    out = images.path_of(1, info["stored"], "v", root).read_bytes()
    assert out == src
    assert info["width"] == 800 and info["height"] == 600


def test_exif_orientation_applied(root):
    """竖拍的图必须转正，否则客户看到的灯是躺着的。"""
    info = images.save(1, "p.jpg", exif_rotated_jpeg(1600, 900), root=root)
    # 原始像素 1600×900（横），EXIF 要求转 90° → 逻辑上是 900×1600（竖）
    assert info["orig_width"] == 1600 and info["orig_height"] == 900
    assert info["height"] > info["width"], "转正后应该是竖版，宽高对被颠倒了"
    assert info["height"] == 1400

    with Image.open(images.path_of(1, info["stored"], "v", root)) as im:
        assert im.size == (787, 1400), "长边应缩到 1400，且保持竖版"


def test_transparent_png_gets_white_backdrop(root):
    info = images.save(1, "logo.png", png_rgba(300, 300), root=root)
    with Image.open(images.path_of(1, info["stored"], "v", root)) as im:
        im = im.convert("RGB")
        # 左下角本来是透明的，铺白底后应该是白的
        r, g, b = im.getpixel((im.width - 5, im.height - 5))
        assert (r, g, b) == (255, 255, 255), f"透明区域没铺白底，实际 {r},{g},{b}"
        # 左上角是实色，应该保留
        r, g, b = im.getpixel((5, 5))
        assert b > 150 and r < 100


def test_same_bytes_same_stored(root):
    data = jpeg(500, 500)
    a = images.save(1, "x.jpg", data, root=root)
    b = images.save(1, "另一个名字.jpg", data, root=root)
    assert a["stored"] == b["stored"]


def test_atomic_no_part_files(root):
    images.save(1, "a.jpg", jpeg(900, 900), root=root)
    assert not list(images.album_dir(1, root).glob("*.part"))


def test_reject_non_image(root):
    with pytest.raises(images.ImageError) as e:
        images.save(1, "a.jpg", b"this is not a jpeg", root=root)
    assert e.value.code == "BAD_IMAGE"


def test_reject_empty(root):
    with pytest.raises(images.ImageError) as e:
        images.save(1, "a.jpg", b"", root=root)
    assert e.value.code == "EMPTY_FILE"


def test_reject_oversize_bytes(root):
    with pytest.raises(images.ImageError) as e:
        images.save(1, "a.jpg", b"x" * (images.MAX_BYTES + 1), root=root)
    assert e.value.code == "TOO_LARGE"


def test_reject_tiny_image(root):
    with pytest.raises(images.ImageError) as e:
        images.save(1, "a.png", png_rgba(4, 4), root=root)
    assert e.value.code == "TOO_SMALL"


def test_remove_deletes_both(root):
    info = images.save(1, "a.jpg", jpeg(600, 400), root=root)
    images.remove(1, info["stored"], root=root)
    assert not images.path_of(1, info["stored"], "v", root).exists()
    assert not images.path_of(1, info["stored"], "t", root).exists()


def test_ext_allowed():
    assert images.has_ext("a.JPG") and images.has_ext("b.png")
    for bad in ("a.psd", "b.raw", "c.heic", "d.exe"):
        assert not images.has_ext(bad), bad


# ---------------------------------------------------------------- 表

def test_add_and_list(conn, root):
    aid = make_album(conn, n=2)
    pid = conn.execute("SELECT id FROM products WHERE album_id=? ORDER BY id",
                       (aid,)).fetchone()["id"]
    with db.transaction(conn):
        iid = db.add_image(conn, aid, pid, "FL-200_01.jpg", "abc123",
                           width=1400, height=1000, bytes_=50000)
    assert iid

    rows = db.list_images(conn, aid, product_id=pid)
    assert len(rows) == 1 and rows[0]["filename"] == "FL-200_01.jpg"


def test_duplicate_stored_is_ignored(conn):
    aid = make_album(conn)
    with db.transaction(conn):
        a = db.add_image(conn, aid, None, "x.jpg", "same")
        b = db.add_image(conn, aid, None, "x_copy.jpg", "same")
    assert a and b is None
    assert db.image_stats(conn, aid)["total"] == 1


def test_same_stored_in_other_album_ok(conn):
    a1 = make_album(conn, "甲")
    a2 = make_album(conn, "乙")
    with db.transaction(conn):
        assert db.add_image(conn, a1, None, "x.jpg", "same")
        assert db.add_image(conn, a2, None, "x.jpg", "same")


def test_unclaimed_list(conn):
    aid = make_album(conn, n=1)
    pid = conn.execute("SELECT id FROM products WHERE album_id=?", (aid,)).fetchone()["id"]
    with db.transaction(conn):
        db.add_image(conn, aid, pid, "ok.jpg", "s1")
        db.add_image(conn, aid, None, "封面.jpg", "s2")
    assert len(db.list_images(conn, aid, unclaimed=True)) == 1
    st = db.image_stats(conn, aid)
    assert st == {"total": 2, "linked": 1, "unclaimed": 1, "bytes": 0}


def test_claim_image(conn):
    aid = make_album(conn, n=2)
    pids = [r["id"] for r in conn.execute(
        "SELECT id FROM products WHERE album_id=? ORDER BY id", (aid,)).fetchall()]
    with db.transaction(conn):
        iid = db.add_image(conn, aid, None, "封面.jpg", "s1")
    with db.transaction(conn):
        res = db.claim_image(conn, iid, pids[1])
    assert res["from_product_id"] is None and res["to_product_id"] == pids[1]
    assert len(db.list_images(conn, aid, product_id=pids[1])) == 1


def test_claim_back_to_unclaimed(conn):
    aid = make_album(conn, n=1)
    pid = conn.execute("SELECT id FROM products WHERE album_id=?", (aid,)).fetchone()["id"]
    with db.transaction(conn):
        iid = db.add_image(conn, aid, pid, "a.jpg", "s1")
    with db.transaction(conn):
        db.claim_image(conn, iid, None)
    assert db.image_stats(conn, aid)["unclaimed"] == 1


def test_claim_cross_album_rejected(conn):
    """前端传错一个 id，图片就跑到别人的画册里去了。必须拦。"""
    a1 = make_album(conn, "甲")
    a2 = make_album(conn, "乙")
    foreign = conn.execute(
        "SELECT id FROM products WHERE album_id=?", (a2,)).fetchone()["id"]
    with db.transaction(conn):
        iid = db.add_image(conn, a1, None, "x.jpg", "s1")

    with pytest.raises(db.MigrateError) as e:
        with db.transaction(conn):
            db.claim_image(conn, iid, foreign)
    assert e.value.code == "CROSS_ALBUM"


def test_claim_missing_product(conn):
    aid = make_album(conn)
    with db.transaction(conn):
        iid = db.add_image(conn, aid, None, "x.jpg", "s1")
    with pytest.raises(db.MigrateError) as e:
        with db.transaction(conn):
            db.claim_image(conn, iid, 999999)
    assert e.value.code == "NO_PRODUCT"


def test_delete_image(conn):
    aid = make_album(conn)
    with db.transaction(conn):
        iid = db.add_image(conn, aid, None, "x.jpg", "s1")
    with db.transaction(conn):
        res = db.delete_image(conn, iid)
    assert res["stored"] == "s1"
    assert db.image_stats(conn, aid)["total"] == 0


def test_delete_product_cascades_images(conn):
    """删产品要把它的图一起删掉，否则图片变成永远无人认领的孤儿。"""
    aid = make_album(conn, n=2)
    pid = conn.execute("SELECT id FROM products WHERE album_id=? ORDER BY id",
                       (aid,)).fetchone()["id"]
    with db.transaction(conn):
        db.add_image(conn, aid, pid, "x.jpg", "s1")
    with db.transaction(conn):
        conn.execute("DELETE FROM products WHERE id=?", (pid,))
    assert db.image_stats(conn, aid)["total"] == 0


def test_sort_order_per_product(conn):
    aid = make_album(conn, n=2)
    pids = [r["id"] for r in conn.execute(
        "SELECT id FROM products WHERE album_id=? ORDER BY id", (aid,)).fetchall()]
    with db.transaction(conn):
        for i in range(3):
            db.add_image(conn, aid, pids[0], f"a{i}.jpg", f"s{i}")
        for i in range(2):
            db.add_image(conn, aid, pids[1], f"b{i}.jpg", f"t{i}")
    a = db.list_images(conn, aid, product_id=pids[0])
    b = db.list_images(conn, aid, product_id=pids[1])
    assert [x["sort_order"] for x in a] == [0, 1, 2]
    assert [x["sort_order"] for x in b] == [0, 1], "第二个产品要重新从 0 开始"


def test_image_map_groups(conn):
    aid = make_album(conn, n=2)
    pids = [r["id"] for r in conn.execute(
        "SELECT id FROM products WHERE album_id=? ORDER BY id", (aid,)).fetchall()]
    with db.transaction(conn):
        db.add_image(conn, aid, pids[0], "a.jpg", "s1")
        db.add_image(conn, aid, pids[0], "b.jpg", "s2")
        db.add_image(conn, aid, pids[1], "c.jpg", "s3")
        db.add_image(conn, aid, None, "d.jpg", "s4")
    m = db.image_map(conn, aid)
    assert len(m[pids[0]]) == 2 and len(m[pids[1]]) == 1
    assert None not in m


def test_touch_images_marks_dirty_and_bumps(conn):
    aid = make_album(conn, n=2)
    pids = [r["id"] for r in conn.execute(
        "SELECT id FROM products WHERE album_id=? ORDER BY id", (aid,)).fetchall()]
    with db.transaction(conn):
        conn.execute("UPDATE products SET dirty=0")
        conn.execute("UPDATE albums SET packed_revision=0")
    before = conn.execute("SELECT revision FROM albums WHERE id=?", (aid,)).fetchone()["revision"]

    with db.transaction(conn):
        db.touch_images(conn, aid, [pids[0], pids[0], None])

    after = conn.execute("SELECT revision FROM albums WHERE id=?", (aid,)).fetchone()["revision"]
    assert after == before + 1, "一次导入只该 +1，不该按图片数量跳号"
    dirty = [r["dirty"] for r in conn.execute(
        "SELECT dirty FROM products WHERE album_id=? ORDER BY id", (aid,)).fetchall()]
    assert dirty == [1, 0]
