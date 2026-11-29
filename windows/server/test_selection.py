"""
选购单与型号名称的测试。

验证重点
--------
1. 一条「产品 + 型号」只占一行，重复加入合并数量（清单里不能出现两行一样的货）
2. 单价是加入时的快照：之后改价，单子上的数字不变；price_changed 能标出来
3. 有型号的产品不能按产品级加入（清单上会出现画册里根本不存在的价）
4. 没有价格的产品进不了单（否则客户收到一行空白报价）
5. 分享文件是自包含的：图片内联成 base64，产品名/金额都在，且不带外部依赖
6. 型号名称落库、进分享包、进选购单
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, fx_api, pack, quote
from server import selection_api as S
from server import images as images_mod


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "sel.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx.json")
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(quote, "SELECTIONS_DIR", tmp_path / "selections")
    monkeypatch.setattr(pack, "PACKS_DIR", tmp_path / "packs")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯画册", "CNY", 0)
        # 单档产品：直接按产品价卖
        p1 = db.create_product(conn, aid, "GK-80", name="工矿灯 GK-80",
                               price_base_cents=20000)
        # 多档产品：必须按型号卖
        p2 = db.create_product(conn, aid, "Y220", name="汽车大灯 Y220")
        v1 = db.create_variant(conn, p2, "H4", price_base_cents=30000,
                               name="LED 远光 6000K")
        # 未定价产品：进单必须被拦
        p3 = db.create_product(conn, aid, "NP-1", name="还没定价")
    conn.close()
    return {"album_id": aid, "p1": p1, "p2": p2, "p3": p3, "v1": v1, "dir": tmp_path}


def body(obj):
    if hasattr(obj, "body"):
        return json.loads(obj.body)
    return obj


def open_selection(aid, **kw):
    res = body(S.selection_create(aid, S.SelectionCreateIn(**kw)))
    assert res["ok"] is True
    return res


def detail(sid):
    return body(S.selection_get(sid))


# ---------------------------------------------------------------- 单头

def test_create_and_list_selection(env):
    aid = env["album_id"]
    res = open_selection(aid, customer="老客户 A", note="两周交期")
    sid = res["order"]["id"]
    assert res["count"] == 0
    assert res["total_cents"] == 0
    assert res["order"]["customer"] == "老客户 A"
    # 标题留空时自动带日期，不会在列表里出现一排「选购单」
    assert res["order"]["title"]

    lst = body(S.selection_list(aid))
    assert lst["count"] == 1
    assert lst["selections"][0]["item_count"] == 0


def test_update_and_delete_selection(env):
    aid = env["album_id"]
    sid = open_selection(aid)["order"]["id"]

    upd = body(S.selection_update(sid, S.SelectionUpdateIn(title="报价单 V2")))
    assert upd["order"]["title"] == "报价单 V2"

    gone = body(S.selection_delete(sid))
    assert gone["deleted"] == sid
    assert body(S.selection_list(aid))["count"] == 0


# ---------------------------------------------------------------- 明细

def test_add_item_merges_same_product_and_variant(env):
    aid, sid = env["album_id"], open_selection(env["album_id"])["order"]["id"]

    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p1"], qty=2)))
    res = body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p1"], qty=3)))

    assert res["merged"] is True
    assert res["count"] == 1                 # 仍然一行
    assert res["items"][0]["qty"] == 5
    assert res["total_cents"] == 5 * 20000


def test_variant_items_are_separate_lines(env):
    sid = open_selection(env["album_id"])["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p2"], variant_id=env["v1"], qty=1)))
    res = body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p1"], qty=1)))
    assert res["count"] == 2


def test_product_level_blocked_when_variants_exist(env):
    """有型号的产品按产品级加入 = 清单上出现一个画册里不存在的价，必须拦住。"""
    sid = open_selection(env["album_id"])["order"]["id"]
    res = S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p2"], qty=1))
    assert isinstance(res, fx_api.JSONResponse)
    assert res.status_code == 400
    assert body(res)["error"]["code"] == "NEED_VARIANT"


def test_unpriced_product_blocked(env):
    sid = open_selection(env["album_id"])["order"]["id"]
    res = S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p3"], qty=1))
    assert res.status_code == 400
    assert body(res)["error"]["code"] == "UNPRICED"


def test_qty_unit_update_and_delete(env):
    sid = open_selection(env["album_id"])["order"]["id"]
    added = body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p1"], qty=1)))
    iid = added["item_id"]

    res = body(S.selection_item_update(iid, S.SelectionItemPatchIn(
        qty=12, unit="个")))
    assert res["items"][0]["qty"] == 12
    assert res["items"][0]["unit"] == "个"
    assert res["total_cents"] == 12 * 20000

    # 0 套没有意义。pydantic 在入口就挡了，这里直接绕过去验证库层同样挡住。
    bad = S.selection_item_update(
        iid, S.SelectionItemPatchIn.model_construct(qty=0))
    assert bad.status_code == 400
    assert body(bad)["error"]["code"] == "BAD_QTY"

    res = body(S.selection_item_delete(iid))
    assert res["count"] == 0
    assert res["total_cents"] == 0


def test_unit_price_uses_album_rule(env):
    """报价必须含册级调整：拿成本价填单等于把底价直接发给客户。"""
    aid = env["album_id"]
    conn = db.connect()
    with db.transaction(conn):
        db.update_album(conn, aid, rule_percent=15)
    conn.close()

    sid = open_selection(aid)["order"]["id"]
    res = body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p1"], qty=1)))
    assert res["items"][0]["unit_price_cents"] == 23000     # 20000 × 1.15


# ---------------------------------------------------------------- 价格快照

def test_price_snapshot_survives_product_price_change(env):
    aid = env["album_id"]
    sid = open_selection(aid)["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p1"], qty=2)))

    conn = db.connect()
    with db.transaction(conn):
        db.update_product_prices(conn, env["p1"], price_base_cents=25000)
    conn.close()

    d = detail(sid)
    it = d["items"][0]
    assert it["unit_price_cents"] == 20000        # 单子上还是加入时的价
    assert it["current_unit_price_cents"] == 25000
    assert it["price_changed"] is True
    assert d["total_cents"] == 40000

    synced = body(S.selection_sync_prices(sid))
    assert synced["changed"] == 1
    assert synced["items"][0]["unit_price_cents"] == 25000
    assert synced["items"][0]["price_changed"] is False


# ---------------------------------------------------------------- 分享文件

def _put_image(album_id, product_id, variant_id=None):
    from PIL import Image
    import io

    buf = io.BytesIO()
    Image.new("RGB", (600, 600), (240, 60, 60)).save(buf, "JPEG")
    data = buf.getvalue()
    info = images_mod.save(album_id, "shot.jpg", data)
    conn = db.connect()
    try:
        with db.transaction(conn):
            iid = db.add_image(conn, album_id, product_id, info["filename"],
                               info["stored"], info["ext"], info["width"],
                               info["height"], info["bytes"],
                               variant_id=variant_id)
        return iid
    finally:
        conn.close()


def test_share_builds_self_contained_html(env):
    aid = env["album_id"]
    _put_image(aid, env["p2"], env["v1"])
    sid = open_selection(aid, customer="ACME")["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p2"], variant_id=env["v1"], qty=3, unit="套")))

    res = body(S.selection_share(sid))
    assert res["ok"] is True
    assert res["count"] == 1
    assert res["images"] == 1
    assert res["total_cents"] == 3 * 30000

    p = Path(res["path"])
    assert p.is_file()
    html = p.read_text(encoding="utf-8")

    assert "汽车大灯 Y220" in html
    assert "H4" in html
    assert "LED 远光 6000K" in html          # 型号名称进单
    assert "900.00" in html                  # 3 × 300
    assert "data:image/jpeg;base64," in html  # 图片内联，文件可单独转发
    assert "http://" not in html and "https://" not in html
    assert "ACME" in html


def test_share_html_escapes_product_name(env):
    """产品名里带 </script> 也不能把页面截断 —— 这是导出类功能最常见的事故。"""
    aid = env["album_id"]
    conn = db.connect()
    with db.transaction(conn):
        pid = db.create_product(conn, aid, "XSS-1", name="<b>粗</b></script>",
                                price_base_cents=1000)
    conn.close()
    sid = open_selection(aid)["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=pid, qty=1)))

    html = Path(body(S.selection_share(sid))["path"]).read_text(encoding="utf-8")
    assert "</script>" not in html
    assert "&lt;/script&gt;" in html


# ---------------------------------------------------------------- 型号名称

def test_variant_name_roundtrip(env):
    pid = env["p2"]
    res = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(
        code="H7", name="LED 近光")))
    vid = res["variant"]["id"]
    assert res["variant"]["name"] == "LED 近光"

    upd = body(fx_api.variant_update(vid, fx_api.VariantUpdateIn(name="LED 近光 4300K")))
    assert upd["variant"]["name"] == "LED 近光 4300K"

    # 空串 = 清掉名称，界面回落成 code
    cleared = body(fx_api.variant_update(vid, fx_api.VariantUpdateIn(name="")))
    assert cleared["variant"]["name"] == ""

    # 只改名称不能被「没有任何要修改的字段」拦下
    only_name = fx_api.variant_update(vid, fx_api.VariantUpdateIn(name="又改了"))
    assert isinstance(only_name, dict)


def test_variant_name_in_pack_and_selection_label(env):
    aid, sid = env["album_id"], open_selection(env["album_id"])["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p2"], variant_id=env["v1"], qty=1)))
    it = detail(sid)["items"][0]
    assert it["variant_label"] == "H4 · LED 远光 6000K"

    conn = db.connect()
    try:
        with db.transaction(conn):
            # 另外两档补价，打包才不会因未定价被拦（p3 是故意留空的）
            db.create_variant(conn, env["p2"], "H1", price_base_cents=31000)
            db.update_product_prices(conn, env["p3"], price_base_cents=5000)
        data = pack.collect(conn, aid)
    finally:
        conn.close()
    p = [x for x in data["products"] if x["sku"] == "Y220"][0]
    names = {v["code"]: v["name"] for v in p["variants"]}
    assert names["H4"] == "LED 远光 6000K"
    assert names["H1"] == ""


def test_products_payload_exposes_variant_images(env):
    """
    型号图要随产品列表一起下发。

    没有这个字段时，一个「图片全挂在型号上」的产品在产品页与挑货列表里
    只有一张占位图标 —— 而它其实有图。产品级与型号级两组必须分开，
    混在一起会让产品封面变成某个接口的照片。
    """
    aid = env["album_id"]
    _put_image(aid, env["p2"], env["v1"])

    res = fx_api.album_products(aid)
    assert str(env["v1"]) in res["variant_images"]
    assert res["variant_images"][str(env["v1"])][0]["thumb_url"].endswith("/thumb")
    # 只挂了型号图，产品级那组应为空
    assert str(env["p2"]) not in res["images"]




# --------------------------------------------------------------- 单号一致性
#
# 单号不是库里的列，是 `S + id 补零到 4 位`。之前这个格式被抄了三遍，
# 其中两处还抄错了键名（去读不存在的 order["no"]），导致：
#   分享 HTML 有单号、长图副标题没有、Excel 的 PI No. 整行消失。
# 这几条测试钉住「只有一处拼单号，且各交付物都拿得到」。


def test_selection_no_format():
    """单号格式：S + 4 位补零。客户对单号谈事，位数必须固定。"""
    assert db.selection_no(1) == "S0001"
    assert db.selection_no(42) == "S0042"
    assert db.selection_no(1234) == "S1234"
    # 超过 4 位不截断（一万张单之后不能撞号）
    assert db.selection_no(12345) == "S12345"


def test_selection_no_never_raises_on_garbage():
    """拿不到 id 时返回空串，而不是把整个出表流程打断。"""
    assert db.selection_no(None) == ""
    assert db.selection_no("abc") == ""


def _open(env):
    """建一张带一条明细的单，返回 id。"""
    sid = open_selection(env["album_id"], customer="ACME")["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["p1"], qty=2)))
    return sid


def _detail(env, sid):
    conn = db.connect(env["dir"] / "sel.db")
    try:
        return db.selection_detail(conn, sid)
    finally:
        conn.close()


def test_detail_exposes_no(env):
    """selection_detail 的 order 里必须有 no —— 下游几处都靠它。"""
    sid = _open(env)
    assert _detail(env, sid)["order"]["no"] == db.selection_no(sid)


def test_quote_html_shows_same_no(env):
    """分享 HTML 里的单号必须与 db.selection_no 一致。"""
    sid = _open(env)
    html = quote.render_detail(_detail(env, sid), {})
    assert db.selection_no(sid) in html


def test_quote_filename_uses_no(env):
    """分享文件名里的单号也要一致（用户按文件名找单子）。"""
    sid = _open(env)
    conn = db.connect(env["dir"] / "sel.db")
    try:
        res = quote.build(conn, sid)
    finally:
        conn.close()
    assert db.selection_no(sid) in Path(res["path"]).name


def test_card_subtitle_contains_no(env):
    """长图副标题要有单号：客户在微信里收到图，得能对上哪张单。"""
    from server import card

    sid = _open(env)
    sub = card._sel_subtitle(_detail(env, sid))
    assert db.selection_no(sid) in sub, sub
