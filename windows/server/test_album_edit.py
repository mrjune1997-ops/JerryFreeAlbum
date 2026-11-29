"""
画册编辑相关接口的测试：绑定文件夹、改画册设置、连续新增产品、
改产品文字信息、单张图片上传。

直接调路由函数而不是起 HTTP —— 与 test_api.py / test_images_api.py 同一套做法：
要断言的是「库里到底变成了什么样」，不是状态码。

验证重点
--------
1. 建册能带文件夹，列表与汇总都回得来（前端卡片要显示它）
2. 改画册三个字段互不干扰；空 PATCH 必须报错而不是静默 200
3. 连续新增产品自动取号 NEW001/002/003，不会撞号
4. 手填型号重复时要明确拒绝，不能悄悄建成两个同型号
5. 改产品文字信息会置脏并递增版本号（否则打包状态是错的）
6. 单张上传挂到指定产品；同一张图重复上传只留一条记录
"""

import asyncio
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image
from starlette.datastructures import UploadFile

from server import db, fx_api, images


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "edit.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(fx_api, "LATEST_JSON", tmp_path / "fx_latest.json")
    monkeypatch.setattr(images, "IMAGES_DIR", tmp_path / "images")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "户外照明", "CNY", 15,
                              folder_path=r"D:\画册\2027 户外")
    conn.close()
    return {"db": dbp, "album_id": aid}


def jpeg(w=600, h=400, color=(210, 80, 50)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=88)
    return buf.getvalue()


def up(name, data):
    return UploadFile(file=io.BytesIO(data), filename=name, size=len(data))


def single(album_id, data, product_id=None, name="01.jpg"):
    return asyncio.run(
        fx_api.album_image_upload_single(album_id, up(name, data), product_id)
    )


def body(obj):
    """JSONResponse 的载荷；普通 dict 原样返回。"""
    if hasattr(obj, "body"):
        import json
        return json.loads(obj.body)
    return obj


# ---------------------------------------------------------------- 画册

def test_album_keeps_folder_on_create(env):
    j = body(fx_api.album_list())
    a = [x for x in j["albums"] if x["id"] == env["album_id"]][0]
    assert a["folder_path"] == r"D:\画册\2027 户外"

    one = body(fx_api.album_get(env["album_id"]))
    assert one["album"]["folder_path"] == r"D:\画册\2027 户外"


def test_album_update_fields_independent(env):
    aid = env["album_id"]

    j = body(fx_api.album_update(aid, fx_api.AlbumUpdateIn(name="2027 新册")))
    assert j["ok"] and j["album"]["name"] == "2027 新册"
    # 没传的字段不能被顺手清掉
    assert j["album"]["folder_path"] == r"D:\画册\2027 户外"
    assert j["album"]["rule_percent"] == 15

    j = body(fx_api.album_update(aid, fx_api.AlbumUpdateIn(folder_path="")))
    assert j["album"]["folder_path"] == ""      # 空串 = 解绑，不是「不改」
    assert j["album"]["name"] == "2027 新册"

    j = body(fx_api.album_update(aid, fx_api.AlbumUpdateIn(rule_percent=0)))
    assert j["album"]["rule_percent"] == 0


def test_album_update_empty_patch_rejected(env):
    j = body(fx_api.album_update(env["album_id"], fx_api.AlbumUpdateIn()))
    assert j["ok"] is False and j["error"]["code"] == "NOTHING_TO_UPDATE"


def test_album_update_missing_album_404(env):
    r = fx_api.album_update(99999, fx_api.AlbumUpdateIn(name="x"))
    assert r.status_code == 404


# ---------------------------------------------------------------- 产品

def test_quick_add_numbers_sku_in_sequence(env):
    aid = env["album_id"]
    skus = []
    for _ in range(3):
        j = body(fx_api.product_create(aid, fx_api.ProductCreateIn()))
        assert j["ok"]
        skus.append(j["product"]["sku"])
    assert skus == ["NEW001", "NEW002", "NEW003"]

    # 名字留空时用型号兜底，列表里不能出现空标题
    assert j["product"]["name"] == "NEW003"
    assert j["album"]["product_count"] == 3
    assert j["album"]["pack_state"] == "never"


def test_quick_add_bumps_revision(env):
    aid = env["album_id"]
    before = body(fx_api.album_get(aid))["album"]["revision"]
    body(fx_api.product_create(aid, fx_api.ProductCreateIn(name="投光灯")))
    after = body(fx_api.album_get(aid))["album"]["revision"]
    assert after == before + 1


def test_duplicate_sku_rejected(env):
    aid = env["album_id"]
    body(fx_api.product_create(aid, fx_api.ProductCreateIn(sku="FL-200")))
    j = body(fx_api.product_create(aid, fx_api.ProductCreateIn(sku="FL-200")))
    assert j["ok"] is False and j["error"]["code"] == "SKU_EXISTS"


def test_duplicate_sku_rejected_on_rename(env):
    aid = env["album_id"]
    p1 = body(fx_api.product_create(aid, fx_api.ProductCreateIn(sku="A-1")))["product"]
    p2 = body(fx_api.product_create(aid, fx_api.ProductCreateIn(sku="A-2")))["product"]
    j = body(fx_api.product_update_info(
        p2["id"], fx_api.ProductInfoIn(sku="A-1")))
    assert j["ok"] is False and j["error"]["code"] == "SKU_EXISTS"
    # 失败不能把原来那行改坏
    assert body(fx_api.product_get(p2["id"]))["product"]["sku"] == "A-2"
    assert p1["sku"] == "A-1"


