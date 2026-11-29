"""
产品 → 型号 → 报价 的层级测试。

验证重点
--------
1. 同一产品下型号唯一，跨产品可以重名（各家的 H4 互不相干）
2. 改型号名/改报价/清空报价三种操作都能落库，且会置脏、递增画册版本号
3. 未定价口径随层级变化：有型号时看型号，只看产品价会漏掉「只填了一款」的产品
4. 打包数据里产品价取最低型号价，明细逐条带上（分享包不能只剩一个起价）
5. 删掉最后一个型号后，产品回到「按产品报价」，价格字段不丢
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, fx_api, pack as P


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "var.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx.json")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯", "CNY", 0)
        pid = db.create_product(conn, aid, "Y220", name="汽车大灯 Y220")
    conn.close()
    return {"album_id": aid, "product_id": pid}


def body(obj):
    if hasattr(obj, "body"):
        return json.loads(obj.body)
    return obj


def variants_of(product_id):
    conn = db.connect()
    try:
        return db.list_variants(conn, product_id)
    finally:
        conn.close()


# ---------------------------------------------------------------- 基本 CRUD

def test_add_variants_keeps_order_and_code(env):
    pid = env["product_id"]
    for code in ("H1", "H4", "H11", "H7", "9005", "9006"):
        body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code=code)))

    vs = variants_of(pid)
    assert [v["code"] for v in vs] == ["H1", "H4", "H11", "H7", "9005", "9006"]
    # 新加的型号默认未定价，不能默认成 0 —— 0 是一个真实报价
    assert all(v["price_base_cents"] is None for v in vs)
    assert all(v["dirty"] == 1 for v in vs)


def test_duplicate_code_in_same_product_rejected(env):
    pid = env["product_id"]
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))
    j = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))
    assert j["ok"] is False and j["error"]["code"] == "VARIANT_EXISTS"
    assert len(variants_of(pid)) == 1


def test_same_code_allowed_in_different_products(env):
    pid = env["product_id"]
    conn = db.connect()
    with db.transaction(conn):
        other = db.create_product(conn, env["album_id"], "Y221")
    conn.close()

    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))
    j = body(fx_api.variant_create(other, fx_api.VariantCreateIn(code="H4")))
    assert j["ok"] is True


def test_blank_code_rejected(env):
    j = body(fx_api.variant_create(env["product_id"],
                                   fx_api.VariantCreateIn(code="   ")))
    assert j["ok"] is False and j["error"]["code"] == "BAD_VARIANT_CODE"


def test_rename_variant(env):
    pid = env["product_id"]
    v = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))["variant"]

    j = body(fx_api.variant_update(v["id"], fx_api.VariantUpdateIn(code="H1S")))
    assert j["ok"] and j["variant"]["code"] == "H1S"
    assert [x["code"] for x in variants_of(pid)] == ["H1S"]


def test_rename_to_existing_code_rejected(env):
    pid = env["product_id"]
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))
    v2 = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))["variant"]

    j = body(fx_api.variant_update(v2["id"], fx_api.VariantUpdateIn(code="H1")))
    assert j["ok"] is False and j["error"]["code"] == "VARIANT_EXISTS"
    assert [x["code"] for x in variants_of(pid)] == ["H1", "H4"]


# ---------------------------------------------------------------- 报价

def test_set_and_clear_price(env):
    pid = env["product_id"]
    v = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))["variant"]

    j = body(fx_api.variant_update(
        v["id"], fx_api.VariantUpdateIn(price_base_cents=18800)))
    assert j["variant"]["price_base_cents"] == 18800

    # 清空要能真的写成 NULL：写成 0 会被当成「已定价 0 元」放过打包
    j = body(fx_api.variant_update(
        v["id"], fx_api.VariantUpdateIn(clear_price=True)))
    assert j["variant"]["price_base_cents"] is None


def test_empty_patch_rejected(env):
    pid = env["product_id"]
    v = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))["variant"]
    j = body(fx_api.variant_update(v["id"], fx_api.VariantUpdateIn()))
    assert j["ok"] is False and j["error"]["code"] == "NOTHING_TO_UPDATE"


def test_price_change_bumps_revision(env):
    pid = env["product_id"]
    v = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))["variant"]

    conn = db.connect()
    try:
        rev0 = conn.execute("SELECT revision FROM albums WHERE id=?",
                            (env["album_id"],)).fetchone()["revision"]
    finally:
        conn.close()

    body(fx_api.variant_update(
        v["id"], fx_api.VariantUpdateIn(price_base_cents=9900)))

    conn = db.connect()
    try:
        rev1 = conn.execute("SELECT revision FROM albums WHERE id=?",
                            (env["album_id"],)).fetchone()["revision"]
        row = conn.execute("SELECT dirty FROM products WHERE id=?",
                           (pid,)).fetchone()
    finally:
        conn.close()
    assert rev1 == rev0 + 1
    assert row["dirty"] == 1


# ---------------------------------------------------------------- 未定价口径

def test_unpriced_counts_partial_variants(env):
    """
    挂了 3 个型号、只填了 1 个价 —— 产品**不算**未定价（1.3.0 起）。

    旧版这里断言 1（按「每个型号都要有价」卡）。新口径问的是另一个问题：
    客户打开画册时，这款产品有没有一个能看到的金额？H1 有价，
    H4/H11 回落到产品级录入价 —— 有价，所以不是询价。
    真询价只发生在「所有型号都没价、且产品级也没价」时。
    """
    pid, aid = env["product_id"], env["album_id"]
    v1 = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))["variant"]
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H11")))
    body(fx_api.variant_update(
        v1["id"], fx_api.VariantUpdateIn(price_base_cents=18800)))

    conn = db.connect()
    try:
        assert db.unpriced_count(conn, aid) == 0
    finally:
        conn.close()


def test_all_variants_unpriced_without_product_price_is_inquiry(env):
    """型号全没价、产品级也没价 —— 这才是真询价，必须算未定价。"""
    pid, aid = env["product_id"], env["album_id"]
    for code in ("H1", "H4"):
        body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code=code)))

    conn = db.connect()
    try:
        assert db.unpriced_count(conn, aid) == 1
    finally:
        conn.close()


def test_all_variants_priced_is_clean(env):
    pid, aid = env["product_id"], env["album_id"]
    for code, cents in (("H1", 18800), ("H4", 19800)):
        v = body(fx_api.variant_create(
            pid, fx_api.VariantCreateIn(code=code)))["variant"]
        body(fx_api.variant_update(
            v["id"], fx_api.VariantUpdateIn(price_base_cents=cents)))

    conn = db.connect()
    try:
        assert db.unpriced_count(conn, aid) == 0
    finally:
        conn.close()


def test_product_without_variants_still_uses_product_price(env):
    """没有型号的产品行为不变：产品价为空就是未定价。"""
    conn = db.connect()
    try:
        assert db.unpriced_count(conn, env["album_id"]) == 1
    finally:
        conn.close()


def test_album_summary_unpriced_follows_variants(env):
    """
    画册汇总页的未定价数必须和 unpriced_count() 同一个口径。

    这两处是两段独立 SQL：只改一处的话，产品页说「全部有价」、
    列表页说「1 个未定价」，用户不知道该信哪个。
    """
    pid, aid = env["product_id"], env["album_id"]

    conn = db.connect()
    try:
        assert db.album_summary(conn, aid)["unpriced_count"] == 1
    finally:
        conn.close()

    # 挂两个型号且都定价 —— 产品级价格仍为空，但已经不该算未定价
    for code, cents in (("H1", 18800), ("H4", 19800)):
        v = body(fx_api.variant_create(
            pid, fx_api.VariantCreateIn(code=code)))["variant"]
        body(fx_api.variant_update(
            v["id"], fx_api.VariantUpdateIn(price_base_cents=cents)))

    conn = db.connect()
    try:
        assert db.unpriced_count(conn, aid) == 0
        assert db.album_summary(conn, aid)["unpriced_count"] == 0
        listed = [a for a in db.list_albums(conn) if a["id"] == aid][0]
        assert listed["unpriced_count"] == 0
    finally:
        conn.close()


# ---------------------------------------------------------------- 打包

def test_pack_uses_lowest_variant_and_lists_all(env):
    pid = env["product_id"]
    for code, cents in (("H4", 19800), ("H1", 18800), ("9005", 21800)):
        v = body(fx_api.variant_create(
            pid, fx_api.VariantCreateIn(code=code)))["variant"]
        body(fx_api.variant_update(
            v["id"], fx_api.VariantUpdateIn(price_base_cents=cents)))

    conn = db.connect()
    try:
        data = P.collect(conn, env["album_id"])
    finally:
        conn.close()

    item = data["products"][0]
    assert item["price_cents"] == 18800          # 起价 = 最低型号价
    assert [v["code"] for v in item["variants"]] == ["H4", "H1", "9005"]  # 按录入顺序
    assert {v["code"]: v["price_cents"] for v in item["variants"]} == {
        "H1": 18800, "H4": 19800, "9005": 21800}


def test_pack_falls_back_to_product_price_when_variant_missing(env):
    """
    H1 填了价、H4 没填，产品级也有价 → H4 回落到产品级录入价，不拦打包。

    1.3.0 语义变更：旧版断言 PACK_UNPRICED。回落到产品价而非拒绝，
    是因为「H4 和 H1 同价」远多于「H4 还没谈」；逼用户补价只会
    在库里留下一条假数字。回落要打 price_fallback 标记，
    让查看器能说「同价」而不是让客户以为每个型号都单独谈过。
    """
    pid = env["product_id"]
    # 先给产品级录入价：这正是「一个价管所有型号」的场景
    body(fx_api.product_update(pid, fx_api.ProductUpdateIn(price_base_cents=20000)))
    v = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))["variant"]
    body(fx_api.variant_update(
        v["id"], fx_api.VariantUpdateIn(price_base_cents=18800)))
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))

    conn = db.connect()
    try:
        data = P.collect(conn, env["album_id"])
    finally:
        conn.close()

    item = data["products"][0]
    by_code = {v["code"]: v for v in item["variants"]}
    assert by_code["H4"]["price_cents"] == 20000, "缺价型号应回落到产品级录入价"
    assert by_code["H4"]["price_fallback"] is True
    assert by_code["H1"]["price_fallback"] is False
    # 产品「起价」取最低有价型号（H1 = 18800），不因回落而抬高
    assert item["price_cents"] == 18800


def test_all_variants_unpriced_with_product_price_is_not_inquiry(env):
    """型号全没填价、产品级有价 → 不算询价，整个产品按录入价统一。"""
    pid = env["product_id"]
    body(fx_api.product_update(pid, fx_api.ProductUpdateIn(price_base_cents=20000)))
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))

    conn = db.connect()
    try:
        assert db.unpriced_count(conn, env["album_id"]) == 0
        data = P.collect(conn, env["album_id"])
    finally:
        conn.close()

    item = data["products"][0]
    assert item["inquiry"] is False
    assert item["price_cents"] == 20000


def test_pack_applies_album_rule_to_variants(env):
    """册级 +10% 要作用到型号价上，不能只作用在产品价。"""
    pid = env["product_id"]
    conn = db.connect()
    with db.transaction(conn):
        db.update_album(conn, env["album_id"], rule_percent=10)
    conn.close()

    v = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))["variant"]
    body(fx_api.variant_update(
        v["id"], fx_api.VariantUpdateIn(price_base_cents=10000)))

    conn = db.connect()
    try:
        data = P.collect(conn, env["album_id"])
    finally:
        conn.close()
    assert data["products"][0]["price_cents"] == 11000
    assert data["products"][0]["variants"][0]["price_cents"] == 11000


# ---------------------------------------------------------------- 删除

def test_delete_variant(env):
    pid = env["product_id"]
    v = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))["variant"]
    body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H4")))

    j = body(fx_api.variant_delete(v["id"]))
    assert j["ok"] and j["deleted"] == v["id"]
    assert [x["code"] for x in variants_of(pid)] == ["H4"]


def test_delete_last_variant_falls_back_to_product_price(env):
    """删掉最后一个型号后回到按产品报价，产品价不能被顺手抹掉。"""
    pid, aid = env["product_id"], env["album_id"]
    conn = db.connect()
    with db.transaction(conn):
        db.update_product_prices(conn, pid, price_base_cents=30000)
    conn.close()

    v = body(fx_api.variant_create(pid, fx_api.VariantCreateIn(code="H1")))["variant"]
    body(fx_api.variant_delete(v["id"]))

    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT price_base_cents FROM products WHERE id=?", (pid,)).fetchone()
        data = P.collect(conn, aid)
    finally:
        conn.close()
    assert row["price_base_cents"] == 30000
    assert data["products"][0]["price_cents"] == 30000
    assert data["products"][0]["variants"] == []


def test_delete_missing_variant_404(env):
    r = fx_api.variant_delete(999999)
    assert r.status_code == 404


def test_variant_of_missing_product_404(env):
    r = fx_api.variant_create(999999, fx_api.VariantCreateIn(code="H1"))
    assert r.status_code == 404
