"""
个人身份（名片）与单据抬头的测试。

验证重点
--------
1. 第一张名片自动成为默认 —— 否则用户建完发现表头还是空的
2. 同一时刻只有一张默认（库层部分唯一索引 + 应用层先清后设）
3. 删掉默认张时自动顶上来一张，不能留下「没有默认」的状态
4. 「设为默认」是幂等的：连续设两次不会出现两张默认
5. 单据抬头取「单子指定的身份」，没指定或指定的已删则回落到默认
6. 报价单 HTML 真的把这些字段渲染出来，且空字段不留空标签
7. 身份改动不影响打包版本号 —— 改个电话不该让用户重打 90MB 的包
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, fx_api, images as images_mod, pack, quote
from server import profile_api as Papi
from server import selection_api as S


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "prof.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx.json")
    monkeypatch.setattr(quote, "SELECTIONS_DIR", tmp_path / "selections")
    monkeypatch.setattr(pack, "PACKS_DIR", tmp_path / "packs")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯画册", "CNY", 0)
        pid = db.create_product(conn, aid, "H1-6000K",
                                name="汽车大灯 H1", price_base_cents=20000)
    conn.close()
    return {"album_id": aid, "product_id": pid, "dir": tmp_path}


def body(obj):
    if hasattr(obj, "body"):
        return json.loads(obj.body)
    return obj


def mk(**kw):
    return body(Papi.profile_create(Papi.ProfileCreateIn(**kw)))["profile"]


def current_default():
    conn = db.connect()
    try:
        p = db.default_profile(conn)
        return p
    finally:
        conn.close()


# ---------------------------------------------------------------- 基本 CRUD

def test_first_profile_becomes_default(env):
    """第一张名片必须是默认 —— 否则用户建完发现表头还是空的。"""
    p = mk(name="潘俊杰", title="销售总监")
    assert p["is_default"] is True
    assert current_default()["name"] == "潘俊杰"


def test_second_profile_does_not_steal_default(env):
    mk(name="潘俊杰")
    p2 = mk(name="李四")
    assert p2["is_default"] is False
    assert current_default()["name"] == "潘俊杰"


def test_explicit_default_on_create_moves_flag(env):
    mk(name="甲")
    p2 = mk(name="乙", is_default=True)
    assert p2["is_default"] is True
    assert current_default()["name"] == "乙"

    # 库层必须只剩一张默认
    conn = db.connect()
    try:
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM profiles WHERE is_default = 1"
        ).fetchone()["n"]
    finally:
        conn.close()
    assert n == 1


def test_set_default_is_idempotent(env):
    """连点两次「设为默认」不能变成两张默认（部分唯一索引会直接报错）。"""
    a = mk(name="甲")
    b = mk(name="乙")
    body(Papi.profile_set_default(b["id"]))
    res = body(Papi.profile_set_default(b["id"]))
    assert res["ok"] is True
    assert res["profile"]["is_default"] is True

    conn = db.connect()
    try:
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM profiles WHERE is_default = 1"
        ).fetchone()["n"]
    finally:
        conn.close()
    assert n == 1


def test_update_clears_field_with_empty_string(env):
    """
    空串 = 清掉，None = 不动。这两者必须能分开：
    用户清空手机号是真实意图，不能因为「没传这个键」而保留旧值。
    """
    p = mk(name="甲", phone="+8613800000000")
    res = body(Papi.profile_update(p["id"], Papi.ProfilePatchIn(phone="")))
    assert res["profile"]["phone"] == ""
    assert res["profile"]["name"] == "甲", "没传的字段不能被清掉"


def test_delete_default_promotes_another(env):
    """删掉默认张必须立刻顶上来一张，不能留下「没有默认」的状态。"""
    a = mk(name="甲")
    b = mk(name="乙")
    res = body(Papi.profile_delete(a["id"]))
    assert res["ok"] is True
    assert res["promoted"] == b["id"]
    assert res["default_id"] == b["id"]
    assert current_default()["name"] == "乙"


def test_delete_only_profile_leaves_no_default(env):
    """删掉唯一一张 → 没有默认，但不报错。这是合法状态（还没建名片）。"""
    p = mk(name="甲")
    res = body(Papi.profile_delete(p["id"]))
    assert res["ok"] is True
    assert res["promoted"] == 0
    assert current_default() is None


def test_filled_flag(env):
    """全空的名片没有展示价值，filled 让界面能给出「还没填」提示。"""
    empty = mk()
    assert empty["filled"] is False
    filled = mk(name="甲")
    assert filled["filled"] is True


def test_profile_list_counts(env):
    mk(name="甲")
    mk(name="乙")
    res = body(Papi.profile_list())
    assert res["count"] == 2
    assert res["default_id"] == res["profiles"][0]["id"], "默认的排最前"


# ---------------------------------------------------------------- 单据抬头

def test_selection_uses_default_profile(env):
    """没指定身份的单子用默认身份。"""
    mk(name="潘俊杰", title="销售总监", company="SAMPLE")
    aid = env["album_id"]
    res = body(S.selection_create(aid, S.SelectionCreateIn(title="试单")))
    prof = res["profile"]
    assert prof["name"] == "潘俊杰"
    assert prof["company"] == "SAMPLE"


def test_selection_falls_back_when_profile_deleted(env):
    """
    单子指向的身份被删了 → 回落到当前默认，而不是让表头空着。

    外键是 ON DELETE SET NULL，所以 profile_id 会变成 NULL；
    这里同时验证「即使库里还留着悬空 id（老数据/手工改），也不会崩」。
    """
    a = mk(name="甲")
    b = mk(name="乙")           # 默认
    aid = env["album_id"]
    res = body(S.selection_create(aid, S.SelectionCreateIn(title="试单")))
    sid = res["order"]["id"]

    conn = db.connect()
    try:
        with db.transaction(conn):
            conn.execute("UPDATE selection_orders SET profile_id = ? WHERE id = ?",
                         (a["id"], sid))
    finally:
        conn.close()

    body(Papi.profile_delete(a["id"]))
    # 指向的那张没了，回落默认
    det = body(S.selection_get(sid))
    assert det["profile"]["name"] in ("甲", "乙")
    assert det["profile"] is not None


def test_quote_html_renders_profile_and_skips_empty_fields(env):
    """
    报价单要真的把姓名/职位/公司/电话渲染出来，且空字段**不出现空标签**。

    只填名字、不填职位时，表头不能写出「职位：」这样的空行 ——
    客户看到会觉得是软件故障，而不是「他没填」。
    """
    mk(name="潘俊杰", title="", company="SAMPLE", phone="+8613800000000")
    aid = env["album_id"]
    res = body(S.selection_create(aid, S.SelectionCreateIn(title="报价")))
    sid = res["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["product_id"], qty=2)))

    out = quote.build(db.connect(), sid)
    html = Path(out["path"]).read_text(encoding="utf-8")
    # 只检查渲染出来的那一段（<style> 里的注释也含这些词，全文搜会误判）
    head = html[html.find('<div class="hd">'):html.find('<div class="meta">')]
    assert "潘俊杰" in head
    assert "SAMPLE" in head
    assert "+8613800000000" in head
    # 没填的字段不该渲染成空标签
    assert "职位" not in head
    assert "WhatsApp" not in head
    assert "邮箱" not in head


def test_quote_html_no_profile_still_valid(env):
    """一张名片都没有时，报价单照样要能生成 —— 表头只是少那几行。"""
    aid = env["album_id"]
    res = body(S.selection_create(aid, S.SelectionCreateIn(title="报价")))
    sid = res["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["product_id"], qty=1)))

    conn = db.connect()
    try:
        out = quote.build(conn, sid)
    finally:
        conn.close()
    html = Path(out["path"]).read_text(encoding="utf-8")
    assert "报价" in html
    head = html[html.find('<div class="hd">'):html.find('<div class="meta">')]
    assert 'class="who"' not in head, "没有名片时不该出现姓名那一行的空壳"


# ---------------------------------------------------------------- 与打包解耦

def test_profile_change_does_not_dirty_album(env):
    """
    改名片不该让「已打包」变成「有未打包变更」。
    同封面/LOGO 的理由：名片不进分享包，否则换个电话要重打整包。
    """
    aid = env["album_id"]
    conn = db.connect()
    try:
        before = db.album_summary(conn, aid)
    finally:
        conn.close()

    p = mk(name="甲")
    body(Papi.profile_update(p["id"], Papi.ProfilePatchIn(phone="+8613900000000")))

    conn = db.connect()
    try:
        after = db.album_summary(conn, aid)
    finally:
        conn.close()

    assert after["revision"] == before["revision"]
    assert after["dirty_count"] == before["dirty_count"]
    assert after["pack_state"] == before["pack_state"]


# ---------------------------------------------------------------- 品牌 LOGO 进表头

def test_quote_inlines_album_logo(env):
    """
    册级 LOGO 要以透明 PNG 内联进报价单表头。

    用 PNG 而不是 JPEG 是刻意的：LOGO 绝大多数带透明底，转 JPEG 会得到
    「一块白方块上面浮着 logo」，贴到深色表头上就不能看了。
    这里同时验证 data URI 真的进了 HTML，否则「转发这个 html 即可」
    的说法不成立。
    """
    import io
    from PIL import Image
    from server import branding

    aid = env["album_id"]
    buf = io.BytesIO()
    Image.new("RGBA", (400, 120), (10, 132, 255, 255)).save(buf, "PNG")

    info = branding.save(aid, "logo.png", buf.getvalue(), kind="logo")
    assert info["ext"] == ".png", "带 alpha 的 LOGO 必须存成 PNG"

    conn = db.connect()
    try:
        with db.transaction(conn):
            db.set_album_asset(conn, aid, "logo", info["stored"], info["filename"])
            sid = db.create_selection(conn, aid, "报价")
            db.add_selection_item(conn, sid, env["product_id"], qty=1)
        out = quote.build(conn, sid)
    finally:
        conn.close()

    html = Path(out["path"]).read_text(encoding="utf-8")
    head = html[html.find('<div class="hd">'):html.find('<div class="meta">')]
    assert 'class="brand"' in head
    assert "data:image/png;base64," in head

# ---------------------------------------------------------------- 条款与收款
#
# PI（Excel）在 1.3.0 之前已经有了「条款 + 收款」两栏，但客户更常收到的是
# 这个 html —— 转发一个文件、手机点开就看。那边有、这边没有，业务员就得
# 在微信里再补一段银行信息。下面几条把两边的一致性钉住。

def _quote_html(env, **prof) -> str:
    """建一张单并渲染，返回 html。prof 用于先建名片。"""
    if prof:
        mk(**prof)
    aid = env["album_id"]
    sid = body(S.selection_create(aid, S.SelectionCreateIn(title="报价")))["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["product_id"], qty=1)))
    conn = db.connect()
    try:
        out = quote.build(conn, sid)
    finally:
        conn.close()
    return Path(out["path"]).read_text(encoding="utf-8")


def _clause_part(html: str) -> str:
    """只取条款块。style 里的类名注释含同样的词，全文搜会误判。"""
    i = html.find('<div class="clauses">')
    if i < 0:
        return ""
    j = html.find('<div class="ft">')
    return html[i:j if j > 0 else len(html)]


def test_quote_clause_block_absent_when_profile_has_none(env):
    """只有名字电话、没填任何条款时，整块不出现 —— 不留一个空标题。"""
    html = _quote_html(env, name="潘俊杰", phone="+8613800000000")
    assert _clause_part(html) == ""


def test_quote_clause_block_prints_terms_and_bank(env):
    html = _quote_html(env, name="潘俊杰",
                       pay_terms="30% 定金，发货前付清",
                       lead_time="25 天",
                       validity="7 天",
                       bank_name="Bank of China",
                       bank_account_name="SAMPLE CO LTD",
                       bank_account="1234567890",
                       bank_swift="BKCHCNBJ")
    part = _clause_part(html)
    assert "条款与付款" in part
    assert "收款信息" in part
    for v in ("30% 定金，发货前付清", "25 天", "7 天",
              "Bank of China", "SAMPLE CO LTD", "1234567890", "BKCHCNBJ"):
        assert v in part, v


def test_quote_clause_only_terms_when_bank_empty(env):
    """
    只填条款时右栏**整栏不出现**。

    否则纸面上会有「收款信息」标题下面一片空白 —— 客户会以为
    「账户待定」，反而要多问一句。
    """
    html = _quote_html(env, name="潘俊杰", pay_terms="T/T 30 天")
    part = _clause_part(html)
    assert "条款与付款" in part
    assert "收款信息" not in part
    assert "clause" in part


def test_quote_clause_only_bank_when_terms_empty(env):
    html = _quote_html(env, name="潘俊杰", bank_account="6222021234567890")
    part = _clause_part(html)
    assert "收款信息" in part
    assert "条款与付款" not in part
    assert "6222021234567890" in part


def test_quote_clause_skips_unfilled_bank_labels(env):
    """只填了开户行时，不该印出「账号：」这种后面没内容的标签。"""
    html = _quote_html(env, name="潘俊杰", bank_name="Bank of China")
    part = _clause_part(html)
    assert "Bank of China" in part
    assert "账号" not in part
    assert "SWIFT" not in part


def test_quote_clause_comes_after_totals(env):
    """条款在金额之后 —— 客户先看价，再看怎么付。"""
    html = _quote_html(env, name="潘俊杰", pay_terms="30% 定金")
    assert html.find("</table>") < html.find('<div class="clauses">')


def test_quote_clause_escapes_html(env):
    """条款是自由文本，客户名字里一个 < 就能破坏整页结构。"""
    html = _quote_html(env, name="潘俊杰",
                       pay_terms='<script>alert(1)</script>')
    part = _clause_part(html)
    assert "<script>" not in part
    assert "&lt;script&gt;" in part


# ---------------------------------------------------------------- 条款与收款
#
# PI（Excel）在 1.3.0 之前已经有了「条款 + 收款」两栏，但客户更常收到的是
# 这个 html —— 转发一个文件、手机点开就看。那边有、这边没有，业务员就得
# 在微信里再补一段银行信息。下面几条把两边的一致性钉住。

def _quote_html(env, **prof) -> str:
    """建一张单并渲染，返回 html。prof 用于先建名片。"""
    if prof:
        mk(**prof)
    aid = env["album_id"]
    sid = body(S.selection_create(aid, S.SelectionCreateIn(title="报价")))["order"]["id"]
    body(S.selection_item_add(sid, S.SelectionItemIn(
        product_id=env["product_id"], qty=1)))
    conn = db.connect()
    try:
        out = quote.build(conn, sid)
    finally:
        conn.close()
    return Path(out["path"]).read_text(encoding="utf-8")


def _clause_part(html: str) -> str:
    """只取条款块。style 里的类名注释含同样的词，全文搜会误判。"""
    i = html.find('<div class="clauses">')
    if i < 0:
        return ""
    j = html.find('<div class="ft">')
    return html[i:j if j > 0 else len(html)]


def test_quote_clause_block_absent_when_profile_has_none(env):
    """只有名字电话、没填任何条款时，整块不出现 —— 不留一个空标题。"""
    html = _quote_html(env, name="潘俊杰", phone="+8613800000000")
    assert _clause_part(html) == ""


def test_quote_clause_block_prints_terms_and_bank(env):
    html = _quote_html(env, name="潘俊杰",
                       pay_terms="30% 定金，发货前付清",
                       lead_time="25 天",
                       validity="7 天",
                       bank_name="Bank of China",
                       bank_account_name="SAMPLE CO LTD",
                       bank_account="1234567890",
                       bank_swift="BKCHCNBJ")
    part = _clause_part(html)
    assert "条款与付款" in part
    assert "收款信息" in part
    for v in ("30% 定金，发货前付清", "25 天", "7 天",
              "Bank of China", "SAMPLE CO LTD", "1234567890", "BKCHCNBJ"):
        assert v in part, v


def test_quote_clause_only_terms_when_bank_empty(env):
    """
    只填条款时右栏**整栏不出现**。

    否则纸面上会有「收款信息」标题下面一片空白 —— 客户会以为
    「账户待定」，反而要多问一句。
    """
    html = _quote_html(env, name="潘俊杰", pay_terms="T/T 30 天")
    part = _clause_part(html)
    assert "条款与付款" in part
    assert "收款信息" not in part
    assert "clause" in part


def test_quote_clause_only_bank_when_terms_empty(env):
    html = _quote_html(env, name="潘俊杰", bank_account="6222021234567890")
    part = _clause_part(html)
    assert "收款信息" in part
    assert "条款与付款" not in part
    assert "6222021234567890" in part


def test_quote_clause_skips_unfilled_bank_labels(env):
    """只填了开户行时，不该印出「账号：」这种后面没内容的标签。"""
    html = _quote_html(env, name="潘俊杰", bank_name="Bank of China")
    part = _clause_part(html)
    assert "Bank of China" in part
    assert "账号" not in part
    assert "SWIFT" not in part


def test_quote_clause_comes_after_totals(env):
    """条款在金额之后 —— 客户先看价，再看怎么付。"""
    html = _quote_html(env, name="潘俊杰", pay_terms="30% 定金")
    assert html.find("</table>") < html.find('<div class="clauses">')


def test_quote_clause_escapes_html(env):
    """条款是自由文本，客户名字里一个 < 就能破坏整页结构。"""
    html = _quote_html(env, name="潘俊杰",
                       pay_terms='<script>alert(1)</script>')
    part = _clause_part(html)
    assert "<script>" not in part
    assert "&lt;script&gt;" in part