def test_update_product_info_marks_dirty_and_bumps(env):
    aid = env["album_id"]
    p = body(fx_api.product_create(aid, fx_api.ProductCreateIn()))["product"]

    conn = db.connect()
    with db.transaction(conn):
        db.mark_packed(conn, aid, 1)
    conn.close()
    assert body(fx_api.album_get(aid))["album"]["pack_state"] == "packed"

    rev0 = body(fx_api.album_get(aid))["album"]["revision"]
    j = body(fx_api.product_update_info(
        p["id"], fx_api.ProductInfoIn(name="LED 投光灯 FL-200", category="LED投光灯")))
    assert j["ok"]
    assert j["product"]["name"] == "LED 投光灯 FL-200"
    assert j["product"]["category"] == "LED投光灯"
    assert j["product"]["dirty"] == 1
    assert j["album"]["revision"] == rev0 + 1
    # 改过之后不能再显示「已打包」，否则用户会发出过期画册
    assert j["album"]["pack_state"] == "dirty"


def test_update_product_info_empty_patch_rejected(env):
    aid = env["album_id"]
    p = body(fx_api.product_create(aid, fx_api.ProductCreateIn()))["product"]
    j = body(fx_api.product_update_info(p["id"], fx_api.ProductInfoIn()))
    assert j["ok"] is False and j["error"]["code"] == "NOTHING_TO_UPDATE"


def test_blank_sku_rejected(env):
    aid = env["album_id"]
    p = body(fx_api.product_create(aid, fx_api.ProductCreateIn()))["product"]
    j = body(fx_api.product_update_info(p["id"], fx_api.ProductInfoIn(sku="   ")))
    assert j["ok"] is False and j["error"]["code"] == "BAD_SKU"


# ---------------------------------------------------------------- 单图上传

def test_single_upload_attaches_to_product(env):
    aid = env["album_id"]
    p = body(fx_api.product_create(aid, fx_api.ProductCreateIn(sku="FL-200")))["product"]

    j = single(aid, jpeg(), p["id"])
    assert j["ok"] and j["duplicate"] is False
    assert j["product_id"] == p["id"] and j["image_id"]

    conn = db.connect()
    try:
        rows = db.list_images(conn, aid, product_id=p["id"])
        unclaimed = db.list_images(conn, aid, unclaimed=True)
    finally:
        conn.close()
    assert len(rows) == 1 and rows[0]["id"] == j["image_id"]
    assert unclaimed == []


def test_single_upload_without_product_goes_unclaimed(env):
    aid = env["album_id"]
    j = single(aid, jpeg(color=(10, 120, 200)))
    assert j["ok"] and j["product_id"] is None

    conn = db.connect()
    try:
        assert len(db.list_images(conn, aid, unclaimed=True)) == 1
    finally:
        conn.close()


def test_same_image_twice_is_one_row(env):
    aid = env["album_id"]
    p = body(fx_api.product_create(aid, fx_api.ProductCreateIn(sku="GK-80")))["product"]
    data = jpeg()

    first = single(aid, data, p["id"])
    second = single(aid, data, p["id"])
    assert first["duplicate"] is False
    assert second["duplicate"] is True

    conn = db.connect()
    try:
        assert len(db.list_images(conn, aid, product_id=p["id"])) == 1
    finally:
        conn.close()


def test_single_upload_bumps_revision(env):
    aid = env["album_id"]
    p = body(fx_api.product_create(aid, fx_api.ProductCreateIn(sku="SL-60")))["product"]
    rev0 = body(fx_api.album_get(aid))["album"]["revision"]
    single(aid, jpeg(), p["id"])
    assert body(fx_api.album_get(aid))["album"]["revision"] == rev0 + 1


def test_single_upload_foreign_product_rejected(env):
    """把图挂到别的画册的产品上必须拒绝 —— 否则一本册的图会出现在另一本里。"""
    aid = env["album_id"]
    conn = db.connect()
    with db.transaction(conn):
        other = db.create_album(conn, "别的册", "CNY", 0)
        foreign = db.create_product(conn, other, "X-1")
    conn.close()

    j = body(single(aid, jpeg(), foreign))
    assert j["ok"] is False and j["error"]["code"] == "NO_PRODUCT"


def test_single_upload_empty_file_rejected(env):
    aid = env["album_id"]
    r = single(aid, b"")
    assert r.status_code == 400
    assert body(r)["error"]["code"] == "EMPTY_FILE"


def test_single_upload_bad_image_keeps_album_clean(env):
    aid = env["album_id"]
    p = body(fx_api.product_create(aid, fx_api.ProductCreateIn(sku="ZZ-1")))["product"]
    rev0 = body(fx_api.album_get(aid))["album"]["revision"]

    r = single(aid, b"not an image at all", p["id"])
    assert r.status_code == 400

    conn = db.connect()
    try:
        assert db.list_images(conn, aid, product_id=p["id"]) == []
    finally:
        conn.close()
    # 失败的写入不该让版本号前进
    assert body(fx_api.album_get(aid))["album"]["revision"] == rev0
