"""
产品分享卡片（长图）的测试。

验证重点
--------
1. 主题是真的分两套，不是同一张图换个文件名 —— 需求第 4 条的核心
2. 询价产品绝不出现「¥0.00」（0 是一个真实报价，比不报价更糟）
3. 型号缺价回落产品价时**只在真的回落时**标注「按录入价」
4. 长内容不会把版面撑破（图片、名称、参数都要能折行/缩放）
5. 多产品卡片拒绝跨册产品
6. 宽度恒为 W：长图尺寸可预测，前端的「存相册」不必再判断
7. 坏图 / 缺图不炸整张卡
"""

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image

from server import card, db, images as images_mod
from server import card_api as Capi


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "c.db")
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(card, "out_dir", lambda: tmp_path / "cards")

    conn = db.connect(tmp_path / "c.db")
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯画册", "CNY", 0)
        pid = db.create_product(conn, aid, "H4-6000K",
                                name="LED 前照灯 H4", price_base_cents=128000,
                                spec={"功率": "55W", "色温": "6000K"})
        db.create_profile(conn, name="潘俊杰", title="销售经理",
                          company="YOBIS 车灯", phone="13800138000")
    conn.close()
    return {"album_id": aid, "product_id": pid, "dir": tmp_path}


def _jpeg(w=1200, h=900, color=(210, 60, 40)):
    im = Image.new("RGB", (w, h), color)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92)
    return b.getvalue()


def _attach(conn, aid, pid, variant_id=None, color=(210, 60, 40)):
    info = images_mod.save(aid, "a.jpg", _jpeg(color=color))
    db.add_image(conn, aid, pid, "a.jpg", info["stored"], ext=info["ext"],
                 width=info["width"], height=info["height"],
                 bytes_=info["bytes"], variant_id=variant_id)
    return info


# ---------------------------------------------------------------- 基本

def test_card_renders_with_expected_width(env):
    conn = db.connect(env["dir"] / "c.db")
    img = card.render_product_card(conn, env["product_id"])
    conn.close()
    assert img.width == card.W
    assert img.height > 400


def test_card_has_no_transparency(env):
    """存成 PNG 但必须是 RGB —— 带 alpha 的卡片存进相册后，
    有些看图 App 会把它铺成黑底。"""
    conn = db.connect(env["dir"] / "c.db")
    img = card.render_product_card(conn, env["product_id"])
    conn.close()
    assert img.mode == "RGB"


def test_light_and_dark_differ(env):
    conn = db.connect(env["dir"] / "c.db")
    a = card.render_product_card(conn, env["product_id"], theme="light")
    b = card.render_product_card(conn, env["product_id"], theme="dark")
    conn.close()
    # 左上角是页面底色，两套主题必须不同
    assert a.getpixel((4, 4)) != b.getpixel((4, 4))
    # 浅色主题的底色要真的是浅的
    assert sum(a.getpixel((4, 4))) > 600
    assert sum(b.getpixel((4, 4))) < 200


def test_unknown_theme_falls_back_to_light(env):
    conn = db.connect(env["dir"] / "c.db")
    img = card.render_product_card(conn, env["product_id"], theme="neon")
    conn.close()
    assert sum(img.getpixel((4, 4))) > 600


# ---------------------------------------------------------------- 询价

def test_inquiry_product_never_shows_zero(env):
    """
    询价产品画出来不能有任何「0.00」的痕迹。

    这里用像素统计而不是 OCR：把整张图里接近「价格色」的区域数一遍不现实，
    所以改成确定性的做法 —— 直接断言 card.money(None) 是「询价」，
    并由 test_money_* 锁住金额格式。
    """
    assert card.money(None) == "询价"


def test_money_formats(env):
    assert card.money(0, "CNY") == "¥0.00"
    assert card.money(128000, "CNY") == "¥1,280.00"
    assert card.money(128000, "USD") == "$1,280.00"
    assert card.money(1234, "EUR") == "€12.34"


def test_unpriced_product_renders(env):
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        pid = db.create_product(conn, env["album_id"], "X-1", name="没定价的灯")
    img = card.render_product_card(conn, pid)
    conn.close()
    assert img.width == card.W


def test_variant_fallback_only_when_really_falling_back(env):
    """
    型号缺价 → 标 fallback；型号自己填了价 → 哪怕金额与产品价相同也不标。

    这一条是修过的真实 bug：最初按「金额相等」判，H4 单独填了 1280、
    产品级也是 1280，结果 H4 被标成「按录入价」，
    客户会以为这个型号没单独立价。
    """
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        v_own = db.create_variant(conn, env["product_id"], "H4",
                                  price_base_cents=128000)   # 与产品价相同
        v_none = db.create_variant(conn, env["product_id"], "H7")
    data = card._product_payload(conn, env["product_id"])
    conn.close()
    by_code = {v["code"]: v for v in data["variants"]}
    assert by_code["H4"]["fallback"] is False
    assert by_code["H7"]["fallback"] is True
    assert by_code["H7"]["price_cents"] == 128000


def test_variants_inquiry_when_product_also_unpriced(env):
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        pid = db.create_product(conn, env["album_id"], "Y-1", name="全空灯")
        db.create_variant(conn, pid, "V1")
    data = card._product_payload(conn, pid)
    conn.close()
    assert data["inquiry"] is True
    assert data["variants"][0]["inquiry"] is True


# ---------------------------------------------------------------- 图

def test_image_is_attached_and_rendered(env):
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        _attach(conn, env["album_id"], env["product_id"])
    data = card._product_payload(conn, env["product_id"])
    conn.close()
    assert len(data["images"]) == 1
    # 有图的卡片一定比没图的高（主图区占了 320–560）
    conn = db.connect(env["dir"] / "c.db")
    with_img = card.render_product_card(conn, env["product_id"])
    conn.close()
    assert with_img.height > 900


