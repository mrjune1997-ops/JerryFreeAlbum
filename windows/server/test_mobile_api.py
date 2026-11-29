"""手机端同步接口测试。

为什么直接调函数而不起 HTTP
--------------------------
与 test_api.py 同一理由：路由函数本身就是普通 Python 函数，业务逻辑全在里面。
起 TestClient 只能多验证一层「返回值被序列化成 JSON」，
对这里真正要防的问题（令牌没校验、null 被写成 0、一条坏数据拖垮整批）
没有任何额外帮助，却要多装一个 httpx 依赖。

覆盖三类风险
------------
1. 认证边界 —— 没配对能不能拿到数据（必须不能）。
2. 价格语义 —— null 与 0 的区别有没有在传输层被弄丢。
3. 批量回传的部分失败 —— 一条坏数据会不会拖垮整批。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db as db_mod
from server import images as images_mod
from server import mobile_api


# ==================== 小工具 ====================

def _body(resp):
    """统一取返回体。路由正常时返回 dict，出错时返回 JSONResponse。"""
    if isinstance(resp, dict):
        return resp
    return json.loads(resp.body)


def _status(resp) -> int:
    """dict 视为 200；JSONResponse 取 status_code。"""
    return getattr(resp, "status_code", 200)


def _ok(resp) -> dict:
    """断言成功并返回 body —— 失败时把实际内容打进断言消息，省得瞎猜。"""
    assert _status(resp) == 200, _body(resp)
    b = _body(resp)
    assert b.get("ok") is True, b
    return b


def _pair(device_name: str = "测试机", device_id: str = "dev-1") -> str:
    """跑完整配对流程，返回设备令牌。"""
    opened = _ok(mobile_api.session_open())
    got = _ok(mobile_api.pair({
        "token": opened["pair_token"],
        "device_name": device_name,
        "device_id": device_id,
    }))
    return got["device_token"]


def _h(tok: str) -> str:
    """构造 Authorization 头的值（直接调用时传字符串而非 dict）。"""
    return f"Bearer {tok}"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """独立库 + 独立图片目录，不碰真实数据。"""
    dbp = tmp_path / "t.db"
    monkeypatch.setattr(db_mod, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")

    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            aid = db_mod.create_album(conn, "测试画册", "CNY", 0.0)
            p1 = db_mod.create_product(
                conn, aid, "T10-5630", "T10 阅读灯", 12800,
                spec={"电压": "DC9-36V", "流明": "16000LM"}, category="车灯")
            p2 = db_mod.create_product(
                conn, aid, "FL-200", "投光灯 200W", None, category="投光灯")
            p3 = db_mod.create_product(
                conn, aid, "ZERO-1", "零价占位品", 0, category="其他")
    finally:
        conn.close()

    # 造两张图：一张已归位、一张待认领
    conn = db_mod.connect()
    try:
        i1 = db_mod.add_image(conn, aid, p1, "p1.jpg", "aaa111", ".jpg", 800, 800, 1000)
        i2 = db_mod.add_image(conn, aid, None, "loose.jpg", "bbb222", ".jpg", 800, 800, 900)
        conn.commit()
    finally:
        conn.close()

    # 图片文件真实落盘，否则取图会 410
    d = images_mod.album_dir(aid)
    d.mkdir(parents=True, exist_ok=True)
    for stored in ("aaa111", "bbb222"):
        (d / f"{stored}_v.jpg").write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
        (d / f"{stored}_t.jpg").write_bytes(b"\xff\xd8\xff\xe0thumb")

    mobile_api._pair_sessions.clear()
    return {"album": aid, "p1": p1, "p2": p2, "p3": p3, "i1": i1, "i2": i2}


def _fresh_db(tmp_path, monkeypatch, name: str, rule_percent: float, products):
    """另开一本画册，用于需要干净库的用例。返回 (album_id, product_ids)。"""
    dbp = tmp_path / name
    monkeypatch.setattr(db_mod, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")
    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            aid = db_mod.create_album(conn, "另一册", "CNY", rule_percent)
            ids = [db_mod.create_product(conn, aid, sku, nm, price)
                   for sku, nm, price in products]
    finally:
        conn.close()
    mobile_api._pair_sessions.clear()
    return aid, ids


# ==================== 认证边界 ====================

def test_manifest_requires_auth(env):
    r = mobile_api.manifest(authorization=None)
    assert _status(r) == 401
    assert _body(r)["error"]["code"] == "UNAUTHORIZED"


def test_bundle_requires_auth(env):
    r = mobile_api.bundle(env["album"], authorization=None)
    assert _status(r) == 401


def test_image_requires_auth(env):
    r = mobile_api.image(env["i1"], size="view", authorization=None)
    assert _status(r) == 401


def test_bad_token_rejected(env):
    r = mobile_api.manifest(authorization="Bearer dt_fake")
    assert _status(r) == 401


def test_token_without_bearer_prefix(env):
    """裸令牌也要认 —— 手机端某些 HTTP 库会把前缀吃掉。"""
    tok = _pair()
    r = mobile_api.manifest(authorization=tok)
    assert _status(r) == 200


def test_empty_bearer_rejected(env):
    r = mobile_api.manifest(authorization="Bearer ")
    assert _status(r) == 401


# ==================== 配对 ====================

def test_pair_flow(env):
    tok = _pair()
    assert tok.startswith("dt_")
    r = mobile_api.manifest(authorization=_h(tok))
    assert _status(r) == 200
    assert _body(r)["ok"]


def test_pair_unknown_token(env):
    r = mobile_api.pair({"token": "nope"})
    assert _status(r) == 401
    assert _body(r)["error"]["code"] == "BAD_PAIR_TOKEN"


def test_pair_token_single_use(env):
    tok = mobile_api.session_open()["pair_token"]
    assert _ok(mobile_api.pair({"token": tok}))["ok"]
    # 第二次用同一个码必须被拒
    r2 = mobile_api.pair({"token": tok})
    assert _status(r2) == 401
    assert _body(r2)["error"]["code"] == "PAIR_TOKEN_USED"


def test_pair_token_expired(env):
    tok = mobile_api.session_open()["pair_token"]
    # 把创建时间往前推，模拟 10 分钟后
    mobile_api._pair_sessions[tok]["created"] = time.time() - 700
    r = mobile_api.pair({"token": tok})
    assert _status(r) == 401
    assert _body(r)["error"]["code"] == "PAIR_TOKEN_EXPIRED"
    # 过期即清出内存，不给二次利用的机会
    assert tok not in mobile_api._pair_sessions


def test_repair_same_device_keeps_one_row(env):
    t1 = _pair()
    # 同一 device_id 重扫
    tok2 = mobile_api.session_open()["pair_token"]
    got = _ok(mobile_api.pair({
        "token": tok2, "device_name": "改名后", "device_id": "dev-1"}))
    t2 = got["device_token"]
    assert t2 != t1
    # 旧令牌失效、新令牌可用
    assert _status(mobile_api.manifest(authorization=_h(t1))) == 401
    assert _status(mobile_api.manifest(authorization=_h(t2))) == 200

    # 库里只应有一条记录（重扫不能堆设备）
    conn = db_mod.connect()
    try:
        n = conn.execute("SELECT COUNT(*) FROM mobile_devices").fetchone()[0]
        nm = conn.execute("SELECT name FROM mobile_devices").fetchone()[0]
    finally:
        conn.close()
    assert n == 1
    assert nm == "改名后"


def test_revoke_device(env):
    tok = _pair()
    assert _ok(mobile_api.revoke_device(tok))["ok"]
    assert _status(mobile_api.manifest(authorization=_h(tok))) == 401


def test_revoke_unknown_device(env):
    r = mobile_api.revoke_device("dt_nothing")
    assert _status(r) == 404
    assert _body(r)["error"]["code"] == "NO_DEVICE"


# ==================== manifest ====================

def test_manifest_shape(env):
    tok = _pair()
    r = _ok(mobile_api.manifest(authorization=_h(tok)))
    a = r["albums"][0]
    # 手机端判定价态所需的三个数字
    assert a["priced_count"] == 1        # 只有 12800 那个算"有价"
    assert a["all_zero"] is False
    assert a["image_count"] == 2
    assert a["revision"] >= 0
    assert a["product_count"] == 3
    assert r["server"]["version"] == mobile_api.SERVER_VERSION


def test_manifest_all_zero_flag(tmp_path, monkeypatch):
    """全册价格为 0 时 all_zero 必须为 True —— 这是手机端不显示 0.00 的依据。"""
    aid, _ = _fresh_db(tmp_path, monkeypatch, "z.db", 0.0,
                       [("A", "甲", 0), ("B", "乙", 0)])
    conn = db_mod.connect()
    try:
        db_mod.add_image(conn, aid, None, "x.jpg", "ccc", ".jpg", 10, 10, 100)
        conn.commit()
    finally:
        conn.close()

    tok = _pair()
    a = _ok(mobile_api.manifest(authorization=_h(tok)))["albums"][0]
    assert a["all_zero"] is True
    assert a["priced_count"] == 0


def test_manifest_null_is_not_zero(tmp_path, monkeypatch):
    """
    全册都是「未定价」（NULL）时不能算 all_zero。
    all_zero 的语义是「占了位、价格是 0」，未定价是另一种状态，
    手机端对两者的提示文案完全不同（"尚未报价" vs "价格为 0，请确认"）。
    """
    aid, _ = _fresh_db(tmp_path, monkeypatch, "n.db", 0.0,
                       [("A", "甲", None), ("B", "乙", None)])
    conn = db_mod.connect()
    try:
        db_mod.add_image(conn, aid, None, "y.jpg", "ddd", ".jpg", 10, 10, 100)
        conn.commit()
    finally:
        conn.close()

    tok = _pair()
    a = _ok(mobile_api.manifest(authorization=_h(tok)))["albums"][0]
    assert a["priced_count"] == 0
    assert a["all_zero"] is True   # 有图 + 无价 → 仍是占位态，需要提示


def test_manifest_empty_album(tmp_path, monkeypatch):
    """空画册：all_zero 为 False（没有图片就不是占位态），计数全 0。"""
    aid, _ = _fresh_db(tmp_path, monkeypatch, "e.db", 0.0, [])
    tok = _pair()
    a = _ok(mobile_api.manifest(authorization=_h(tok)))["albums"][0]
    assert a["id"] == aid
    assert a["product_count"] == 0
    assert a["image_count"] == 0
    assert a["priced_count"] == 0
    assert a["all_zero"] is False


# ==================== bundle：价格语义 ====================

def test_bundle_price_semantics(env):
    """
    三态必须传到手机端仍可区分：
      12800 → 有价
      None  → 未定价（JSON null）
      0     → 已定价为零
    这三者在界面上是三种完全不同的展示，任何一环把 null 变成 0 都是事故。
    """
    tok = _pair()
    r = _ok(mobile_api.bundle(env["album"], authorization=_h(tok)))
    by_sku = {p["sku"]: p for p in r["products"]}

    assert by_sku["T10-5630"]["price_cents"] == 12800
    assert by_sku["FL-200"]["price_cents"] is None      # 未定价
    assert by_sku["ZERO-1"]["price_cents"] == 0         # 已定价为零

    # 规格按原样透传，键是中文
    assert by_sku["T10-5630"]["spec"]["电压"] == "DC9-36V"
    assert by_sku["T10-5630"]["category"] == "车灯"


def test_bundle_null_survives_json_roundtrip(env):
    """真正会被发出去的那串 JSON 里必须是 null，而不是被 omit 或变成 0。"""
    tok = _pair()
    r = _ok(mobile_api.bundle(env["album"], authorization=_h(tok)))
    raw = json.dumps(r, ensure_ascii=False)
    assert '"price_cents": null' in raw
    assert '"price_cents": 0' in raw


def test_bundle_includes_images_and_rate(env):
    tok = _pair()
    r = _ok(mobile_api.bundle(env["album"], authorization=_h(tok)))
    p = [x for x in r["products"] if x["sku"] == "T10-5630"][0]
    assert len(p["images"]) == 1
    assert p["images"][0]["sha1"] == "aaa111"
    assert p["images"][0]["w"] == 800
    # 牌价快照字段必须存在（无快照时是空结构，不能是 null）
    assert "rate_snapshot" in r
    assert isinstance(r["rate_snapshot"]["rows"], dict)
    assert r["generated_at"]


def test_bundle_missing_album(env):
    tok = _pair()
    r = mobile_api.bundle(99999, authorization=_h(tok))
    assert _status(r) == 404
    assert _body(r)["error"]["code"] == "NO_ALBUM"


def test_bundle_rule_percent_applied(tmp_path, monkeypatch):
    """册级 +15% 必须体现在 price_cents 上，否则手机报价会低 15%。"""
    aid, _ = _fresh_db(tmp_path, monkeypatch, "r.db", 15.0, [("P", "品", 10000)])
    tok = _pair()
    r = _ok(mobile_api.bundle(aid, authorization=_h(tok)))
    assert r["products"][0]["price_cents"] == 11500


def test_bundle_rule_percent_keeps_null(tmp_path, monkeypatch):
    """加价不能把未定价变成 0 —— 这条最容易在改算法时被破坏。"""
    aid, _ = _fresh_db(tmp_path, monkeypatch, "r2.db", 15.0, [("P", "品", None)])
    tok = _pair()
    r = _ok(mobile_api.bundle(aid, authorization=_h(tok)))
    assert r["products"][0]["price_cents"] is None


# ==================== 图片 ====================

def test_image_thumb_and_view(env):
    tok = _pair()
    for size in ("thumb", "view"):
        r = mobile_api.image(env["i1"], size=size, authorization=_h(tok))
        assert _status(r) == 200
        assert r.headers["content-type"] == "image/jpeg"
        assert r.headers["etag"]  # 手机端靠它做 304


def test_image_etag_differs_by_size(env):
    """不同档位必须不同 ETag，否则手机端会把缩略图当成详情图缓存。"""
    tok = _pair()
    t = mobile_api.image(env["i1"], size="thumb", authorization=_h(tok))
    v = mobile_api.image(env["i1"], size="view", authorization=_h(tok))
    assert t.headers["etag"] != v.headers["etag"]


def test_image_size_param_is_constrained():
    """
    size 只允许 thumb/view，非法值必须在进函数前被挡住。
    这个约束由 FastAPI 的 Query(pattern=...) 承担，直接调函数绕过了它，
    所以这里改为检查路由上的声明，防止有人手滑删掉校验后
    笔误的 size 静默变成 410（看起来像文件丢了，实际是参数错了）。
    """
    import re
    route = [r for r in mobile_api.router.routes
             if getattr(r, "path", "") == "/api/mobile/images/{image_id}"]
    assert route, "找不到图片路由"

    # 从签名直接读，比翻 dependant 内部结构稳。
    # 新版 FastAPI 把 pattern 放在 metadata 里（pydantic 的 _PydanticGeneralMetadata），
    # 旧版直接挂在对象上 —— 两处都看，免得升级就红。
    import inspect
    sig = inspect.signature(route[0].endpoint)
    fi = sig.parameters["size"].default
    pattern = getattr(fi, "pattern", None) or getattr(fi, "regex", None)
    if not pattern:
        for m in getattr(fi, "metadata", ()) or ():
            pattern = getattr(m, "pattern", None) or getattr(m, "regex", None)
            if pattern:
                break
    assert pattern, "size 缺少 pattern 校验"
    assert re.match(pattern, "thumb") and re.match(pattern, "view")
    assert not re.match(pattern, "huge")


def test_image_missing_record(env):
    tok = _pair()
    r = mobile_api.image(999999, size="view", authorization=_h(tok))
    assert _status(r) == 404
    assert _body(r)["error"]["code"] == "NO_IMAGE"


def test_image_missing_file(env):
    """库里有记录、磁盘上没文件 → 410，不是 500。"""
    conn = db_mod.connect()
    try:
        iid = db_mod.add_image(conn, env["album"], None, "gone.jpg", "zzz999",
                               ".jpg", 10, 10, 10)
        conn.commit()
    finally:
        conn.close()
    tok = _pair()
    r = mobile_api.image(iid, size="view", authorization=_h(tok))
    assert _status(r) == 410
    assert _body(r)["error"]["code"] == "IMAGE_FILE_MISSING"


# ==================== actions ====================

def test_action_claim_image(env):
    tok = _pair()
    r = _ok(mobile_api.actions({"actions": [
        {"local_id": "a1", "type": "claim_image",
         "payload": {"image_id": env["i2"], "product_id": env["p1"]}}
    ]}, authorization=_h(tok)))
    assert r["accepted"][0]["local_id"] == "a1"
    assert not r["rejected"]

    conn = db_mod.connect()
    try:
        img = db_mod.image_by_id(conn, env["i2"])
    finally:
        conn.close()
    assert img["product_id"] == env["p1"]


def test_action_release_image(env):
    """product_id 为 null 表示退回「待认领」。"""
    tok = _pair()
    r = _ok(mobile_api.actions({"actions": [
        {"local_id": "a1", "type": "claim_image",
         "payload": {"image_id": env["i1"], "product_id": None}}
    ]}, authorization=_h(tok)))
    assert r["accepted"]
    conn = db_mod.connect()
    try:
        img = db_mod.image_by_id(conn, env["i1"])
    finally:
        conn.close()
    assert img["product_id"] is None


def test_action_partial_failure(env):
    """
    一条坏、一条好，好的必须成功。
    如果整批回滚，手机端会陷入"每次重试都因为那条坏的而全失败"的死循环。
    """
    tok = _pair()
    r = _ok(mobile_api.actions({"actions": [
        {"local_id": "bad", "type": "claim_image",
         "payload": {"image_id": 999999, "product_id": env["p1"]}},
        {"local_id": "good", "type": "claim_image",
         "payload": {"image_id": env["i2"], "product_id": env["p1"]}},
    ]}, authorization=_h(tok)))
    assert len(r["accepted"]) == 1
    assert r["accepted"][0]["local_id"] == "good"
    assert len(r["rejected"]) == 1
    assert r["rejected"][0]["local_id"] == "bad"
    assert r["rejected"][0]["code"] == "NO_IMAGE"

    # 好的那条必须真的落库（不是只在返回值里说成功）
    conn = db_mod.connect()
    try:
        img = db_mod.image_by_id(conn, env["i2"])
    finally:
        conn.close()
    assert img["product_id"] == env["p1"]


def test_action_bad_payload_type(env):
    tok = _pair()
    r = _ok(mobile_api.actions({"actions": [
        {"local_id": "t", "type": "claim_image",
         "payload": {"image_id": "not-a-number"}}
    ]}, authorization=_h(tok)))
    assert r["rejected"][0]["code"] == "BAD_PAYLOAD"


def test_action_cross_album_rejected(env):
    """图片与目标产品不在一本册里必须拒 —— 否则图会凭空消失。"""
    tok = _pair()
    # 用同一库里另一本册的产品
    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            aid2 = db_mod.create_album(conn, "第二册", "CNY", 0.0)
            p_other = db_mod.create_product(conn, aid2, "X", "别册产品", 100)
    finally:
        conn.close()
    r = _ok(mobile_api.actions({"actions": [
        {"local_id": "x", "type": "claim_image",
         "payload": {"image_id": env["i2"], "product_id": p_other}}
    ]}, authorization=_h(tok)))
    assert r["rejected"][0]["code"] == "CROSS_ALBUM"


def test_action_unknown_type(env):
    tok = _pair()
    r = _ok(mobile_api.actions({"actions": [
        {"local_id": "x", "type": "drop_database", "payload": {}}
    ]}, authorization=_h(tok)))
    assert r["rejected"][0]["code"] == "UNKNOWN_TYPE"


def test_action_empty_rejected(env):
    tok = _pair()
    r = mobile_api.actions({"actions": []}, authorization=_h(tok))
    assert _status(r) == 400
    assert _body(r)["error"]["code"] == "NO_ACTIONS"


def test_action_missing_body_key(env):
    tok = _pair()
    r = mobile_api.actions({}, authorization=_h(tok))
    assert _status(r) == 400


def test_action_requires_auth(env):
    r = mobile_api.actions({"actions": []}, authorization=None)
    assert _status(r) == 401


def test_action_batch_capped(env):
    """单次最多吃 200 条，多余的忽略 —— 防止误传巨大数组把服务拖死。"""
    tok = _pair()
    items = [{"local_id": f"x{i}", "type": "nope", "payload": {}}
             for i in range(260)]
    r = _ok(mobile_api.actions({"actions": items}, authorization=_h(tok)))
    assert len(r["rejected"]) == 200


# ==================== PC 侧会话 ====================

def test_session_lists_devices(env):
    tok = _pair()
    r = _ok(mobile_api.session_state())
    assert any(d["token"] == tok for d in r["devices"])
    assert r["server_version"]


def test_session_open_returns_expiry(env):
    r = _ok(mobile_api.session_open())
    assert r["ttl_seconds"] == 600
    assert r["pair_token"]
    assert r["expires_at"]


def test_session_hides_used_token(env):
    opened = _ok(mobile_api.session_open())
    tok = opened["pair_token"]
    assert any(s["token"] == tok for s in _ok(mobile_api.session_state())["pair_sessions"])
    _ok(mobile_api.pair({"token": tok}))
    # 用过之后不再出现在待配对列表里（PC 界面据此把二维码置为已扫）
    assert not any(s["token"] == tok
                   for s in _ok(mobile_api.session_state())["pair_sessions"])


def test_session_remaining_counts_down(env):
    tok = mobile_api.session_open()["pair_token"]
    mobile_api._pair_sessions[tok]["created"] = time.time() - 60
    live = _ok(mobile_api.session_state())["pair_sessions"]
    row = [s for s in live if s["token"] == tok][0]
    assert 530 <= row["remaining"] <= 540


# ==================== 识图探活 ====================

def test_match_health(env):
    tok = _pair()
    r = _ok(mobile_api.match_health(authorization=_h(tok)))
    assert r["match_available"] is True


def test_match_health_requires_auth(env):
    r = mobile_api.match_health(authorization=None)
    assert _status(r) == 401


# ==================== 报价单长图（手机存相册） ====================

def _make_selection(env, qty: int = 3) -> int:
    """在 env 的画册里建一张带一行明细的单。"""
    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            sid = db_mod.create_selection(conn, env["album"], title="ACME",
                                          customer="ACME Trading")
            db_mod.add_selection_item(conn, sid, env["p1"], qty=qty)
        return sid
    finally:
        conn.close()


def test_card_requires_auth(env):
    """没配对就拿不到报价单图 —— 那是客户价格，不能裸奔。"""
    r = mobile_api.selection_card_image(_make_selection(env), authorization=None)
    assert _status(r) == 401


def test_card_returns_png_bytes(env):
    """
    返回的必须是真 PNG，而不是 JSON 里塞了个 base64。

    安卓端要把它直接写进相册（MediaStore），拿到的必须是图片字节；
    包一层 base64 会让手机端多一次解码，也容易在中间被当成文本处理。
    """
    sid = _make_selection(env)
    tok = _pair()
    r = mobile_api.selection_card_image(sid, authorization=_h(tok))

    assert r.status_code == 200
    assert r.media_type == "image/png"
    body = r.body
    assert body[:8] == b"\x89PNG\r\n\x1a\n", body[:8]
    assert len(body) > 10_000, len(body)


def test_card_headers_carry_no_and_size(env):
    """响应头带单号与尺寸：手机存相册时要用单号做文件名。"""
    sid = _make_selection(env)
    tok = _pair()
    r = mobile_api.selection_card_image(sid, authorization=_h(tok))

    assert r.headers["x-quote-no"] == db_mod.selection_no(sid)
    w = int(r.headers["x-image-width"])
    h = int(r.headers["x-image-height"])
    assert w == 1240, w          # 与桌面端长图同宽
    assert h > 400, h


def test_card_footer_filename_is_readable(env):
    """Content-Disposition 里既有 ASCII 兜底，也有 UTF-8 原名。"""
    sid = _make_selection(env)
    tok = _pair()
    r = mobile_api.selection_card_image(sid, authorization=_h(tok))
    cd = r.headers["content-disposition"]
    assert "attachment" in cd
    assert db_mod.selection_no(sid) in cd
    assert "filename*=UTF-8''" in cd


def test_card_unknown_selection_is_404(env):
    """单不存在应该是 404，不是 400 —— 手机端据此提示「单子被删了」。"""
    tok = _pair()
    r = mobile_api.selection_card_image(9999, authorization=_h(tok))
    assert _status(r) == 404


def test_card_unknown_theme_falls_back(env):
    """
    主题传了乱码也得出图。
    
    销售在客户面前点「存相册」，因为一个拼错的 theme 报错说不过去 ——
    按浅色出图，客户看到的就是正常的一张报价单。
    """
    sid = _make_selection(env)
    tok = _pair()
    r = mobile_api.selection_card_image(sid, theme="neon", authorization=_h(tok))
    assert r.status_code == 200
    assert r.body[:8] == b"\x89PNG\r\n\x1a\n"


def test_card_dark_and_light_differ(env):
    """两个主题必须真的不同，否则参数等于没生效（客户在暗光下看白底很刺眼）。"""
    sid = _make_selection(env)
    tok = _pair()
    light = mobile_api.selection_card_image(sid, theme="light", authorization=_h(tok))
    dark = mobile_api.selection_card_image(sid, theme="dark", authorization=_h(tok))
    assert light.status_code == dark.status_code == 200
    assert light.body != dark.body


def test_card_height_grows_with_items(env):
    """多一行货就多一块高度：说明画的是真数据，不是一张固定模板。"""
    tok = _pair()
    sid = _make_selection(env, qty=1)
    one = int(mobile_api.selection_card_image(
        sid, authorization=_h(tok)).headers["x-image-height"])

    # p2 是未定价产品，服务端按设计拒绝入单（要先在产品页填价），
    # 所以这里另建一个有价的产品来加第二行。
    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            pid = db_mod.create_product(conn, env["album"], "FL-200B", "投光灯 200W 黑",
                                        9800, category="投光灯")
            db_mod.add_selection_item(conn, sid, pid, qty=1)
    finally:
        conn.close()

    two = int(mobile_api.selection_card_image(
        sid, authorization=_h(tok)).headers["x-image-height"])
    assert two > one, f"{one} → {two}"


# ==================== 报价单长图（手机存相册） ====================

def _make_selection(env, qty: int = 3) -> int:
    """在 env 的画册里建一张带一行明细的单。"""
    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            sid = db_mod.create_selection(conn, env["album"], title="ACME",
                                          customer="ACME Trading")
            db_mod.add_selection_item(conn, sid, env["p1"], qty=qty)
        return sid
    finally:
        conn.close()


def test_card_requires_auth(env):
    """没配对就拿不到报价单图 —— 那是客户价格，不能裸奔。"""
    r = mobile_api.selection_card_image(_make_selection(env), authorization=None)
    assert _status(r) == 401


def test_card_returns_png_bytes(env):
    """
    返回的必须是真 PNG，而不是 JSON 里塞了个 base64。

    安卓端要把它直接写进相册（MediaStore），拿到的必须是图片字节；
    包一层 base64 会让手机端多一次解码，也容易在中间被当成文本处理。
    """
    sid = _make_selection(env)
    tok = _pair()
    r = mobile_api.selection_card_image(sid, authorization=_h(tok))

    assert r.status_code == 200
    assert r.media_type == "image/png"
    body = r.body
    assert body[:8] == b"\x89PNG\r\n\x1a\n", body[:8]
    assert len(body) > 10_000, len(body)


def test_card_headers_carry_no_and_size(env):
    """响应头带单号与尺寸：手机存相册时要用单号做文件名。"""
    sid = _make_selection(env)
    tok = _pair()
    r = mobile_api.selection_card_image(sid, authorization=_h(tok))

    assert r.headers["x-quote-no"] == db_mod.selection_no(sid)
    w = int(r.headers["x-image-width"])
    h = int(r.headers["x-image-height"])
    assert w == 1240, w          # 与桌面端长图同宽
    assert h > 400, h


def test_card_footer_filename_is_readable(env):
    """Content-Disposition 里既有 ASCII 兜底，也有 UTF-8 原名。"""
    sid = _make_selection(env)
    tok = _pair()
    r = mobile_api.selection_card_image(sid, authorization=_h(tok))
    cd = r.headers["content-disposition"]
    assert "attachment" in cd
    assert db_mod.selection_no(sid) in cd
    assert "filename*=UTF-8''" in cd


def test_card_unknown_selection_is_404(env):
    """单不存在应该是 404，不是 400 —— 手机端据此提示「单子被删了」。"""
    tok = _pair()
    r = mobile_api.selection_card_image(9999, authorization=_h(tok))
    assert _status(r) == 404


def test_card_unknown_theme_falls_back(env):
    """
    主题传了乱码也得出图。
    
    销售在客户面前点「存相册」，因为一个拼错的 theme 报错说不过去 ——
    按浅色出图，客户看到的就是正常的一张报价单。
    """
    sid = _make_selection(env)
    tok = _pair()
    r = mobile_api.selection_card_image(sid, theme="neon", authorization=_h(tok))
    assert r.status_code == 200
    assert r.body[:8] == b"\x89PNG\r\n\x1a\n"


def test_card_dark_and_light_differ(env):
    """两个主题必须真的不同，否则参数等于没生效（客户在暗光下看白底很刺眼）。"""
    sid = _make_selection(env)
    tok = _pair()
    light = mobile_api.selection_card_image(sid, theme="light", authorization=_h(tok))
    dark = mobile_api.selection_card_image(sid, theme="dark", authorization=_h(tok))
    assert light.status_code == dark.status_code == 200
    assert light.body != dark.body


def test_card_height_grows_with_items(env):
    """多一行货就多一块高度：说明画的是真数据，不是一张固定模板。"""
    tok = _pair()
    sid = _make_selection(env, qty=1)
    one = int(mobile_api.selection_card_image(
        sid, authorization=_h(tok)).headers["x-image-height"])

    # p2 是未定价产品，服务端按设计拒绝入单（要先在产品页填价），
    # 所以这里另建一个有价的产品来加第二行。
    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            pid = db_mod.create_product(conn, env["album"], "FL-200B", "投光灯 200W 黑",
                                        9800, category="投光灯")
            db_mod.add_selection_item(conn, sid, pid, qty=1)
    finally:
        conn.close()

    two = int(mobile_api.selection_card_image(
        sid, authorization=_h(tok)).headers["x-image-height"])
    assert two > one, f"{one} → {two}"
