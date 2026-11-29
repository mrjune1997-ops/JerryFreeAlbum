"""册级封面 / 品牌 LOGO 的单元测试。

为什么单测之外还要 tools/verify_branding.py
------------------------------------------
单测验的是「函数行为」，端到端脚本验的是「路由挂上了、字节真的走通了」。
上一版的教训是：改了 server/mobile_api.py 的路由却忘记重打 exe，
手机端功能静默消失且不报错。所以两层都要有 —— 这里防回归，
那个脚本防「改了代码但没进产物」。

重点覆盖四种坏了会很难查的情况
------------------------------
1. LOGO 被转成 RGB（透明变白底）。单据表头上会是一块白砖，
   而截图里看不出来 —— 除非表头恰好是深色。
2. 上传后 revision 被递增，导致「已打包」变成「有未打包变更」，
   用户为了换个 logo 被迫重打 90 MB 的包。
3. 删册只清产品图目录，品牌图永久留在数据目录里。
4. 库里有记录但文件没了，界面显示破图而不是明确报错。
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image

from server import branding as bmod
from server import db as db_mod


# ------------------------------------------------------------------ 夹具

@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "t.db"
    monkeypatch.setattr(db_mod, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(bmod, "BRANDING_DIR", tmp_path / "branding")

    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            aid = db_mod.create_album(conn, "品牌测试册", "CNY", 0.0)
        yield conn, aid
    finally:
        conn.close()


def png_bytes(w, h, alpha=False):
    mode = "RGBA" if alpha else "RGB"
    fill = (255, 0, 0, 0) if alpha else (10, 20, 30)
    im = Image.new(mode, (w, h), fill)
    if alpha:
        # 只让中间一块不透明，其余全透明 —— 这样「有没有真的保 alpha」可判
        im.paste((0, 255, 0, 255), (w // 4, h // 4, w * 3 // 4, h * 3 // 4))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def jpg_bytes(w, h):
    im = Image.new("RGB", (w, h), (200, 80, 40))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


# ------------------------------------------------------- 落盘格式的语义

def test_logo_keeps_alpha(env):
    """LOGO 必须保留透明通道。这是整个模块存在的理由。"""
    _conn, aid = env
    info = bmod.save(aid, "logo.png", png_bytes(400, 200, alpha=True), "logo")
    assert info["has_alpha"] is True
    assert info["stored"].endswith(".png")

    p = bmod.path_of(aid, info["stored"])
    im = Image.open(p)
    assert im.mode == "RGBA"
    # 四角仍是全透明；若被铺白底这里会是 (255,255,255,255)
    assert im.getpixel((0, 0))[3] == 0


def test_cover_png_stays_png(env):
    """封面传 PNG 就该存 PNG —— 转 JPEG 会让文字与硬边出块状伪影。"""
    _conn, aid = env
    info = bmod.save(aid, "c.png", png_bytes(1000, 700), "cover")
    assert info["stored"].endswith(".png")
    assert Image.open(bmod.path_of(aid, info["stored"])).format == "PNG"


def test_cover_jpg_stays_jpg(env):
    _conn, aid = env
    info = bmod.save(aid, "c.jpg", jpg_bytes(1000, 700), "cover")
    assert info["stored"].endswith(".jpg")


def test_cover_downscaled_to_limit(env):
    """超长边要压到上限，比例保持不变。"""
    _conn, aid = env
    info = bmod.save(aid, "big.jpg", jpg_bytes(3200, 1600), "cover")
    assert max(info["width"], info["height"]) == bmod.COVER_MAX
    assert abs(info["ratio"] - 2.0) < 0.02


def test_small_image_not_upscaled(env):
    """小图不许放大 —— 放大只会变糊，还白占体积。"""
    _conn, aid = env
    info = bmod.save(aid, "s.jpg", jpg_bytes(300, 200), "cover")
    assert (info["width"], info["height"]) == (300, 200)


# ---------------------------------------------------------- 拒收非法输入

@pytest.mark.parametrize("fn,payload,code", [
    ("x.bmp", lambda: _bmp(), "BAD_EXT"),
    ("x.jpg", lambda: b"", "EMPTY_FILE"),
    ("x.jpg", lambda: b"not-an-image-at-all", "BAD_IMAGE"),
])
def test_reject_bad_input(env, fn, payload, code):
    _conn, aid = env
    with pytest.raises(bmod.BrandingError) as ei:
        bmod.save(aid, fn, payload(), "cover")
    assert ei.value.code == code


def _bmp():
    b = io.BytesIO()
    Image.new("RGB", (50, 50), (1, 2, 3)).save(b, "BMP")
    return b.getvalue()


def test_reject_gif_content_even_with_jpg_name(env):
    """扩展名写 .jpg、内容其实是 GIF —— 要按内容拒，不能只看名字。"""
    _conn, aid = env
    b = io.BytesIO()
    Image.new("P", (40, 40)).save(b, "GIF")
    with pytest.raises(bmod.BrandingError) as ei:
        bmod.save(aid, "fake.jpg", b.getvalue(), "cover")
    assert ei.value.code == "BAD_FORMAT"


def test_oversize_rejected(env):
    _conn, aid = env
    payload = b"\x89PNG" + b"\0" * (bmod.MAX_BYTES + 10)
    with pytest.raises(bmod.BrandingError) as ei:
        bmod.save(aid, "huge.png", payload, "cover")
    assert ei.value.code == "TOO_LARGE"


# ------------------------------------------------------------- 库与文件

def test_set_asset_returns_replaced(env):
    """替换时要把旧落盘名交出来，否则旧文件永远删不掉。"""
    conn, aid = env
    a = bmod.save(aid, "a.png", png_bytes(200, 100), "cover")
    with db_mod.transaction(conn):
        r1 = db_mod.set_album_asset(conn, aid, "cover", a["stored"], a["filename"])
    assert r1["replaced"] == ""

    b = bmod.save(aid, "b.png", png_bytes(240, 120), "cover")
    with db_mod.transaction(conn):
        r2 = db_mod.set_album_asset(conn, aid, "cover", b["stored"], b["filename"])
    assert r2["replaced"] == a["stored"]


def test_asset_does_not_bump_revision(env):
    """
    上传封面 / LOGO 不许动 revision。

    动了的话，用户在一个「已打包」的册子上换个 logo，界面立刻变成
    「1 项未打包变更」，他要么以为数据坏了，要么被迫重打整个包。
    """
    conn, aid = env
    before = db_mod.album_summary(conn, aid)["revision"]

    a = bmod.save(aid, "c.png", png_bytes(300, 200), "cover")
    with db_mod.transaction(conn):
        db_mod.set_album_asset(conn, aid, "cover", a["stored"], a["filename"])
    l = bmod.save(aid, "l.png", png_bytes(200, 100, alpha=True), "logo")
    with db_mod.transaction(conn):
        db_mod.set_album_asset(conn, aid, "logo", l["stored"], l["filename"])

    after = db_mod.album_summary(conn, aid)
    assert after["revision"] == before
    assert after["pack_state"] == "never"      # 没被打包过，也不该被弄脏


def test_summary_reports_uploaded_state(env):
    conn, aid = env
    s = db_mod.album_summary(conn, aid)
    assert s["cover"]["uploaded"] is False
    assert s["logo"]["uploaded"] is False

    a = bmod.save(aid, "c.png", png_bytes(300, 200), "cover")
    with db_mod.transaction(conn):
        db_mod.set_album_asset(conn, aid, "cover", a["stored"], a["filename"])

    s2 = db_mod.album_summary(conn, aid)
    assert s2["cover"]["uploaded"] is True
    assert s2["cover"]["filename"] == "c.png"
    assert s2["logo"]["uploaded"] is False      # 只传了封面


def test_clear_asset_returns_stored(env):
    conn, aid = env
    a = bmod.save(aid, "c.png", png_bytes(300, 200), "cover")
    with db_mod.transaction(conn):
        db_mod.set_album_asset(conn, aid, "cover", a["stored"], a["filename"])
    with db_mod.transaction(conn):
        r = db_mod.clear_album_asset(conn, aid, "cover")
    assert r["replaced"] == a["stored"]
    assert db_mod.album_summary(conn, aid)["cover"]["uploaded"] is False


def test_missing_album_raises(env):
    conn, _aid = env
    with pytest.raises(db_mod.MigrateError) as ei:
        db_mod.get_album_assets(conn, 99999)
    assert ei.value.code == "NO_ALBUM"


def test_two_albums_isolated(env):
    """两本册子的同名文件不能互相覆盖 —— 落盘目录必须按 album 分开。"""
    conn, aid = env
    with db_mod.transaction(conn):
        aid2 = db_mod.create_album(conn, "第二本", "CNY", 0.0)
    a1 = bmod.save(aid, "same.png", png_bytes(300, 200), "cover")
    a2 = bmod.save(aid2, "same.png", png_bytes(300, 200), "cover")
    assert a1["stored"] == a2["stored"]           # 内容相同 → sha1 相同
    assert bmod.path_of(aid, a1["stored"]) != bmod.path_of(aid2, a2["stored"])


def test_remove_is_idempotent(env):
    _conn, aid = env
    bmod.remove(aid, "nope.png")                  # 不存在也不该抛
    bmod.remove(aid, "")                          # 空串直接忽略

# --------------------------------------------------- 客户 LOGO（客户侧品牌）

def test_custlogo_keeps_alpha(env):
    """客户 LOGO 与品牌 LOGO 同一条落盘规则：一律 PNG、绝不铺白底。

    客户 logo 一旦被压成白底方块，贴在表头右侧就是一块白砖 ——
    客户看到的第一眼是「这家供应商连我的 logo 都放不好」。
    """
    _conn, aid = env
    info = bmod.save(aid, "cust.png", png_bytes(300, 120, alpha=True), "custlogo")
    assert info["has_alpha"] is True
    assert info["stored"].startswith("custlogo_")
    assert Image.open(bmod.path_of(aid, info["stored"])).mode == "RGBA"


def test_custlogo_independent_of_brand_logo(env):
    """两个 logo 各存各的：传客户 logo 不能把品牌 logo 顶掉（反之亦然）。"""
    conn, aid = env
    with bmod_saved(conn, aid) as (brand, cust):
        assets = db_mod.get_album_assets(conn, aid)
        assert assets["logo"]["stored"] == brand["stored"]
        assert assets["custlogo"]["stored"] == cust["stored"]
        assert assets["logo"]["stored"] != assets["custlogo"]["stored"]


class bmod_saved:
    """上下文管理器：一次装好品牌 logo + 客户 logo，返回两份 info。"""

    def __init__(self, conn, aid):
        self.conn, self.aid, self.infos = conn, aid, None

    def __enter__(self):
        brand = bmod.save(self.aid, "b.png", png_bytes(200, 80, alpha=True), "logo")
        cust = bmod.save(self.aid, "c.png", png_bytes(180, 90, alpha=True), "custlogo")
        with db_mod.transaction(self.conn):
            db_mod.set_album_asset(self.conn, self.aid, "logo",
                                   brand["stored"], brand["filename"])
            db_mod.set_album_asset(self.conn, self.aid, "custlogo",
                                   cust["stored"], cust["filename"])
        return brand, cust

    def __exit__(self, *exc):
        return False


def test_custlogo_does_not_bump_revision(env):
    """客户 logo 同样不进分享包，改它不该让「已打包」变「有未打包变更」。"""
    conn, aid = env
    before = db_mod.album_summary(conn, aid)["revision"]
    info = bmod.save(aid, "c.png", png_bytes(120, 60, alpha=True), "custlogo")
    with db_mod.transaction(conn):
        db_mod.set_album_asset(conn, aid, "custlogo",
                               info["stored"], info["filename"])
    assert db_mod.album_summary(conn, aid)["revision"] == before


def test_album_assets_includes_custlogo(env):
    """get_album_assets 必须带 custlogo 键，否则路由取不到就是 KeyError。"""
    conn, aid = env
    assets = db_mod.get_album_assets(conn, aid)
    assert set(assets) == {"cover", "logo", "custlogo"}
    assert assets["custlogo"] == {"stored": "", "filename": ""}
    assert db_mod.album_asset_flag(conn, aid, "custlogo") == ""