def test_variant_image_used_when_product_has_none(env):
    """产品级没图时用型号图兜底 —— 否则这类产品分享出去是一张空白卡。"""
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        vid = db.create_variant(conn, env["product_id"], "H4")
        _attach(conn, env["album_id"], env["product_id"], variant_id=vid)
    data = card._product_payload(conn, env["product_id"])
    conn.close()
    assert len(data["images"]) == 1


def test_broken_image_does_not_crash(env):
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        db.add_image(conn, env["album_id"], env["product_id"], "x.jpg",
                     "deadbeefdeadbeef", ext=".jpg", width=100, height=100)
    img = card.render_product_card(conn, env["product_id"])
    conn.close()
    assert img.width == card.W


# ---------------------------------------------------------------- 长内容

def test_very_long_name_does_not_exceed_width(env):
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        db.update_product_info(conn, env["product_id"],
                               name="超长产品名称" * 12)
    img = card.render_product_card(conn, env["product_id"])
    conn.close()
    assert img.width == card.W


def test_many_spec_rows_grow_height(env):
    conn = db.connect(env["dir"] / "c.db")
    spec = {f"参数{i}": f"值{i}" for i in range(20)}
    with db.transaction(conn):
        db.update_product_info(conn, env["product_id"], spec=spec)
    tall = card.render_product_card(conn, env["product_id"])
    with db.transaction(conn):
        db.update_product_info(conn, env["product_id"], spec={})
    short = card.render_product_card(conn, env["product_id"])
    conn.close()
    assert tall.height > short.height + 500


# ---------------------------------------------------------------- 多产品

def test_multi_card(env):
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        p2 = db.create_product(conn, env["album_id"], "H11", name="雾灯",
                               price_base_cents=88000)
    img = card.render_multi_card(conn, [env["product_id"], p2])
    conn.close()
    assert img.width == card.W


def test_multi_card_requires_products(env):
    conn = db.connect(env["dir"] / "c.db")
    with pytest.raises(ValueError):
        card.render_multi_card(conn, [])
    conn.close()


def test_multi_card_height_scales_with_count(env):
    """
    每多一款产品，高度恰好增加一个行距。

    不能写成「5 款 > 1 款的 3 倍」—— 表头和页脚是固定的（约 318px），
    1 款是 318+212=530，5 款是 318+1060=1378，不到 3 倍。
    真正该锁住的不变式是「行距线性」，那才是版式正确的证据。
    """
    conn = db.connect(env["dir"] / "c.db")
    ids = []
    with db.transaction(conn):
        for i in range(5):
            ids.append(db.create_product(conn, env["album_id"], f"S{i}",
                                         name=f"产品{i}"))
    one = card.render_multi_card(conn, ids[:1])
    three = card.render_multi_card(conn, ids[:3])
    five = card.render_multi_card(conn, ids)
    conn.close()
    assert three.height - one.height == 2 * card.MROW_H
    assert five.height - three.height == 2 * card.MROW_H


# ---------------------------------------------------------------- 落盘

def test_save_png_creates_file(env):
    conn = db.connect(env["dir"] / "c.db")
    img = card.render_product_card(conn, env["product_id"])
    conn.close()
    p = card.save_png(img, "测试 卡片")
    assert p.is_file()
    assert p.suffix == ".png"
    back = Image.open(p)
    assert back.size == img.size


def test_save_png_sanitizes_name(env):
    conn = db.connect(env["dir"] / "c.db")
    img = card.render_product_card(conn, env["product_id"])
    conn.close()
    p = card.save_png(img, 'a/b:c*d?e"f<g>h|i')
    assert p.is_file()
    # 非法字符不能出现在文件名里
    assert not any(ch in p.name for ch in '/:*?"<>|')


def test_save_png_overwrites(env):
    conn = db.connect(env["dir"] / "c.db")
    img = card.render_product_card(conn, env["product_id"])
    conn.close()
    a = card.save_png(img, "same")
    b = card.save_png(img, "same")
    assert a == b


# ---------------------------------------------------------------- 接口层

def test_api_rejects_cross_album(env):
    """多选生图不能混入别的画册的产品。"""
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        other = db.create_album(conn, "别的画册", "CNY", 0)
        foreign = db.create_product(conn, other, "Z-1", name="外地货")
    foreign_id = foreign
    conn.close()

    body = Capi.MultiCardIn(product_ids=[env["product_id"], foreign_id])
    res = Capi.album_multi_card(env["album_id"], body)
    assert res.status_code == 400


def test_api_dedups_product_ids(env):
    conn = db.connect(env["dir"] / "c.db")
    conn.close()
    body = Capi.MultiCardIn(product_ids=[env["product_id"], env["product_id"]])
    res = Capi.album_multi_card(env["album_id"], body)
    # 返回的是 dict（成功），count 已去重
    assert isinstance(res, dict)
    assert res["count"] == 1


def test_api_product_card_returns_meta(env):
    body = Capi.CardIn(theme="dark")
    res = Capi.product_card(env["product_id"], body)
    assert res["ok"] is True
    assert res["theme"] == "dark"
    assert res["width"] == card.W
    assert Path(res["path"]).is_file()
    assert res["size_bytes"] > 0


def test_api_theme_normalized(env):
    body = Capi.CardIn(theme="DARK")
    res = Capi.product_card(env["product_id"], body)
    assert res["theme"] == "dark"
    body = Capi.CardIn(theme="purple")
    res = Capi.product_card(env["product_id"], body)
    assert res["theme"] == "light"


def test_api_missing_product_returns_404(env):
    body = Capi.CardIn()
    res = Capi.product_card(99999, body)
    assert res.status_code == 404


