"""
型号级参数与型号级图片。

为什么单独一个文件
------------------
这两个特性共用一条语义边界：「型号自己的值」与「跟随产品级」必须分得开。
之前两者被 DEFAULT '{}' 压成同一个值，用户清空某个型号的参数后，
界面会显示成「跟随产品」，参数又长回来了；型号图混进产品级图里，
产品封面变成某个接口的照片。

验证重点
--------
1. spec 三态：None 跟随产品级 / {} 显式没有参数 / {...} 自己的表
2. update_variant 的 clear_spec 与 spec 冲突时报错，不静默取其一
3. 型号图不进 image_map（产品封面），进 variant_image_map
4. 同一张图可以既挂产品又挂型号，唯一索引不会误判重复
5. 打包数据里型号带解算后的 spec 与自己的图，产品级 spec 不被覆盖
6. 只有型号有参数/图片时，缺口清单不报 NO_SPEC / NO_IMAGE
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, fx_api, gaps, pack as P


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "vspec.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx.json")
    monkeypatch.setattr(P, "PACKS_DIR", tmp_path / "packs")
    # 图片落盘目录也要指到临时区，否则 images.save 会写进真实的
    # server/data/images，而 build 在临时目录里找不到它 → 全算 missing。
    from server import images as _images
    monkeypatch.setattr(_images, "IMAGES_DIR", tmp_path / "images")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯", "CNY", 0)
        pid = db.create_product(conn, aid, "Y220", name="汽车大灯 Y220",
                                spec={"Volt": "12V", "Chip": "CSP"})
    conn.close()
    return {"album_id": aid, "product_id": pid, "db": dbp, "tmp": tmp_path}


def body(obj):
    if hasattr(obj, "body"):
        return json.loads(obj.body)
    return obj


def variant_row(vid):
    conn = db.connect()
    try:
        return db._variant_dict(conn.execute(
            f"SELECT {db.VARIANT_COLS} FROM product_variants WHERE id = ?",
            (vid,)).fetchone())
    finally:
        conn.close()


# ---------------------------------------------------------------- spec 三态

def test_spec_defaults_to_follow_product(env):
    """不传 spec 建型号 → 库里是 NULL → 展示时用产品级参数。"""
    pid = env["product_id"]
    r = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))
    vid = r["variant"]["id"]

    assert r["variant"]["spec"] is None
    assert variant_row(vid)["spec"] is None

    conn = db.connect()
    try:
        prod = db.get_product(conn, pid)
    finally:
        conn.close()
    assert db.effective_spec(prod["spec"], None) == {"Volt": "12V", "Chip": "CSP"}


def test_spec_empty_object_means_no_spec(env):
    """
    显式给 {} 表示这个型号确实没有参数 —— 与「跟随产品级」必须区分。
    否则用户清空型号参数后，界面上参数会从产品级长回来。
    """
    pid = env["product_id"]
    r = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4", spec={})))
    vid = r["variant"]["id"]

    assert r["variant"]["spec"] == {}
    assert variant_row(vid)["spec"] == {}

    conn = db.connect()
    try:
        prod = db.get_product(conn, pid)
    finally:
        conn.close()
    # 整体替换：型号表是 {} 就是空，不会回落到产品级
    assert db.effective_spec(prod["spec"], {}) == {}


def test_variant_spec_is_full_replacement(env):
    """型号参数是完整表，不与产品级做键级合并。"""
    pid = env["product_id"]
    r = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H7", spec={"Volt": "24V"})))
    vid = r["variant"]["id"]

    conn = db.connect()
    try:
        prod = db.get_product(conn, pid)
        v = [x for x in db.list_variants(conn, pid) if x["id"] == vid][0]
    finally:
        conn.close()

    eff = db.effective_spec(prod["spec"], v["spec"])
    assert eff == {"Volt": "24V"}          # Chip 不继承
    assert "Chip" not in eff


# ---------------------------------------------------------------- update 路径

def test_update_variant_spec(env):
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H1")))["variant"]["id"]

    body(fx_api.variant_update(
        vid, fx_api.VariantUpdateIn(spec={"Volt": "12V", "Lumen": "8000"})))
    assert variant_row(vid)["spec"] == {"Volt": "12V", "Lumen": "8000"}

    # 再传 {} → 显式清空，不是跟随产品级
    body(fx_api.variant_update(vid, fx_api.VariantUpdateIn(spec={})))
    assert variant_row(vid)["spec"] == {}


def test_clear_spec_returns_to_follow(env):
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H1", spec={"Volt": "12V"})))["variant"]["id"]
    assert variant_row(vid)["spec"] == {"Volt": "12V"}

    body(fx_api.variant_update(vid, fx_api.VariantUpdateIn(clear_spec=True)))
    assert variant_row(vid)["spec"] is None


def test_clear_spec_conflicts_with_value(env):
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H1")))["variant"]["id"]

    r = fx_api.variant_update(
        vid, fx_api.VariantUpdateIn(spec={"Volt": "12V"}, clear_spec=True))
    assert r.status_code == 400
    assert body(r)["error"]["code"] == "CONFLICT"


def test_patch_with_only_spec_is_not_rejected(env):
    """
    「只改参数」是最常见的编辑动作。校验「没有任何要修改的字段」时
    漏掉 spec，会让这个请求被 400 挡掉，而用户只是想补个参数。
    """
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H1")))["variant"]["id"]

    r = fx_api.variant_update(vid, fx_api.VariantUpdateIn(spec={"Volt": "12V"}))
    assert r["ok"] is True


# ---------------------------------------------------------------- 型号图

def _add_img(env, product_id, stored, variant_id=None, filename=None):
    conn = db.connect()
    try:
        with db.transaction(conn):
            return db.add_image(
                conn, env["album_id"], product_id,
                filename or f"{stored}.jpg", stored, variant_id=variant_id)
    finally:
        conn.close()


def test_variant_image_not_in_product_map(env):
    """
    型号图不能进 image_map：产品卡片用第一张产品级图当封面，
    型号图混进去会让封面变成某个接口的照片。
    """
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H4")))["variant"]["id"]

    _add_img(env, pid, "aaaa1111")
    _add_img(env, pid, "bbbb2222", variant_id=vid)

    conn = db.connect()
    try:
        pmap = db.image_map(conn, env["album_id"])
        vmap = db.variant_image_map(conn, env["album_id"])
    finally:
        conn.close()

    assert [i["stored"] for i in pmap[pid]] == ["aaaa1111"]
    assert [i["stored"] for i in vmap[vid]] == ["bbbb2222"]


def test_list_images_scopes(env):
    """list_images 三种范围：产品级 / 型号级 / 只看型号图。"""
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H4")))["variant"]["id"]
    _add_img(env, pid, "aaaa1111")
    _add_img(env, pid, "bbbb2222", variant_id=vid)

    conn = db.connect()
    try:
        prod_level = db.list_images(conn, env["album_id"], product_id=pid)
        var_level = db.list_images(conn, env["album_id"], variant_id=vid)
        var_only = db.list_images(conn, env["album_id"], product_id=pid,
                                  variant_only=True)
    finally:
        conn.close()

    assert [i["stored"] for i in prod_level] == ["aaaa1111"]
    assert [i["stored"] for i in var_level] == ["bbbb2222"]
    assert [i["stored"] for i in var_only] == ["bbbb2222"]


def test_same_image_on_product_and_variant(env):
    """
    同一张图既挂产品又挂型号是合法的（一张实拍图两处都用）。
    唯一索引带了 variant_id，不该把它判成重复而丢掉。
    """
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H4")))["variant"]["id"]

    a = _add_img(env, pid, "cccc3333")
    b = _add_img(env, pid, "cccc3333", variant_id=vid)
    assert a is not None
    assert b is not None
    assert a != b


def test_claim_image_to_variant_sets_product(env):
    """认领到型号时，product_id 由型号反查，不要求前端传。"""
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H4")))["variant"]["id"]
    iid = _add_img(env, None, "dddd4444")

    r = body(fx_api.image_claim(
        iid, fx_api.ImageClaimIn(variant_id=vid)))
    assert r["to_product_id"] == pid
    assert r["to_variant_id"] == vid


def test_claim_image_cross_product_rejected(env):
    """型号不属于该产品时报错，不静默改写归属。"""
    conn = db.connect()
    try:
        with db.transaction(conn):
            other = db.create_product(conn, env["album_id"], "OTHER", name="别的")
    finally:
        conn.close()

    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H4")))["variant"]["id"]
    iid = _add_img(env, None, "eeee5555")

    r = fx_api.image_claim(iid, fx_api.ImageClaimIn(
        product_id=other, variant_id=vid))
    assert r.status_code == 400
    assert body(r)["error"]["code"] == "CROSS_PRODUCT"


def test_claim_back_to_unclaimed_clears_variant(env):
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H4")))["variant"]["id"]
    iid = _add_img(env, pid, "ffff6666", variant_id=vid)

    r = body(fx_api.image_claim(iid, fx_api.ImageClaimIn()))
    assert r["to_product_id"] is None
    assert r["to_variant_id"] is None

    conn = db.connect()
    try:
        assert db.list_images(conn, env["album_id"], unclaimed=True)[0]["id"] == iid
    finally:
        conn.close()


def test_delete_variant_cascades_its_images(env):
    """删型号要带走它的图记录（外键 CASCADE），否则留下永远显示不出来的孤儿图。"""
    pid = env["product_id"]
    vid = body(fx_api.variant_create(
        pid, fx_api.VariantCreateIn(code="H4")))["variant"]["id"]
    _add_img(env, pid, "9999aaaa", variant_id=vid)

    conn = db.connect()
    try:
        with db.transaction(conn):
            db.delete_variant(conn, vid)
        left = conn.execute(
            "SELECT COUNT(*) AS n FROM images WHERE variant_id = ?", (vid,)
        ).fetchone()["n"]
    finally:
        conn.close()
    assert int(left) == 0


# ---------------------------------------------------------------- 打包

def _pack_data(env):
    conn = db.connect()
    try:
        return P.collect(conn, env["album_id"])
    finally:
        conn.close()


def test_pack_carries_variant_spec(env):
    """
    型号 spec 在包里必须是解算后的结果：查看器不懂继承规则，
    拿到 None 就没法显示参数。
    """
    pid = env["product_id"]
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(
        code="H1", price_base_cents=18800)))
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(
        code="H4", price_base_cents=19800, spec={"Volt": "24V"})))

    data = _pack_data(env)
    vs = data["products"][0]["variants"]
    by_code = {v["code"]: v for v in vs}

    assert by_code["H1"]["spec"] == {"Volt": "12V", "Chip": "CSP"}   # 跟随产品
    assert by_code["H4"]["spec"] == {"Volt": "24V"}                  # 自己的表
    # 产品级参数不被型号覆盖影响
    assert data["products"][0]["spec"] == {"Volt": "12V", "Chip": "CSP"}


def test_pack_carries_variant_images(env):
    pid = env["product_id"]
    vid = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(
        code="H4", price_base_cents=19800)))["variant"]["id"]
    _add_img(env, pid, "aaaa1111")
    _add_img(env, pid, "bbbb2222", variant_id=vid)

    data = _pack_data(env)
    p = data["products"][0]
    assert [i["stored"] for i in p["images"]] == ["aaaa1111"]
    assert [i["stored"] for i in p["variants"][0]["images"]] == ["bbbb2222"]


def test_pack_image_count_includes_variant_images(env):
    """
    image_count 是给用户看的「包里有多少张图」。
    只算产品图会让带型号图的画册少报，用户以为图丢了。
    """
    from PIL import Image
    import io

    pid = env["product_id"]
    vid = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(
        code="H4", price_base_cents=19800)))["variant"]["id"]

    def jpg(color):
        buf = io.BytesIO()
        Image.new("RGB", (800, 600), color).save(buf, "JPEG")
        return buf.getvalue()

    # 真落盘，否则 build 会把它们算进 missing 而不是 image_count。
    # stored 必须用 save() 返回的那个（内容 sha1），自己编一个名字
    # 会和磁盘上的文件对不上，build 找不到就全算 missing。
    from server import images as _images
    for name, color, v in (("p1.jpg", (200, 60, 40), None),
                           ("h4.jpg", (40, 60, 200), vid)):
        info = _images.save(env["album_id"], name, jpg(color))
        conn = db.connect()
        try:
            with db.transaction(conn):
                db.add_image(conn, env["album_id"], pid, name,
                             info["stored"], variant_id=v)
        finally:
            conn.close()

    conn = db.connect()
    try:
        built = P.build(conn, env["album_id"])
    finally:
        conn.close()
    assert built["image_count"] == 2
    assert built["missing_images"] == 0


# ---------------------------------------------------------------- 缺口判定

def test_gap_no_spec_ignores_variant_spec(env):
    """
    产品级没参数、但型号各有参数时，客户能看到规格 —— 不该报 NO_SPEC。
    """
    pid = env["product_id"]
    conn = db.connect()
    try:
        with db.transaction(conn):
            db.update_product_info(conn, pid, spec={})
    finally:
        conn.close()

    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(
        code="H1", price_base_cents=18800, spec={"Volt": "12V"})))

    conn = db.connect()
    try:
        g = gaps.album_gaps(conn, env["album_id"])
    finally:
        conn.close()
    # 只看参数类缺口：本用例没放真实图片文件，NO_IMAGE / BROKEN 是环境噪声
    assert g["summary"]["no_spec"] == 0


def test_gap_no_spec_when_nothing_anywhere(env):
    """产品级与型号都没参数才报。"""
    pid = env["product_id"]
    conn = db.connect()
    try:
        with db.transaction(conn):
            db.update_product_info(conn, pid, spec={})
    finally:
        conn.close()
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(
        code="H1", price_base_cents=18800)))

    conn = db.connect()
    try:
        g = gaps.album_gaps(conn, env["album_id"])
    finally:
        conn.close()
    assert g["summary"]["no_spec"] == 1
    assert "NO_SPEC" in [x["type"] for x in g["gaps"]]


def test_gap_no_image_counts_variant_images(env):
    """只有型号图也算有图，不报 NO_IMAGE。"""
    pid = env["product_id"]
    vid = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(
        code="H4", price_base_cents=19800)))["variant"]["id"]
    _add_img(env, pid, "bbbb2222", variant_id=vid)

    conn = db.connect()
    try:
        g = gaps.album_gaps(conn, env["album_id"])
    finally:
        conn.close()
    assert g["summary"]["no_image"] == 0
