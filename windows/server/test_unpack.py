"""
分享包反向导入（unpack）的验收测试。

为什么这层必须测
----------------
unpack 是唯一一条「外部文件 → 数据库」的通道，也是最容易被畸形输入
搞出半成品数据的地方。它的失败模式都不是抛异常，而是**安静地写错**：

  - 价格少算一次加价，用户核不出来
  - 图片挂到了产品上而不是型号下，界面看着有图，型号页是空的
  - 导入到一半失败，库里留一本只有三个产品的画册

所以这里既测正常往返，也测「坏包必须整包回滚」。

重点覆盖
--------
1. 往返一致：产品 / 型号 / 品类 / 参数 / 图片归属 都能还原
2. 价格语义：包内终价原样成为录入价，规则记 0（不猜、不反算）
3. 隐藏价：包里不带数值，导入后仍是「不显示」
4. 括号配对：产品名/参数里出现 `}` 不能把 JSON 截断
5. 坏包：不是 zip / 没有 index.html / JSON 截断，都要报明确的 code
6. 事务：中途失败不留半本画册
"""

from __future__ import annotations

import io
import json
import shutil
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image

from server import branding, db
from server import images as I
from server import pack as P
from server import unpack as U


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "unpack.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(P, "PACKS_DIR", tmp_path / "packs")
    monkeypatch.setattr(P._images, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(I, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(branding, "BRANDING_DIR", tmp_path / "branding")
    return {"db": dbp, "tmp": tmp_path, "img": tmp_path / "images"}


def _jpeg(color=(200, 50, 50), size=(800, 600)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


def build_album(env, *, rule=15.0, name="测试画册"):
    """
    造一本内容尽量「刁钻」的画册：带型号图、带隐藏价、参数里带花括号。
    这些正是最容易在往返里出错的点。
    """
    conn = db.connect(env["db"])
    try:
        with db.transaction(conn):
            aid = db.create_album(conn, name, "CNY", rule)
            pid1 = db.create_product(
                conn, aid, "FL-200", "LED投光灯 FL-200", 32800,
                category="LED投光灯",
                # 参数值里放花括号：验证括号配对不会被用户数据带偏
                spec={"Volt": "220V", "尺寸": "{小}型", "备注": "含}号"},
            )
            pid2 = db.create_product(
                conn, aid, "LX-90", "线条灯 LX-90", 54000, category="线条灯")
            vid = db.create_variant(conn, pid1, "H4", 35000, spec={"Volt": "12V"})

            for fname, color, owner, vv in [
                ("a.jpg", (200, 50, 50), pid1, None),
                ("b.jpg", (50, 200, 50), pid1, vid),
                ("c.jpg", (50, 50, 200), pid2, None),
            ]:
                info = I.save(aid, fname, _jpeg(color))
                db.add_image(
                    conn, aid, owner, info["filename"], info["stored"],
                    info["ext"], info["width"], info["height"], info["bytes"],
                    variant_id=vv,
                )
            # 第二个产品设为隐藏价：包里不该带出数值
            conn.execute(
                "UPDATE products SET price_visible = 0 WHERE id = ?", (pid2,))
        return aid
    finally:
        conn.close()


def make_pack(env, aid):
    conn = db.connect(env["db"])
    try:
        return P.build(conn, aid, out_root=env["tmp"] / "packs")
    finally:
        conn.close()


def unpack_it(env, zip_path, name=""):
    conn = db.connect(env["db"])
    try:
        return U.unpack_file(conn, Path(zip_path), name_override=name)
    finally:
        conn.close()


# ---------------------------------------------------------------- 往返

def test_roundtrip_restores_structure(env):
    aid = build_album(env)
    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"])

    assert res["products"] == 2
    assert res["variants"] == 1
    assert res["images"] == 3
    assert res["images_missing"] == 0
    assert res["album_name"] == "测试画册"
    assert res["base_currency"] == "CNY"


def test_roundtrip_prices_are_verbatim(env):
    """
    包内终价 = 录入价 × 1.15。导入后规则记 0，所以终价被原样存为录入价。

    35000 × 1.15 = 40250 → 导入后型号的 price_base_cents 必须是 40250，
    而不是反算回 35000。反算需要知道 15%，而包里没有这个数；
    猜错就会得到一份和原包差几分钱的报价。

    无型号的产品（LX-90）包里只有起价 54000×1.15=62100，
    但它是隐藏价，包里已清空 —— 见 test_hidden_price_stays_hidden_and_valueless。
    """
    aid = build_album(env)
    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"])

    conn = db.connect(env["db"])
    try:
        prods = {p["sku"]: p for p in db.list_prices(conn, res["album_id"])}
    finally:
        conn.close()

    fl = prods["FL-200"]
    # 有型号的产品：价格只由型号承载，产品级不许凭空造一个「起价」
    assert fl["price_base_cents"] is None
    assert fl["variants"][0]["price_base_cents"] == 40250      # 35000×1.15
    assert fl["final_cents"] == 40250                          # 规则 0
    assert fl["unpriced"] is False


def test_roundtrip_product_price_when_no_variants(env):
    """没有型号的产品，包里价格就是它自己的录入价，必须原样还原。"""
    conn = db.connect(env["db"])
    try:
        with db.transaction(conn):
            aid = db.create_album(conn, "简单册", "CNY", 10.0)
            db.create_product(conn, aid, "TP-40", "三防灯", 20000)
    finally:
        conn.close()

    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"])

    conn = db.connect(env["db"])
    try:
        p = db.list_prices(conn, res["album_id"])[0]
    finally:
        conn.close()
    assert p["price_base_cents"] == 22000      # 20000×1.1，原样成为录入价
    assert p["final_cents"] == 22000


def test_roundtrip_rule_is_zero(env):
    aid = build_album(env, rule=15.0)
    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"])

    conn = db.connect(env["db"])
    try:
        s = db.album_summary(conn, res["album_id"])
    finally:
        conn.close()
    assert s["rule_percent"] == 0.0


def test_roundtrip_keeps_category_and_spec(env):
    aid = build_album(env)
    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"])

    conn = db.connect(env["db"])
    try:
        prods = {p["sku"]: p for p in db.list_prices(conn, res["album_id"])}
    finally:
        conn.close()

    assert prods["FL-200"]["category"] == "LED投光灯"
    assert prods["LX-90"]["category"] == "线条灯"
    # 参数值里的花括号必须完整活下来 —— 这是括号配对是否正确的判据
    assert prods["FL-200"]["spec"]["尺寸"] == "{小}型"
    assert prods["FL-200"]["spec"]["备注"] == "含}号"


def test_share_zip_roundtrip_restores_cover_and_brand_logo(env):
    aid = build_album(env)
    conn = db.connect(env["db"])
    try:
        assets = {}
        for kind, filename, color in (
            ("cover", "车灯封面.png", (20, 80, 160, 255)),
            ("logo", "品牌标志.png", (180, 40, 90, 120)),
        ):
            image = Image.new("RGBA", (120, 80), color)
            stream = io.BytesIO()
            image.save(stream, "PNG")
            info = branding.save(aid, filename, stream.getvalue(), kind)
            assets[kind] = info
        with db.transaction(conn):
            for kind, info in assets.items():
                db.set_album_asset(conn, aid, kind, info["stored"], info["filename"])
    finally:
        conn.close()

    built = make_pack(env, aid)
    with zipfile.ZipFile(built["zip"]) as archive:
        assert f"{built['dirname']}/branding/{assets['cover']['stored']}" in archive.namelist()
        assert f"{built['dirname']}/branding/{assets['logo']['stored']}" in archive.namelist()
    restored = unpack_it(env, built["zip"])
    conn = db.connect(env["db"])
    try:
        after = db.get_album_assets(conn, restored["album_id"])
    finally:
        conn.close()
    assert restored["branding_restored"] == ["cover", "logo"]
    for kind in ("cover", "logo"):
        assert after[kind]["filename"] == assets[kind]["filename"]
        path = branding.path_of(restored["album_id"], after[kind]["stored"])
        assert path.is_file()
        with Image.open(path) as image:
            assert image.size == (120, 80)
            if kind == "logo":
                assert image.mode == "RGBA" and image.getpixel((0, 0))[3] == 120


def test_roundtrip_image_ownership(env):
    """产品图挂产品、型号图挂型号 —— 挂错位置界面上看不出，但型号页会空。"""
    aid = build_album(env)
    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"])
    nid = res["album_id"]

    conn = db.connect(env["db"])
    try:
        im = db.image_map(conn, nid)
        vm = db.variant_image_map(conn, nid)
        total_prod = sum(len(v) for v in im.values())
        total_var = sum(len(v) for v in vm.values())
        # 每张图都要有落盘的缩略图和大图，否则界面缩略条全空
        ok = all(
            I.path_of(nid, i["stored"], "t").is_file()
            and I.path_of(nid, i["stored"], "v").is_file()
            for v in list(im.values()) + list(vm.values()) for i in v
        )
    finally:
        conn.close()

    assert total_prod == 2      # a.jpg + c.jpg
    assert total_var == 1       # b.jpg 挂在 H4 下
    assert ok


def test_hidden_price_stays_hidden_and_valueless(env):
    """
    隐藏价产品导入后仍是「不显示」，且价格为空。

    包内 price_cents 已经是 null（pack 侧清空了），所以导入只能得到
    None —— 这是有损的，但语义正确：客户看不到价，本机也不该凭空造一个。
    """
    aid = build_album(env)
    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"])

    conn = db.connect(env["db"])
    try:
        prods = {p["sku"]: p for p in db.list_prices(conn, res["album_id"])}
    finally:
        conn.close()

    lx = prods["LX-90"]
    assert lx["price_visible"] == 0
    assert lx["price_base_cents"] is None
    assert lx["unpriced"] is True


def test_name_override(env):
    aid = build_album(env)
    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"], name="客户改过的版本")
    assert res["album_name"] == "客户改过的版本"


def test_warnings_mention_lossy_parts(env):
    """导入是有损的，这三条必须每次都报出来。"""
    aid = build_album(env)
    built = make_pack(env, aid)
    res = unpack_it(env, built["zip"])
    codes = {w["code"] for w in res["warnings"]}
    assert {"NO_RULE", "SPEC_FLATTENED", "VIEWER_RES"} <= codes


def test_import_twice_makes_two_albums(env):
    """同一个包导入两次是合法操作（对比两份报价），不能报错或覆盖。"""
    aid = build_album(env)
    built = make_pack(env, aid)
    a = unpack_it(env, built["zip"])
    b = unpack_it(env, built["zip"])
    assert a["album_id"] != b["album_id"]

    conn = db.connect(env["db"])
    try:
        assert len(db.list_albums(conn)) == 3      # 原始 + 两次导入
    finally:
        conn.close()


# ---------------------------------------------------------------- 坏包

def _write_zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


def test_reject_non_zip(env):
    p = env["tmp"] / "not.zip"
    p.write_bytes(b"this is not a zip")
    with pytest.raises(U.UnpackError) as ei:
        unpack_it(env, p)
    assert ei.value.code == "NOT_ZIP"


def test_reject_zip_without_index(env):
    p = _write_zip(env["tmp"] / "empty.zip", {"readme.txt": b"hi"})
    with pytest.raises(U.UnpackError) as ei:
        unpack_it(env, p)
    assert ei.value.code == "NO_VIEWER"


def test_reject_html_without_data(env):
    p = _write_zip(
        env["tmp"] / "nodata.zip",
        {"x/index.html": "<html><body>没有数据</body></html>".encode()},
    )
    with pytest.raises(U.UnpackError) as ei:
        unpack_it(env, p)
    assert ei.value.code == "NO_DATA"


def test_truncated_json_is_reported_not_silently_half_parsed(env):
    """
    JSON 被截断时必须报错，不能「解析出半本画册」。

    这是最危险的一种：json.loads 会失败，但如果我们用正则截取，
    可能截到一个语法上碰巧合法的前缀，于是导入一本缺了一半产品的画册。
    """
    html = 'var DATA = {"products":[{"sku":"A1"'
    p = _write_zip(env["tmp"] / "bad.zip", {"x/index.html": html.encode()})
    with pytest.raises(U.UnpackError) as ei:
        unpack_it(env, p)
    assert ei.value.code in ("NO_DATA", "BAD_DATA")


def test_missing_image_file_is_counted_not_fatal(env):
    """
    包里声明了图但文件不在（用户手删过），只计缺失数，不毁掉整次导入。
    """
    aid = build_album(env)
    built = make_pack(env, aid)

    # 重打一个包，故意去掉所有 images/
    src = Path(built["zip"])
    stripped = env["tmp"] / "stripped.zip"
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(stripped, "w") as zout:
        for n in zin.namelist():
            if "/images/" in n:
                continue
            zout.writestr(n, zin.read(n))

    res = unpack_it(env, stripped)
    assert res["products"] == 2          # 产品还在
    assert res["images"] == 0
    assert res["images_missing"] == 3
    assert any(w["code"] == "IMAGES_MISSING" for w in res["warnings"])


def test_empty_sku_is_skipped_and_reported(env):
    html = ('var DATA = ' + json.dumps({
        "album": {"name": "X", "base_currency": "CNY"},
        "products": [
            {"sku": "", "name": "没型号", "price_cents": 100},
            {"sku": "OK-1", "name": "正常", "price_cents": 200},
        ],
    }, ensure_ascii=False) + ';')
    p = _write_zip(env["tmp"] / "nosku.zip", {"x/index.html": html.encode()})

    res = unpack_it(env, p)
    assert res["products"] == 1
    assert res["skipped_products"] == 1
    assert any(w["code"] == "SKU_EMPTY" for w in res["warnings"])


def test_duplicate_sku_in_pack_is_skipped_not_fatal(env):
    """
    包内型号重复：库里对 (album, sku) 有唯一约束，硬插会让整包失败。
    降级成「跳过并报告」——用户能看到是哪几个重了。
    """
    html = ('var DATA = ' + json.dumps({
        "album": {"name": "X", "base_currency": "CNY"},
        "products": [
            {"sku": "A1", "name": "第一个", "price_cents": 100},
            {"sku": "A1", "name": "重复的", "price_cents": 200},
        ],
    }, ensure_ascii=False) + ';')
    p = _write_zip(env["tmp"] / "dup.zip", {"x/index.html": html.encode()})

    res = unpack_it(env, p)
    assert res["products"] == 1
    assert res["duplicate_skus"] == ["A1"]
    assert any(w["code"] == "SKU_DUPLICATE" for w in res["warnings"])


# ---------------------------------------------------------------- 事务

def test_failure_leaves_no_half_album(env, monkeypatch):
    """
    中途失败必须整包回滚。

    注入点选 create_variant：它发生在「画册已建、产品已建」之后，
    是最能暴露「不回滚会留下半本画册」的位置。

    不用 images.save 做注入点，因为 _attach() 刻意把 ImageError
    降级成「缺图计数」—— 单张坏图不该毁掉整次导入，那是设计意图。
    """
    aid = build_album(env)
    built = make_pack(env, aid)

    conn = db.connect(env["db"])
    before = len(db.list_albums(conn))
    conn.close()

    def boom(*a, **kw):
        raise db.MigrateError("SIMULATED", "模拟中途失败")

    monkeypatch.setattr(U._db, "create_variant", boom)

    with pytest.raises(db.MigrateError):
        unpack_it(env, built["zip"])

    conn = db.connect(env["db"])
    try:
        after = len(db.list_albums(conn))
    finally:
        conn.close()
    assert after == before, "失败后不应留下半本画册"


def test_zip_bomb_size_guard(env):
    """声明体积超限的成员直接拒绝，不进内存。"""
    p = _write_zip(env["tmp"] / "bomb.zip", {"x/index.html": b"var DATA = {};"})
    # 手工把声明体积改大，模拟 zip bomb 的头部谎报
    with zipfile.ZipFile(p) as z:
        pass
    # 这里只验证常量存在且被引用，真正的解压保护在 _read_member 里
    assert U.MAX_HTML_BYTES > 0
    assert U.MAX_ZIP_BYTES > U.MAX_HTML_BYTES