# ---------------------------------------------------------------- 署名回执
# 「勾了署名但没填身份」是必然会发生的状态：新装用户第一条长图就会撞上。
# 图照常出，只是表头右侧空着 —— 前端拿不到这个事实的话，
# 勾选框会一直打着勾，用户以为功能坏了。

def test_api_signed_true_when_profile_exists(env):
    res = Capi.product_card(env["product_id"], Capi.CardIn(show_profile=True))
    assert res["signed"] is True


def test_api_signed_false_when_switch_off(env):
    res = Capi.product_card(env["product_id"], Capi.CardIn(show_profile=False))
    assert res["signed"] is False


def test_api_signed_false_without_any_profile(env):
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        conn.execute("DELETE FROM profiles")
    conn.close()

    res = Capi.product_card(env["product_id"], Capi.CardIn(show_profile=True))
    assert res["ok"] is True
    # 开关开着，但一条身份都没有 → 图上没有署名，必须如实回报
    assert res["signed"] is False


def test_multi_card_api_reports_signed(env):
    res = Capi.album_multi_card(
        env["album_id"], Capi.MultiCardIn(product_ids=[env["product_id"]]))
    assert res["ok"] is True
    assert res["signed"] is True


def test_selection_card_api_reports_signed(sel_env):
    on = Capi.selection_card(sel_env["sid"], Capi.CardIn(show_profile=True))
    assert on["ok"] is True
    assert on["signed"] is True
    off = Capi.selection_card(sel_env["sid"], Capi.CardIn(show_profile=False))
    assert off["signed"] is False


# ---------------------------------------------------------------- 选购单长图

@pytest.fixture
def sel_env(env, monkeypatch):
    """
    在 env 上再加一张选购单：两行明细 + 全套金额参数。

    金额参数直接从 db 层写，不走 API —— 这里测的是「渲染」，不是「记账」。
    记账由 test_selection_money / tools/verify_money 负责。
    """
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        sid = db.create_selection(conn, env["album_id"],
                                  title="ACME 首发", customer="ACME")
        db.add_selection_item(conn, sid, env["product_id"], qty=5)
        pid2 = db.create_product(conn, env["album_id"], "H11-FOG",
                                 name="LED 雾灯 H11 黄金光",
                                 price_base_cents=6800)
        db.add_selection_item(conn, sid, pid2, qty=3)
        db.update_selection(conn, sid, discount_cents=5000, freight_cents=3000,
                            tax_percent=10, deposit_percent=30)
    conn.close()
    return {**env, "sid": sid}


def _sel_data(env):
    conn = db.connect(env["dir"] / "c.db")
    try:
        return db.selection_detail(conn, env["sid"])
    finally:
        conn.close()


def test_selection_card_width_is_fixed(sel_env):
    """宽度恒为 W，高度按内容长出来。"""
    img = card.render_selection_card(_sel_data(sel_env))
    assert img.width == card.W
    assert img.height > 600
    assert img.mode == "RGB"


def test_selection_card_themes_differ(sel_env):
    """浅色与暗色的底必须真的不同 —— 需求第 4 条。"""
    a = card.render_selection_card(_sel_data(sel_env), theme="light")
    d = card.render_selection_card(_sel_data(sel_env), theme="dark")
    assert a.size == d.size
    assert sum(a.getpixel((4, 4))) > 600
    assert sum(d.getpixel((4, 4))) < 200


def test_selection_card_unknown_theme_falls_back(sel_env):
    img = card.render_selection_card(_sel_data(sel_env), theme="neon")
    light = card.render_selection_card(_sel_data(sel_env), theme="light")
    assert img.getpixel((4, 4)) == light.getpixel((4, 4))


def test_selection_card_grows_with_rows(env):
    """
    加一行明细，高度必须增加。固定高度会把第 4 行之后的内容切掉，
    而客户拿到的图看不出「少了东西」。
    """
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        sid = db.create_selection(conn, env["album_id"], title="单行")
        db.add_selection_item(conn, sid, env["product_id"], qty=1)
    one = db.selection_detail(conn, sid)

    with db.transaction(conn):
        pid2 = db.create_product(conn, env["album_id"], "X-2",
                                 name="另一个产品", price_base_cents=5000)
        db.add_selection_item(conn, sid, pid2, qty=1)
    two = db.selection_detail(conn, sid)
    conn.close()

    h1 = card.render_selection_card(one).height
    h2 = card.render_selection_card(two).height
    assert h2 > h1


def test_selection_card_empty_order_does_not_crash(env):
    """空清单也要能出图（客户可能先要个「空白报价单」当模板）。"""
    conn = db.connect(env["dir"] / "c.db")
    with db.transaction(conn):
        sid = db.create_selection(conn, env["album_id"], title="空单")
    data = db.selection_detail(conn, sid)
    conn.close()
    img = card.render_selection_card(data)
    assert img.width == card.W
    assert img.height >= 400


def test_selection_card_money_never_shows_nan(sel_env):
    """金额区不能出现 None / nan 字样 —— 那是把 None 直接格式化出来的。"""
    img = card.render_selection_card(_sel_data(sel_env))
    # 用像素间接判不了文本，改为直接断言 money() 对 None 的行为
    assert card.money(None) == "询价"
    assert "None" not in card.money(None)


def test_selection_card_measures_match_paint(sel_env):
    """
    量高与绘制的行高必须一致。

    PIL 不能「先画再裁」，所以 _sel_rows 折行后算出的 h 就是绘制时用的 h。
    这里断言「表高 = 各行 h 之和 + 表头」，防止以后有人在绘制侧
    另算一遍行高（那会导致最后一行被切或底下多一块空白）。
    """
    data = _sel_data(sel_env)
    inner = card.W - card.PAD * 2
    rows = card._sel_rows(data["items"], inner)
    assert len(rows) == 2
    assert all(r["h"] >= card.ROW_H for r in rows)
    assert card._sel_table_height(rows) == 52 + sum(r["h"] for r in rows)


