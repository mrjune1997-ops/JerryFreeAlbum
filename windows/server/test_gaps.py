"""
缺口清单的回归测试。

锁死三件事：
  1. 四类缺口各自能被识别（缺价 / 缺图 / 缺参数 / 图文件丢失）
  2. 「能不能打包」的判定与打包接口一致 —— 清单说能打，打包就不能拦
  3. 有型号的产品缺价时，清单要指名是哪个型号没报价

第 2 条是这一层的存在理由：之前打包页的检查、打包接口、包内产物
三处各算一遍，用户看到「全部通过」却被打包拦下的情形是真实发生过的。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, gaps, images as IMG
from server import fx_api, pack as P


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "gaps.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(IMG, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx_latest.json")
    monkeypatch.setattr(P, "PACKS_DIR", tmp_path / "packs")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "缺口测试", "CNY", 0)
    conn.close()
    return {"db": dbp, "album_id": aid}


def _product(aid, sku, price=None, spec=None, category=""):
    conn = db.connect()
    try:
        with db.transaction(conn):
            pid = db.create_product(conn, aid, sku=sku, name=sku,
                                    category=category,
                                    price_base_cents=price,
                                    spec=spec or {})
        return pid
    finally:
        conn.close()


def _image(aid, pid, stored):
    """造一条图片记录 + 落一个真的 _v 文件（否则会被判成 BROKEN）。"""
    conn = db.connect()
    try:
        with db.transaction(conn):
            iid = db.add_image(conn, aid, pid, f"{stored}.jpg", stored)
    finally:
        conn.close()
    p = IMG.path_of(aid, stored, "v")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\xff\xd8\xff\xd9")
    return iid


def _variant(pid, code, price=None):
    conn = db.connect()
    try:
        with db.transaction(conn):
            return db.create_variant(conn, pid, code=code,
                                     price_base_cents=price)
    finally:
        conn.close()


def _report(aid):
    conn = db.connect()
    try:
        return gaps.album_gaps(conn, aid)
    finally:
        conn.close()


# ------------------------------------------------------------------ 四类缺口

def test_unpriced_without_variants(env):
    """
    没填录入价 → 清单里必须报出来，但它**不再阻塞打包**。

    1.3.0 起：缺价产品照常进包并渲染成「询价」。真正的硬阻塞只剩
    「图文件在磁盘上丢了」—— 那种情况包里会静默缺图，发出去才发现。
    """
    aid = env["album_id"]
    _product(aid, "A-1", price=None, spec={"volt": "12V"})
    _image(aid, None, "s1")

    r = _report(aid)
    unp = [g for g in r["gaps"] if g["type"] == "UNPRICED"]
    assert len(unp) == 1
    assert unp[0]["detail"] == "没有录入价"
    assert r["summary"]["can_pack"] is True
    # 仍然要能被界面数出来，否则用户不知道整册有多少款在询价
    assert r["summary"]["unpriced"] == 1


def test_unpriced_names_the_missing_variant(env):
    """
    型号全都没填价、产品级也没有价 —— 整品询价。

    variant_codes 要把这几个型号列出来，否则用户只能一个个点开找。
    1.3.0 之前「只填了一款价」也算整品缺价；现在只要有一个型号有价，
    整品就有价可显示，缺的那几个走 VARIANT_INQUIRY（见下一条）。
    所以这条用例必须让**所有**型号都空价，才落在 UNPRICED 上。
    """
    aid = env["album_id"]
    pid = _product(aid, "X900", spec={"volt": "12V"})     # 产品级无价
    _variant(pid, "H1", None)
    _variant(pid, "H4", None)
    _variant(pid, "H7", None)

    r = _report(aid)
    unp = [g for g in r["gaps"] if g["type"] == "UNPRICED"]
    assert len(unp) == 1
    assert unp[0]["variant_codes"] == ["H1", "H4", "H7"]
    assert "H1" in unp[0]["detail"] and "H7" in unp[0]["detail"]


def test_partial_variant_without_product_price_is_inquiry(env):
    """
    部分型号缺价、产品级也没有录入价 → 缺的那几个是「询价」，不是「统一价」。

    这是最容易弄错的一种组合。产品整体因为有 H1 的价而「有价」，
    但 H4 既没有自己的价、也没有产品级价可回落 —— 客户看到的是询价。
    早期实现把它误报成「将按录入价统一」，等于告诉用户 H4 和 H1 同价，
    而发出去的版面是「询价」，谈价时直接对不上。
    """
    aid = env["album_id"]
    pid = _product(aid, "Y220", spec={"volt": "12V"})     # 产品级无价
    _variant(pid, "H1", 18800)
    _variant(pid, "H4", None)

    r = _report(aid)
    assert not [g for g in r["gaps"] if g["type"] == "UNPRICED"], "整品有价，不该报 UNPRICED"
    assert not [g for g in r["gaps"] if g["type"] == "VARIANT_FALLBACK"], \
        "没有录入价可回落，不能报「将按录入价统一」"

    vin = [g for g in r["gaps"] if g["type"] == "VARIANT_INQUIRY"]
    assert len(vin) == 1
    assert vin[0]["variant_codes"] == ["H4"]
    assert "询价" in vin[0]["detail"]
    assert r["summary"]["variant_inquiry"] == 1
    assert r["summary"]["variant_fallback"] == 0


def test_partial_variant_price_falls_back_instead_of_inquiring(env):
    """
    型号部分缺价、但产品级有价 → 整品不算询价，缺价的型号吃统一价。

    这是 1.3.0 的核心语义变更。旧规则把这种情况算成「缺价」，
    用户为了让画册能出包，只能给 H4 随便填个数字 —— 于是库里多了一条
    假价，客户按那个数字来谈，直接谈崩。真实业务里「H4 和 H1 同价」
    远比「H4 还没谈」常见。

    仍然要报 VARIANT_FALLBACK：这一款在吃统一价，谈价时不能把它
    当成单独报过价的型号。
    """
    aid = env["album_id"]
    pid = _product(aid, "Y220", price=18800, spec={"volt": "12V"})
    _variant(pid, "H1", 18800)
    _variant(pid, "H4", None)

    r = _report(aid)
    assert [g for g in r["gaps"] if g["type"] == "UNPRICED"] == []
    fb = [g for g in r["gaps"] if g["type"] == "VARIANT_FALLBACK"]
    assert len(fb) == 1
    assert fb[0]["variant_codes"] == ["H4"]
    assert r["summary"]["variant_fallback"] == 1
    assert r["summary"]["unpriced"] == 0
    assert r["summary"]["can_pack"] is True


def test_priced_variants_not_reported(env):
    aid = env["album_id"]
    pid = _product(aid, "Y220", spec={"volt": "12V"})
    _variant(pid, "H1", 18800)
    _variant(pid, "H4", 19800)

    r = _report(aid)
    assert [g for g in r["gaps"] if g["type"] == "UNPRICED"] == []
    assert r["summary"]["can_pack"] is True


def test_no_image_reported_but_not_blocking(env):
    """
    没图是内容质量问题，不是打包阻塞项 ——
    老画册里只有参数没有图的产线很常见，拦下来等于让它们永远打不了包。
    """
    aid = env["album_id"]
    _product(aid, "A-1", price=10000, spec={"volt": "12V"})

    r = _report(aid)
    assert r["summary"]["no_image"] == 1
    assert [g["type"] for g in r["gaps"]] == ["NO_IMAGE"]
    assert r["summary"]["can_pack"] is True


def test_no_spec_reported_but_not_blocking(env):
    aid = env["album_id"]
    _product(aid, "A-1", price=10000, spec={})

    r = _report(aid)
    assert r["summary"]["no_spec"] == 1
    assert r["summary"]["can_pack"] is True


def test_spec_with_blank_values_counts_as_missing(env):
    """spec 里全是空串 = 没有参数。字段名在但值是空的，客户看到的还是空白。"""
    aid = env["album_id"]
    _product(aid, "A-1", price=10000, spec={"volt": "", "chip": "  "})
    assert _report(aid)["summary"]["no_spec"] == 1


def test_broken_image_is_detected(env):
    aid = env["album_id"]
    pid = _product(aid, "A-1", price=10000, spec={"volt": "12V"})
    _image(aid, pid, "s1")
    IMG.remove(aid, "s1")            # 库里有记录，磁盘上没文件

    r = _report(aid)
    assert r["summary"]["broken"] == 1
    assert [g["type"] for g in r["gaps"]] == ["BROKEN"]
    assert r["summary"]["can_pack"] is False


def test_unclaimed_images_listed_separately(env):
    """
    待认领的图不属于任何产品，因此不进 gaps（那里每条都挂着 product_id），
    但要单独列出来 —— 它们不会进包，用户得知道有这几张没归位。
    """
    aid = env["album_id"]
    conn = db.connect()
    try:
        with db.transaction(conn):
            db.add_image(conn, aid, None, "未知型号.jpg", "u1")
    finally:
        conn.close()

    r = _report(aid)
    assert r["summary"]["unclaimed"] == 1
    assert r["unclaimed"][0]["filename"] == "未知型号.jpg"
    assert r["summary"]["can_pack"] is True


def test_clean_album_has_no_gaps(env):
    aid = env["album_id"]
    pid = _product(aid, "A-1", price=10000, spec={"volt": "12V"})
    _image(aid, pid, "s1")

    r = _report(aid)
    assert r["gaps"] == []
    assert r["summary"]["gap_total"] == 0
    assert r["summary"]["can_pack"] is True


def test_gap_total_counts_every_row(env):
    """gap_total 是逐条计数，不是按产品计数：一个产品可以同时缺价又缺图。"""
    aid = env["album_id"]
    _product(aid, "A-1", price=None, spec={})

    r = _report(aid)
    assert r["summary"]["gap_total"] == 3          # UNPRICED + NO_IMAGE + NO_SPEC
    assert r["summary"]["products"] == 1


# ------------------------------------------------------------------ 与打包同口径

def test_can_pack_matches_pack_endpoint(env):
    """
    清单说不能打，打包接口就必须拦；清单说能打，就必须真的出包。
    两边各算一份的下场是「按钮亮着、点下去被拦」。

    1.3.0：缺价不再是阻塞项，所以这条用例改成「缺价 → 两边都放行」，
    并额外验证真打出来的包里那款确实标成了询价。
    硬阻塞的对照见 test_broken_image_blocks_pack_endpoint。
    """
    aid = env["album_id"]
    _product(aid, "A-1", price=None, spec={"volt": "12V"})

    r = _report(aid)
    assert r["summary"]["can_pack"] is True

    res = fx_api.album_pack(aid)
    assert res["ok"] is True
    # 缺价的那款照常进包，但价格是空的、inquiry 为真
    packed = res["precheck"]
    assert [w["type"] for w in packed["warnings"]] == ["UNPRICED_AS_INQUIRY"]


def test_can_pack_true_then_pack_succeeds(env):
    aid = env["album_id"]
    pid = _product(aid, "A-1", price=10000, spec={"volt": "12V"})
    _image(aid, pid, "s1")

    assert _report(aid)["summary"]["can_pack"] is True
    res = fx_api.album_pack(aid)
    assert res["ok"] is True


def test_broken_image_blocks_pack_endpoint(env):
    """
    图文件丢失必须拦。之前 precheck 的 BROKEN_IMAGE 分支一直存在，
    但没有任何地方给它传过非零值 —— 这条测试就是补上那个缺口。
    """
    aid = env["album_id"]
    pid = _product(aid, "A-1", price=10000, spec={"volt": "12V"})
    _image(aid, pid, "s1")
    IMG.remove(aid, "s1")

    res = fx_api.album_pack(aid)
    assert res.status_code == 409
    assert "BROKEN_IMAGE" in json_types(res)


def json_types(res):
    import json
    body = json.loads(bytes(res.body).decode("utf-8"))
    return [b["type"] for b in body["precheck"]["blockers"]]


# ------------------------------------------------------------------ 删除产品

def test_delete_product_cascades_variants_and_images(env):
    """
    删产品必须连带清掉它的型号与图片归属，否则库里会留下指向
    不存在产品的孤儿行 —— 缺口清单和打包都会去查这些行。
    """
    aid = env["album_id"]
    pid = _product(aid, "Y220", price=10000, spec={"volt": "12V"})
    _variant(pid, "H1", 18800)
    _variant(pid, "H4", 19800)
    _image(aid, pid, "s1")

    conn = db.connect()
    try:
        with db.transaction(conn):
            res = db.delete_product(conn, pid)
        assert res["deleted_images"] == 1
        assert res["sku"] == "Y220"
        n_var = conn.execute(
            "SELECT COUNT(*) AS n FROM product_variants WHERE product_id = ?", (pid,)
        ).fetchone()["n"]
        n_img = conn.execute(
            "SELECT COUNT(*) AS n FROM images WHERE product_id = ?", (pid,)
        ).fetchone()["n"]
        assert n_var == 0
        assert n_img == 0
    finally:
        conn.close()


def test_delete_missing_product_raises(env):
    conn = db.connect()
    try:
        with pytest.raises(db.MigrateError) as ei:
            db.delete_product(conn, 99999)
        assert ei.value.code == "NO_PRODUCT"
    finally:
        conn.close()


def test_delete_product_updates_album_summary(env):
    """删完产品，汇总里的产品数要立刻跟着降，而不是等下次重算。"""
    aid = env["album_id"]
    a = _product(aid, "A-1", price=10000, spec={"volt": "12V"})
    b = _product(aid, "A-2", price=20000, spec={"volt": "12V"})

    conn = db.connect()
    try:
        with db.transaction(conn):
            db.delete_product(conn, a)
        s = db.album_summary(conn, aid)
        assert s["product_count"] == 1
        assert s["unpriced_count"] == 0
    finally:
        conn.close()


def test_product_list_carries_image_bytes(env):
    """右栏要按真实体积显示，接口必须把 bytes 带出来。"""
    aid = env["album_id"]
    pid = _product(aid, "A-1", price=10000, spec={"volt": "12V"})
    conn = db.connect()
    try:
        with db.transaction(conn):
            db.add_image(conn, aid, pid, "a.jpg", "s1", bytes_=12345)
    finally:
        conn.close()

    res = fx_api.album_products(aid)
    imgs = res["images"][str(pid)]
    assert imgs[0]["bytes"] == 12345


def test_summary_exposes_image_count(env):
    """
    汇总里必须带图片总数。

    打包页要显示「这个包里有多少张图」，之前前端没有任何可靠来源：
    GAPS 里只有「哪几个产品缺图」和「几张待认领」，
    加起来不等于总张数（有图的产品那部分根本不在里面）。
    没有这个字段，界面只能留空或者编一个数 —— 后者更糟。
    """
    aid = env["album_id"]
    p1 = _product(aid, "A-1", price=10000, spec={"volt": "12V"})
    p2 = _product(aid, "A-2", price=20000, spec={"volt": "12V"})

    # 必须用 _image()（它落真文件）而不是裸 add_image()（只写库）。
    # 只写库的话每张图都会被 broken_images 判成「文件丢了」，
    # can_pack 就是 False —— 而这条用例要验的是「有个数的图不该拦打包」。
    _image(aid, p1, "s1")
    _image(aid, p1, "s2")
    _image(aid, p2, "s3")
    # 待认领的图也算「库里有多少张」，它只是不进包
    _image(aid, None, "s4")

    conn = db.connect()
    try:
        s = gaps.album_gaps(conn, aid)["summary"]
    finally:
        conn.close()

    assert s["images"] == 4, s
    assert s["unclaimed"] == 1, s
    # 图数与「能不能打包」无关：1.3.0 起连缺价都不阻塞，只有图文件丢失才拦
    assert s["can_pack"] is True


def test_summary_image_count_empty_album(env):
    """空册是 0，不是缺字段。0 和「不知道」在界面上是两件事。"""
    aid = env["album_id"]
    conn = db.connect()
    try:
        s = gaps.album_gaps(conn, aid)["summary"]
    finally:
        conn.close()

    assert "images" in s
    assert s["images"] == 0

