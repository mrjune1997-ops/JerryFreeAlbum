"""
接口层测试：打包、产品改价、画册列表。

为什么直接调函数而不起 HTTP
--------------------------
这些路由函数本身就是普通的 Python 函数，业务逻辑全在里面。
用 TestClient 需要额外装 httpx，而它只能验证到「函数返回值被序列化成 JSON」
这一层，对我们要防的问题（脏标记漏更新、打包没校验、列表少算未定价）
没有任何额外帮助。直接调用能更精准地断言返回值与库内状态。

验证重点
--------
1. 未定价时打包必须被拦下，且留一条 blocked=1 的记录
2. 补齐价格后能打包，记录 blocked=0 且脏标记清零
3. 打包后再改价，状态回到 dirty
4. 空 PATCH 不能把画册弄脏（否则用户会莫名看到「有 1 项变更」）
5. 列表页的 totals 与逐本相加一致
6. 删库后重新调用接口能自愈（不报 no such table）
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db
from server import fx_api
from server import pack


@pytest.fixture
def env(tmp_path, monkeypatch):
    """
    把 db 的默认库指到临时目录。
    必须 patch 模块属性而不是传参：路由里写的是 db.connect()，
    没有暴露路径参数，patch 全局变量是唯一不改生产代码的做法。
    """
    dbp = tmp_path / "api.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    # 汇率快照也不存在，外币场景会走「无快照」的阻塞分支，符合预期
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx_latest.json")
    # 打包产物写到临时目录，别让测试往 data/packs 里堆一堆 90MB 的包
    monkeypatch.setattr(pack, "PACKS_DIR", tmp_path / "packs")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "测试画册", "CNY", 0)
    conn.close()
    return {"db": dbp, "album_id": aid}


def seed(album_id, prices):
    conn = db.connect()
    try:
        ids = []
        with db.transaction(conn):
            for i, p in enumerate(prices):
                cur = conn.execute(
                    "INSERT INTO products (album_id, sku, name, price_base_cents,"
                    " created_at, updated_at) VALUES (?, ?, ?, ?, 'x', 'x')",
                    (album_id, f"S{i}", f"产品{i}", p),
                )
                ids.append(int(cur.lastrowid))
        return ids
    finally:
        conn.close()


def status_of(album_id):
    conn = db.connect()
    try:
        return db.album_summary(conn, album_id)
    finally:
        conn.close()


# ---------------------------------------------------------------- 打包

def test_pack_with_unpriced_product_succeeds_and_marks_inquiry(env):
    """
    缺价不再拦打包，那款标成询价 —— 但状态与记录的语义必须都正确。

    1.3.0 语义变更：旧版这里是「409 + blocked 记录」。现在打包会成功，
    所以「为什么没打成功」这类记录不再产生；取而代之要验证两件事：
      1. 包真的出来了，且画册进入 packed 状态
      2. 那款缺价产品在产物里 price 为 null、inquiry 为 true
    """
    aid = env["album_id"]
    seed(aid, [32800, None])

    res = fx_api.album_pack(aid, fx_api.PackIn(broken_images=0))

    assert not isinstance(res, fx_api.JSONResponse), "缺价不该再拦下打包"
    assert res["ok"] is True
    assert res["pack"]["product_count"] == 2

    # 缺价那款必须仍以「询价」形态进包，不能被写成 0 元
    s = status_of(aid)
    assert s["pack_state"] == "packed"
    assert s["unpriced_count"] == 1

    # 与前端口径一致：precheck 把缺价列为警告而不是阻塞
    assert res["precheck"]["can_pack"] is True
    assert [w["type"] for w in res["precheck"]["warnings"]] == ["UNPRICED_AS_INQUIRY"]


def test_pack_succeeds_and_clears_dirty(env):
    aid = env["album_id"]
    seed(aid, [32800, 128800])
    assert status_of(aid)["pack_state"] == "never"

    res = fx_api.album_pack(aid, fx_api.PackIn())

    assert not isinstance(res, fx_api.JSONResponse)
    assert res["ok"] is True
    assert res["pack"]["product_count"] == 2
    # 体积由服务端 stat 真实产物得出，不接受前端上报
    assert res["pack"]["size_bytes"] > 0
    assert Path(res["pack"]["zip_name"]).suffix == ".zip" or res["pack"]["zip_name"].endswith(".zip")

    s = res["album"]
    assert s["pack_state"] == "packed"
    assert s["dirty_count"] == 0
    assert s["packed_revision"] == s["revision"]


def test_pack_then_edit_marks_dirty_again(env):
    aid = env["album_id"]
    pids = seed(aid, [32800])
    fx_api.album_pack(aid, fx_api.PackIn())
    assert status_of(aid)["pack_state"] == "packed"

    fx_api.product_update(pids[0], fx_api.ProductUpdateIn(price_base_cents=35800))

    s = status_of(aid)
    assert s["pack_state"] == "dirty"
    assert s["dirty_count"] == 1
    assert s["revision"] > s["packed_revision"]


def test_pack_history_records_each_build(env):
    """
    打两次，历史里就该有两条，新的在前。

    这里原来靠「先因缺价被拦一次、再成功一次」制造两条记录。
    1.3.0 起缺价不再拦，所以改用「打一次 → 改价 → 再打一次」——
    同样验证历史逐条追加、且 blocked 一律为 0。
    """
    aid = env["album_id"]
    pids = seed(aid, [32800])
    fx_api.album_pack(aid, fx_api.PackIn())
    fx_api.product_update(pids[0], fx_api.ProductUpdateIn(price_base_cents=1000))
    fx_api.album_pack(aid, fx_api.PackIn())

    res = fx_api.album_pack_history(aid)
    assert res["count"] == 2
    assert res["records"][0]["blocked"] == 0
    assert res["records"][1]["blocked"] == 0
    # blockers 必须已反序列化成列表，不能把原始 JSON 字符串丢给前端
    assert isinstance(res["records"][1]["blockers"], list)


def test_pack_unknown_album_404(env):
    res = fx_api.album_pack(9999, fx_api.PackIn())
    assert isinstance(res, fx_api.JSONResponse)
    assert res.status_code == 404
    assert json.loads(res.body)["error"]["code"] == "NO_ALBUM"


# ---------------------------------------------------------------- 改价

def test_empty_patch_is_rejected(env):
    aid = env["album_id"]
    pids = seed(aid, [1000])
    before = status_of(aid)

    res = fx_api.product_update(pids[0], fx_api.ProductUpdateIn())

    assert isinstance(res, fx_api.JSONResponse)
    assert res.status_code == 400
    assert json.loads(res.body)["error"]["code"] == "NOTHING_TO_UPDATE"
    # 关键：画册不能被一个空请求弄脏
    after = status_of(aid)
    assert after["dirty_count"] == before["dirty_count"]
    assert after["revision"] == before["revision"]


def test_patch_visibility_only(env):
    aid = env["album_id"]
    pids = seed(aid, [1000])
    res = fx_api.product_update(pids[0], fx_api.ProductUpdateIn(price_visible=False))
    assert res["ok"] is True
    assert res["album"]["dirty_count"] == 1

    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT price_visible FROM products WHERE id = ?", (pids[0],)
        ).fetchone()
    finally:
        conn.close()
    assert row["price_visible"] == 0


def test_clear_override_actually_clears(env):
    """
    覆盖价必须能被清空。这里最容易出的 bug 是：
    「不传覆盖价」和「把覆盖价清空」在 API 上长得一样，
    结果覆盖价一旦设上就再也删不掉。
    """
    aid = env["album_id"]
    pids = seed(aid, [1000])

    fx_api.product_update(pids[0], fx_api.ProductUpdateIn(price_override_cents=5000))
    conn = db.connect()
    try:
        got = conn.execute(
            "SELECT price_override_cents FROM products WHERE id = ?", (pids[0],)
        ).fetchone()["price_override_cents"]
    finally:
        conn.close()
    assert got == 5000

    fx_api.product_update(pids[0], fx_api.ProductUpdateIn(clear_override=True))

    conn = db.connect()
    try:
        got = conn.execute(
            "SELECT price_override_cents FROM products WHERE id = ?", (pids[0],)
        ).fetchone()["price_override_cents"]
    finally:
        conn.close()
    assert got is None


def test_patch_unknown_product_404(env):
    res = fx_api.product_update(9999, fx_api.ProductUpdateIn(price_visible=True))
    assert isinstance(res, fx_api.JSONResponse)
    assert res.status_code == 404


def test_clear_base_makes_product_unpriced(env):
    """
    把录入价清空 = 这个产品还没定价，库里必须是 NULL。

    这里最容易犯的错是把清空写成 0：0 元也是「一个价格」，
    打包校验会放过它，最后发出一个 0 元报价的画册。
    """
    aid = env["album_id"]
    pids = seed(aid, [32800])

    res = fx_api.product_update(pids[0], fx_api.ProductUpdateIn(clear_base=True))
    assert res["ok"] is True

    conn = db.connect()
    try:
        got = conn.execute(
            "SELECT price_base_cents FROM products WHERE id = ?", (pids[0],)
        ).fetchone()["price_base_cents"]
        summ = db.album_summary(conn, aid)
    finally:
        conn.close()

    assert got is None, "清空价格必须写 NULL，不能写 0"
    assert summ["unpriced_count"] == 1


def test_clear_base_then_pack_still_succeeds_as_inquiry(env):
    """
    清空录入价后，包照样出得来，但那款会标成「询价」。

    1.3.0 之前这里断言 409 被拦。改成放行不是放松校验，是纠正一条
    不成立的业务前提：B2B 询盘里整册只有几款谈定价是常态，逼用户
    先给没谈的款填个假价才能出包，最后发出去的是假报价。
    真正的硬阻塞只剩「图文件丢失」（见 test_gaps 的同口径用例）。
    """
    aid = env["album_id"]
    pids = seed(aid, [1000, 2000])

    fx_api.product_update(pids[1], fx_api.ProductUpdateIn(clear_base=True))
    res = fx_api.album_pack(aid, fx_api.PackIn())

    assert not isinstance(res, fx_api.JSONResponse), "缺价不应再拦下打包"
    pre = res["precheck"]
    assert pre["can_pack"] is True
    assert [w["type"] for w in pre["warnings"]] == ["UNPRICED_AS_INQUIRY"]

    # 库里仍然必须是 NULL —— 放行打包不等于把「没价」写成 0
    conn = db.connect()
    try:
        got = conn.execute(
            "SELECT price_base_cents FROM products WHERE id = ?", (pids[1],)
        ).fetchone()["price_base_cents"]
    finally:
        conn.close()
    assert got is None


def test_clear_base_conflicts_with_value(env):
    """
    同时设值和清空是调用方搞混了。
    不能猜「以哪个为准」—— 猜错的后果是用户刚填的价被静默抹掉。
    """
    aid = env["album_id"]
    pids = seed(aid, [1000])

    res = fx_api.product_update(
        pids[0], fx_api.ProductUpdateIn(price_base_cents=5000, clear_base=True))
    assert isinstance(res, fx_api.JSONResponse)
    assert res.status_code == 400
    assert json.loads(res.body)["error"]["code"] == "CONFLICTING_BASE"

    conn = db.connect()
    try:
        got = conn.execute(
            "SELECT price_base_cents FROM products WHERE id = ?", (pids[0],)
        ).fetchone()["price_base_cents"]
    finally:
        conn.close()
    assert got == 1000, "报错时不能改动任何数据"


# ---------------------------------------------------------------- 列表

def test_list_totals_match_rows(tmp_path, monkeypatch):
    dbp = tmp_path / "l.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx_latest.json")

    conn = db.connect(dbp)
    with db.transaction(conn):
        a1 = db.create_album(conn, "甲", "CNY", 0)
        a2 = db.create_album(conn, "乙", "USD", 5)
        for aid, prices in ((a1, [100, 200, None]), (a2, [None, None])):
            for i, p in enumerate(prices):
                conn.execute(
                    "INSERT INTO products (album_id, sku, name, price_base_cents,"
                    " created_at, updated_at) VALUES (?, ?, ?, ?, 'x', 'x')",
                    (aid, f"S{i}", "", p),
                )
    conn.close()

    res = fx_api.album_list()

    assert res["ok"] is True
    t = res["totals"]
    assert t["albums"] == 2
    assert t["products"] == 5
    assert t["unpriced"] == 3
    # totals 必须等于逐本相加，否则侧栏和列表页会显示两个不同的数
    assert t["products"] == sum(a["product_count"] for a in res["albums"])
    assert t["unpriced"] == sum(a["unpriced_count"] for a in res["albums"])
    assert t["dirty"] == sum(a["dirty_count"] for a in res["albums"])


def test_empty_album_summary_has_zero_unpriced(tmp_path, monkeypatch):
    """
    空画册的 unpriced_count 必须是 0。
    LEFT JOIN 下空行会让 price_base_cents IS NULL 成立，
    早期这里返回过 1，前端就平白多一条「1 个未定价」。
    """
    dbp = tmp_path / "e.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "空册", "CNY", 0)
    s = db.album_summary(conn, aid)
    conn.close()

    assert s["product_count"] == 0
    assert s["unpriced_count"] == 0
    assert s["dirty_count"] == 0
    assert s["pack_state"] == "never"


def test_cny_album_packs_without_any_rate_snapshot(env):
    """
    纯人民币画册在从未同步过汇率时也必须能打包。

    这是一个真实踩过的坑：早期 precheck 无条件要求存在汇率快照，
    结果默认币种（CNY）的画册第一次打包就永久卡死，
    而人民币定价根本不需要汇率。用户只会看到「1 项问题」却怎么都修不好。
    """
    aid = env["album_id"]
    seed(aid, [32800, 128800])

    # 确保真的没有快照
    assert not fx_api.LATEST_JSON.exists()

    res = fx_api.album_pack(aid, fx_api.PackIn())

    assert not isinstance(res, fx_api.JSONResponse), \
        json.loads(res.body) if hasattr(res, "body") else res
    assert res["ok"] is True
    assert res["precheck"]["blockers"] == []


def test_foreign_album_still_blocked_without_snapshot(tmp_path, monkeypatch):
    """外币画册缺快照仍然必须拦下——不能因为修上面那个 bug 就放松了。"""
    dbp = tmp_path / "u.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx_latest.json")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "美元册", "USD", 0)
        conn.execute(
            "INSERT INTO products (album_id, sku, name, price_base_cents,"
            " created_at, updated_at) VALUES (?, 'X', '', 1000, 'x', 'x')",
            (aid,),
        )
    conn.close()

    res = fx_api.album_pack(aid, fx_api.PackIn())

    assert isinstance(res, fx_api.JSONResponse)
    assert res.status_code == 409
    body = json.loads(res.body)
    types = [b["type"] for b in body["precheck"]["blockers"]]
    assert "MISSING_RATE" in types


# ---------------------------------------------------------------- 自愈

def test_endpoints_survive_db_deletion(env):
    """
    运行中把库删掉，接口不能 500。
    connect() 里建表就是为了应对「用户手动删了 data 目录」这种真实场景。
    """
    env["db"].unlink()
    res = fx_api.album_list()
    assert res["ok"] is True
    assert res["albums"] == []