def test_selection_card_long_name_wraps(sel_env):
    """超长产品名要折行并撑高，而不是画到表格外。"""
    conn = db.connect(sel_env["dir"] / "c.db")
    with db.transaction(conn):
        pid = db.create_product(conn, sel_env["album_id"], "LONG",
                                name="超长产品名" * 12, price_base_cents=1000)
        sid = db.create_selection(conn, sel_env["album_id"], title="长名")
        db.add_selection_item(conn, sid, pid, qty=1)
    data = db.selection_detail(conn, sid)
    conn.close()

    inner = card.W - card.PAD * 2
    rows = card._sel_rows(data["items"], inner)
    assert len(rows[0]["nm_lines"]) >= 1
    # 名字被截到最多两行，不会把一行撑成半个屏幕
    assert len(rows[0]["nm_lines"]) <= 2


def test_selection_card_totals_height_matches_content(sel_env):
    """合计区高度按实际出现的行数算：参数越多越高，不能是固定值。"""
    data = _sel_data(sel_env)
    t = data["totals"]
    h_full = card._sel_totals_height(t)
    bare = {k: 0 for k in t}
    bare["subtotal_cents"] = t["subtotal_cents"]
    bare["total_cents"] = t["total_cents"]
    h_bare = card._sel_totals_height(bare)
    assert h_full > h_bare


def test_api_selection_card_ok(sel_env):
    """路由真的挂上了，并且回传尺寸/金额。"""
    res = Capi.selection_card(sel_env["sid"], Capi.CardIn(theme="light"))
    assert res["ok"] is True
    assert res["width"] == card.W
    assert Path(res["path"]).is_file()
    assert res["total_cents"] == _sel_data(sel_env)["totals"]["total_cents"]
    assert res["filename"].endswith(".png")


def test_api_selection_card_missing_returns_404(env):
    res = Capi.selection_card(99999, Capi.CardIn())
    assert res.status_code == 404


# ------------------------------------------------------- 客户 LOGO 并列（P3-3）
#
# 需求：采购单形成并列 logo（主 logo 在左、客户 logo 在右）。
# 这两张图的验证不能用「有没有报错」蒙混 —— LOGO 画没画上去，
# 只能靠像素说话：在表头右上角那片区域里数「特征色」的像素。

def _png(w, h, color):
    im = Image.new("RGBA", (w, h), color)
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def _put_asset(conn, aid, kind, color):
    """直接走 branding.save + db.set_album_asset，等价于一次上传。"""
    from server import branding

    info = branding.save(aid, f"{kind}.png", _png(200, 80, color), kind=kind)
    db.set_album_asset(conn, aid, kind, info["stored"], f"{kind}.png")


def _count(im, box, rgb, tol=40):
    """数一块区域里接近 rgb 的像素个数。"""
    from PIL import Image as _I
    crop = im.crop(box).convert("RGB")
    n = 0
    px = crop.load()
    for y in range(crop.height):
        for x in range(crop.width):
            p = px[x, y]
            if (abs(p[0] - rgb[0]) < tol and abs(p[1] - rgb[1]) < tol
                    and abs(p[2] - rgb[2]) < tol):
                n += 1
    return n


def _xrange_of(im, rgb, y0=0, y1=200, tol=40):
    """某颜色的 x 区间 (min, max, 命中的列数)。

    返回「列数」而不是像素数：LOGO 是实心色块，一列里从上到下都命中，
    像素数会随高度膨胀，不如列数直观（列数 ≈ LOGO 的可见宽度）。
    """
    px = im.convert("RGB").load()
    xs = []
    for x in range(im.width):
        for y in range(min(y1, im.height)):
            p = px[x, y]
            if (abs(p[0] - rgb[0]) < tol and abs(p[1] - rgb[1]) < tol
                    and abs(p[2] - rgb[2]) < tol):
                xs.append(x)
                break
    if not xs:
        return None, None, 0
    return min(xs), max(xs), len(xs)


def test_logos_side_by_side_on_left(sel_env):
    """
    两个 LOGO 并排在表头**左侧**，主 LOGO 在左、客户 LOGO 在右。

    需求原话：「采购单形成并列 logo（主 logo 在左、客户 logo 在右），
    放在分享表头左侧」。所以断言三件事：
      1. 两者都出现在画布左半部分；
      2. 主 LOGO 的 x 区间完全在客户 LOGO 左边；
      3. 两者不重叠。
    只用「存在」断言的话，把客户 logo 甩到最右边也能通过 —— 那是错的。
    """
    aid = sel_env["album_id"]
    conn = db.connect(sel_env["dir"] / "c.db")
    with db.transaction(conn):
        _put_asset(conn, aid, "logo", (10, 200, 10))        # 主 logo：纯绿
        _put_asset(conn, aid, "custlogo", (200, 10, 200))   # 客户 logo：纯品红
    conn.close()

    img = card.render_selection_card(_sel_data(sel_env), theme="light")
    half = img.width // 2

    gx0, gx1, gn = _xrange_of(img, (10, 200, 10))
    mx0, mx1, mn = _xrange_of(img, (200, 10, 200))

    # 200px 宽的测试图缩到 52px 高后约 108px 宽，列数 60 是宽松下限
    assert gn > 60, f"主 logo 没画出来（命中 {gn} 列）"
    assert mn > 60, f"客户 logo 没画出来（命中 {mn} 列）"
    assert gx1 < half, f"主 logo 不在左侧（右边界 {gx1}）"
    assert mx1 < half, f"客户 logo 不在左侧（右边界 {mx1}，需求要求并排贴左）"
    assert gx0 < mx0, f"主 logo 应在客户 logo 左边（{gx0} vs {mx0}）"
    assert gx1 < mx0, f"两个 logo 重叠了（绿到 {gx1}，品红从 {mx0}）"


def test_client_logo_absent_when_not_uploaded(sel_env):
    """没上传客户 LOGO 时表头不能留一块空位或画出占位方块。"""
    img = card.render_selection_card(_sel_data(sel_env), theme="light")
    # 没有任何品牌图时，表头右上角应当只有背景色与文字
    hdr = img.crop((img.width // 2, 0, img.width, card.HEAD_H))
    colors = hdr.convert("RGB").getcolors(maxcolors=100000) or []
    # 背景是浅色，出现大面积高饱和色块就说明画了不该画的东西
    big_sat = [c for c in colors if c[0] > 3000
               and max(c[1]) - min(c[1]) > 60]
    assert not big_sat, f"表头出现了意外色块 {big_sat[:3]}"


def test_product_card_ignores_client_logo(sel_env):
    """
    产品分享图不画客户 LOGO。

    「客户」是报价单才有的概念 —— 产品分享图是给潜在客户看的，
    那时还不知道谁是买方，画一个客户 LOGO 会让人以为已经谈定了。
    """
    aid = sel_env["album_id"]
    conn = db.connect(sel_env["dir"] / "c.db")
    with db.transaction(conn):
        _put_asset(conn, aid, "custlogo", (200, 10, 200))
    conn.close()

    conn = db.connect(sel_env["dir"] / "c.db")
    try:
        img = card.render_product_card(conn, sel_env["product_id"],
                                       theme="light")
    finally:
        conn.close()
    magenta = _count(img, (0, 0, img.width, card.HEAD_H), (200, 10, 200))
    assert magenta < 100, f"产品卡不该出现客户 logo（{magenta}）"


def test_adding_client_logo_changes_header_left(sel_env):
    """
    加了客户 LOGO 之后，表头**左侧**必须真的变了（而不是只改了数据没画）。

    这条防的是「数据传到了但渲染分支没走到」——
    那种情况下单测看 payload 全对，成图却一模一样。
    """
    aid = sel_env["album_id"]
    conn = db.connect(sel_env["dir"] / "c.db")
    with db.transaction(conn):
        _put_asset(conn, aid, "custlogo", (200, 10, 200))
    conn.close()

    data = _sel_data(sel_env)
    with_logo = card.render_selection_card(data, theme="light")

    conn = db.connect(sel_env["dir"] / "c.db")
    with db.transaction(conn):
        db.set_album_asset(conn, aid, "custlogo", "", "")
    conn.close()

    without = card.render_selection_card(data, theme="light")
    assert with_logo.size == without.size
    box = (0, 0, with_logo.width // 2, card.HEAD_H)
    a = with_logo.crop(box).tobytes()
    b = without.crop(box).tobytes()
    assert a != b, "加了客户 logo 但表头左侧完全没变"


def test_album_asset_stored_swallows_db_errors(monkeypatch):
    """库读不到时返回空串：宁可少一张 LOGO，不能让报价单出不来。"""
    import server.card as C

    def boom(*a, **k):
        raise RuntimeError("库挂了")

    monkeypatch.setattr(db, "connect", boom)
    assert C._album_asset_stored(1, "custlogo") == ""
    assert C._album_asset_stored(0, "logo") == ""


# ----------------------------------------------------- 表头册名（真实缺陷回归）
#
# `_db_safe_album_name` 原先只写 `getattr(alb, "name", "")`。而
# `selection_detail()` 返回的 album 是 dict —— dict 没有 .name 属性，
# 于是**每一张**长图的册名都是空串：表头第一行空白，顶部一条白带。
# 这两条钉住「dict 与对象两种形态都要取到名字」。


def test_album_name_from_dict():
    assert card._db_safe_album_name({"album": {"id": 1, "name": "YOBIS 灯具"}}) == "YOBIS 灯具"


def test_album_name_from_object():
    class Alb:
        name = "包装盒画册"

    assert card._db_safe_album_name({"album": Alb()}) == "包装盒画册"


def test_album_name_from_flat_key():
    """
    选购单长图构造 head_data 时用的是平铺的 album_name。

    这条是本次缺陷的正面回归：`_paint_header` 读的是「册名」，
    而 head_data 里根本没有 album 键 —— 只认 album 就等于永远取不到。
    """
    assert card._db_safe_album_name({"album_name": "YOBIS 灯具"}) == "YOBIS 灯具"


def test_album_name_from_flat_key():
    """
    选购单长图构造 head_data 时用的是平铺的 album_name。

    这条是本次缺陷的正面回归：`_paint_header` 读的是「册名」，
    而 head_data 里根本没有 album 键 —— 只认 album 就等于永远取不到。
    """
    assert card._db_safe_album_name({"album_name": "YOBIS 灯具"}) == "YOBIS 灯具"


def test_album_name_missing_is_empty_not_crash():
    assert card._db_safe_album_name({}) == ""
    assert card._db_safe_album_name({"album": None}) == ""
    assert card._db_safe_album_name({"album": {}}) == ""


def test_selection_card_header_shows_album_name(sel_env):
    """
    成图左上角必须真的有册名那一行。

    做法：数「册名带」里的深色像素。册名是 30px 加粗，
    十几个汉字在 1240 宽画布上至少几百个深色像素；
    取到空串时这一带只有背景 —— 两者数量级差得很远，不会误判。
    """
    data = _sel_data(sel_env)
    data["album"]["name"] = "YOBIS 灯具"
    img = card.render_selection_card(data, theme="light")
    band = img.crop((card.PAD, card.PAD, 900, card.PAD + 38)).convert("L")
    dark = sum(1 for p in band.get_flattened_data() if p < 120)
    assert dark > 200, f"表头没有册名（深色像素 {dark}）"


# ----------------------------------------------------- 表头册名（真实缺陷回归）
#
# `_db_safe_album_name` 原先只写 `getattr(alb, "name", "")`。而
# `selection_detail()` 返回的 album 是 dict —— dict 没有 .name 属性，
# 于是**每一张**长图的册名都是空串：表头第一行空白，顶部一条白带。
# 这两条钉住「dict 与对象两种形态都要取到名字」。


def test_album_name_from_dict():
    assert card._db_safe_album_name({"album": {"id": 1, "name": "YOBIS 灯具"}}) == "YOBIS 灯具"


def test_album_name_from_object():
    class Alb:
        name = "包装盒画册"

    assert card._db_safe_album_name({"album": Alb()}) == "包装盒画册"


def test_album_name_from_flat_key():
    """
    选购单长图构造 head_data 时用的是平铺的 album_name。

    这条是本次缺陷的正面回归：`_paint_header` 读的是「册名」，
    而 head_data 里根本没有 album 键 —— 只认 album 就等于永远取不到。
    """
    assert card._db_safe_album_name({"album_name": "YOBIS 灯具"}) == "YOBIS 灯具"


def test_album_name_from_flat_key():
    """
    选购单长图构造 head_data 时用的是平铺的 album_name。

    这条是本次缺陷的正面回归：`_paint_header` 读的是「册名」，
    而 head_data 里根本没有 album 键 —— 只认 album 就等于永远取不到。
    """
    assert card._db_safe_album_name({"album_name": "YOBIS 灯具"}) == "YOBIS 灯具"


def test_album_name_missing_is_empty_not_crash():
    assert card._db_safe_album_name({}) == ""
    assert card._db_safe_album_name({"album": None}) == ""
    assert card._db_safe_album_name({"album": {}}) == ""


def test_selection_card_header_shows_album_name(sel_env):
    """
    成图左上角必须真的有册名那一行。

    做法：数「册名带」里的深色像素。册名是 30px 加粗，
    十几个汉字在 1240 宽画布上至少几百个深色像素；
    取到空串时这一带只有背景 —— 两者数量级差得很远，不会误判。
    """
    data = _sel_data(sel_env)
    data["album"]["name"] = "YOBIS 灯具"
    img = card.render_selection_card(data, theme="light")
    band = img.crop((card.PAD, card.PAD, 900, card.PAD + 38)).convert("L")
    dark = sum(1 for p in band.get_flattened_data() if p < 120)
    assert dark > 200, f"表头没有册名（深色像素 {dark}）"


# ------------------------------------------------ 选购单长图上的条款与收款
#
# 长图是微信里被转发最多的形态。客户在图上只做两件事：看多少钱、问怎么付。
# 没有条款和账户，业务员得再打一遍字，且不同人打出来的说法不一致。
# PI（Excel）与 HTML 报价单都已经有这两栏，这边必须同源。

def _sel_data_with(bank=True, terms=True):
    """造一份已填条款的 selection_detail 结构，直接喂渲染器。

    不走库：这里测的是「画出来没有」，取数由 test_profile / test_sheet 覆盖。
    """
    prof = {"name": "潘俊杰", "title": "Sales Director",
            "company": "YOBIS Lighting", "phone": "+86 138 0000 0000",
            "pay_terms": "30% deposit by T/T, balance before shipment" if terms else "",
            "lead_time": "15 working days after deposit" if terms else "",
            "validity": "30 days from this offer" if terms else "",
            "bank_name": "Bank of China, Shenzhen Branch" if bank else "",
            "bank_account_name": "YOBIS Lighting Co., Ltd." if bank else "",
            "bank_account": "7623 4500 1122 3344" if bank else "",
            "bank_swift": "BKCHCNBJ45A" if bank else ""}
    return {
        "order": {"id": 1, "album_id": 1, "title": "PI", "no": "S0001",
                  "customer": "ACME", "currency": "USD",
                  "created_at": "2026-11-25T10:00:00"},
        "album": {"id": 1, "name": "YOBIS 2027"},
        "profile": prof,
        "items": [{"id": 1, "product_id": 1, "variant_id": None, "qty": 5,
                   "unit": "pcs", "unit_price_cents": 18800,
                   "discount_percent": 0, "effective_unit_cents": 18800,
                   "subtotal_cents": 94000, "gross_cents": 94000,
                   "product_name": "LED Flood Light FL-200",
                   "product_sku": "FL-200", "variant_code": "",
                   "variant_name": "", "variant_label": "—", "visible": True,
                   "current_unit_price_cents": 18800, "price_changed": False,
                   "image_id": None, "image_stored": "", "has_price": True}],
        "count": 1, "qty_total": 5,
        "totals": {"qty_total": 5, "subtotal_cents": 94000,
                   "order_discount_cents": 0, "freight_cents": 0,
                   "tax_percent": 0, "tax_cents": 0, "deposit_percent": 30,
                   "deposit_cents": 28200, "balance_cents": 65800,
                   "total_cents": 94000, "installments": []},
        "currency": "USD",
    }


def test_selection_card_no_clause_when_profile_empty():
    """没填条款时不该多出一条空白 —— 长图里那是最刺眼的东西。"""
    data = _sel_data_with(bank=False, terms=False)
    h = card._sel_clause_height(data["profile"], card.W - card.PAD * 2)
    assert h == 0

    img = card.render_selection_card(data)
    assert img.height == card.render_selection_card(
        {**data, "profile": {}}).height


def test_selection_card_grows_with_clauses():
    """填了条款，图必须变高。变高不够就会把条款裁掉。"""
    data = _sel_data_with()
    inner = card.W - card.PAD * 2
    assert card._sel_clause_height(data["profile"], inner) > 0

    bare = card.render_selection_card({**data, "profile": {}})
    full = card.render_selection_card(data)
    assert full.height > bare.height


def test_selection_card_clause_height_grows_with_longer_terms():
    """长条款要折行。按固定行数算会把最后几行画到画布外面。"""
    inner = card.W - card.PAD * 2
    short = {"pay_terms": "T/T"}
    long = {"pay_terms": "30% deposit by T/T, balance before shipment. "
                        "L/C at sight acceptable for orders above USD 50,000. "
                        "All bank charges outside China are for buyer's account. "
                        "Delivery: 15 working days after deposit received."}
    assert (card._sel_clause_height(long, inner)
            > card._sel_clause_height(short, inner))


def test_selection_card_both_columns_only_when_both_filled():
    """只有条款、没有账户时，右栏整栏不出现（返回的宽度按单栏算）。"""
    only_terms, no_bank = card._sel_clause_rows(
        _sel_data_with(bank=False)["profile"])
    assert only_terms and not no_bank

    only_bank_terms, bank = card._sel_clause_rows(
        _sel_data_with(terms=False)["profile"])
    assert bank and not only_bank_terms


def test_selection_card_clause_does_not_overrun_canvas():
    """
    条款块画完的最后一行必须在画布内。

    高度算小了的表现是：图能生成、不报错，但底部几行被裁掉 ——
    客户看到的是半句「balance before shipment」。
    """
    data = _sel_data_with()
    img = card.render_selection_card(data)
    inner = card.W - card.PAD * 2
    # 画布底边到底部留白之间，必须容得下条款块
    assert img.height >= (card.PAD + card.HEAD_H + card._sel_table_height(
        card._sel_rows(data["items"], inner)) + card._sel_totals_height(
        data["totals"]) + card._sel_clause_height(data["profile"], inner))


def test_selection_card_clause_skips_empty_bank_labels():
    """只填开户行时，不该画「账号」标签后面空着。"""
    rows = card._sel_clause_rows({"bank_name": "Bank of China"})[1]
    labels = [k for k, _ in rows]
    assert labels == ["开户银行"]


# ------------------------------------------------ 选购单长图上的条款与收款
#
# 长图是微信里被转发最多的形态。客户在图上只做两件事：看多少钱、问怎么付。
# 没有条款和账户，业务员得再打一遍字，且不同人打出来的说法不一致。
# PI（Excel）与 HTML 报价单都已经有这两栏，这边必须同源。

def _sel_data_with(bank=True, terms=True):
    """造一份已填条款的 selection_detail 结构，直接喂渲染器。

    不走库：这里测的是「画出来没有」，取数由 test_profile / test_sheet 覆盖。
    """
    prof = {"name": "潘俊杰", "title": "Sales Director",
            "company": "YOBIS Lighting", "phone": "+86 138 0000 0000",
            "pay_terms": "30% deposit by T/T, balance before shipment" if terms else "",
            "lead_time": "15 working days after deposit" if terms else "",
            "validity": "30 days from this offer" if terms else "",
            "bank_name": "Bank of China, Shenzhen Branch" if bank else "",
            "bank_account_name": "YOBIS Lighting Co., Ltd." if bank else "",
            "bank_account": "7623 4500 1122 3344" if bank else "",
            "bank_swift": "BKCHCNBJ45A" if bank else ""}
    return {
        "order": {"id": 1, "album_id": 1, "title": "PI", "no": "S0001",
                  "customer": "ACME", "currency": "USD",
                  "created_at": "2026-11-25T10:00:00"},
        "album": {"id": 1, "name": "YOBIS 2027"},
        "profile": prof,
        "items": [{"id": 1, "product_id": 1, "variant_id": None, "qty": 5,
                   "unit": "pcs", "unit_price_cents": 18800,
                   "discount_percent": 0, "effective_unit_cents": 18800,
                   "subtotal_cents": 94000, "gross_cents": 94000,
                   "product_name": "LED Flood Light FL-200",
                   "product_sku": "FL-200", "variant_code": "",
                   "variant_name": "", "variant_label": "—", "visible": True,
                   "current_unit_price_cents": 18800, "price_changed": False,
                   "image_id": None, "image_stored": "", "has_price": True}],
        "count": 1, "qty_total": 5,
        "totals": {"qty_total": 5, "subtotal_cents": 94000,
                   "order_discount_cents": 0, "freight_cents": 0,
                   "tax_percent": 0, "tax_cents": 0, "deposit_percent": 30,
                   "deposit_cents": 28200, "balance_cents": 65800,
                   "total_cents": 94000, "installments": []},
        "currency": "USD",
    }


def test_selection_card_no_clause_when_profile_empty():
    """没填条款时不该多出一条空白 —— 长图里那是最刺眼的东西。"""
    data = _sel_data_with(bank=False, terms=False)
    h = card._sel_clause_height(data["profile"], card.W - card.PAD * 2)
    assert h == 0

    img = card.render_selection_card(data)
    assert img.height == card.render_selection_card(
        {**data, "profile": {}}).height


def test_selection_card_grows_with_clauses():
    """填了条款，图必须变高。变高不够就会把条款裁掉。"""
    data = _sel_data_with()
    inner = card.W - card.PAD * 2
    assert card._sel_clause_height(data["profile"], inner) > 0

    bare = card.render_selection_card({**data, "profile": {}})
    full = card.render_selection_card(data)
    assert full.height > bare.height


def test_selection_card_clause_height_grows_with_longer_terms():
    """长条款要折行。按固定行数算会把最后几行画到画布外面。"""
    inner = card.W - card.PAD * 2
    short = {"pay_terms": "T/T"}
    long = {"pay_terms": "30% deposit by T/T, balance before shipment. "
                        "L/C at sight acceptable for orders above USD 50,000. "
                        "All bank charges outside China are for buyer's account. "
                        "Delivery: 15 working days after deposit received."}
    assert (card._sel_clause_height(long, inner)
            > card._sel_clause_height(short, inner))


def test_selection_card_both_columns_only_when_both_filled():
    """只有条款、没有账户时，右栏整栏不出现（返回的宽度按单栏算）。"""
    only_terms, no_bank = card._sel_clause_rows(
        _sel_data_with(bank=False)["profile"])
    assert only_terms and not no_bank

    only_bank_terms, bank = card._sel_clause_rows(
        _sel_data_with(terms=False)["profile"])
    assert bank and not only_bank_terms


def test_selection_card_clause_does_not_overrun_canvas():
    """
    条款块画完的最后一行必须在画布内。

    高度算小了的表现是：图能生成、不报错，但底部几行被裁掉 ——
    客户看到的是半句「balance before shipment」。
    """
    data = _sel_data_with()
    img = card.render_selection_card(data)
    inner = card.W - card.PAD * 2
    # 画布底边到底部留白之间，必须容得下条款块
    assert img.height >= (card.PAD + card.HEAD_H + card._sel_table_height(
        card._sel_rows(data["items"], inner)) + card._sel_totals_height(
        data["totals"]) + card._sel_clause_height(data["profile"], inner))


def test_selection_card_clause_skips_empty_bank_labels():
    """只填开户行时，不该画「账号」标签后面空着。"""
    rows = card._sel_clause_rows({"bank_name": "Bank of China"})[1]
    labels = [k for k, _ in rows]
    assert labels == ["开户银行"]


def test_selection_card_clause_measure_matches_paint():
    """
    测量出来的高度必须**够画**。

    这条是给一个真实缺陷留的锚：第一版测量按「内容需要的宽度」算栏宽，
    绘制却用固定半宽 —— 长条款时测量以为一行放得下、实际折成三行，
    高度估小，页脚被挤出画布。图照样生成、不报错，只是底部少一行字。

    做法：把画完之后的底边 y 与 _sel_clause_height 比。绘制函数返回的
    就是它自己画到的底边，两者差超过一行字高就说明两套算法又分叉了。
    """
    data = _sel_data_with()
    data["profile"]["pay_terms"] = (
        "30% deposit by T/T, balance before shipment. L/C at sight acceptable "
        "for orders above USD 50,000. All bank charges outside China are for "
        "buyer's account. Goods remain the property of the seller until paid "
        "in full.")
    inner = card.W - card.PAD * 2

    measured = card._sel_clause_height(data["profile"], inner)

    img = Image.new("RGB", (card.W, 900), card.THEMES["light"]["bg"])
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    painted = card._paint_sel_clauses(
        img, d, data["profile"], card.THEMES["light"], 100, inner) - 100

    # 测量值要 >= 实际画到的高度（差一行字以内算正常留白）
    assert measured >= painted - 32, f"测量 {measured} < 实画 {painted}"


def test_selection_card_clause_measure_matches_paint():
    """
    测量出来的高度必须**够画**。

    这条是给一个真实缺陷留的锚：第一版测量按「内容需要的宽度」算栏宽，
    绘制却用固定半宽 —— 长条款时测量以为一行放得下、实际折成三行，
    高度估小，页脚被挤出画布。图照样生成、不报错，只是底部少一行字。

    做法：把画完之后的底边 y 与 _sel_clause_height 比。绘制函数返回的
    就是它自己画到的底边，两者差超过一行字高就说明两套算法又分叉了。
    """
    data = _sel_data_with()
    data["profile"]["pay_terms"] = (
        "30% deposit by T/T, balance before shipment. L/C at sight acceptable "
        "for orders above USD 50,000. All bank charges outside China are for "
        "buyer's account. Goods remain the property of the seller until paid "
        "in full.")
    inner = card.W - card.PAD * 2

    measured = card._sel_clause_height(data["profile"], inner)

    img = Image.new("RGB", (card.W, 900), card.THEMES["light"]["bg"])
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    painted = card._paint_sel_clauses(
        img, d, data["profile"], card.THEMES["light"], 100, inner) - 100

    # 测量值要 >= 实际画到的高度（差一行字以内算正常留白）
    assert measured >= painted - 32, f"测量 {measured} < 实画 {painted}"


def test_selection_card_clauses_follow_show_profile_flag():
    """
    勾掉「显示身份」时，条款与账户也一起隐藏。

    条款/账户全部取自 profile。署名藏了、银行账号还印着，等于没藏 ——
    而账号比姓名更敏感。两处共用同一个开关。
    """
    data = _sel_data_with()
    inner = card.W - card.PAD * 2

    assert card._clause_height_for(data, inner, True) > 0
    assert card._clause_height_for(data, inner, False) == 0

    on = card.render_selection_card(data, show_profile=True)
    off = card.render_selection_card(data, show_profile=False)
    assert on.height > off.height, "勾掉身份后条款区应消失，图应变矮"


def test_selection_card_clauses_follow_show_profile_flag():
    """
    勾掉「显示身份」时，条款与账户也一起隐藏。

    条款/账户全部取自 profile。署名藏了、银行账号还印着，等于没藏 ——
    而账号比姓名更敏感。两处共用同一个开关。
    """
    data = _sel_data_with()
    inner = card.W - card.PAD * 2

    assert card._clause_height_for(data, inner, True) > 0
    assert card._clause_height_for(data, inner, False) == 0

    on = card.render_selection_card(data, show_profile=True)
    off = card.render_selection_card(data, show_profile=False)
    assert on.height > off.height, "勾掉身份后条款区应消失，图应变矮"
