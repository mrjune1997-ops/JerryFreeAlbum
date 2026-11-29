"""
批量导入编排的测试。

为什么必须有这一层测试
----------------------
导入是唯一「用户看不见内部」的操作：他拖进一堆文件夹，几秒后结果就出来了。
错了不会报错，只会静静地变成「产品少了一个」「图挂错了产品」「品类一片空白」，
用户要等到发画册给客户才发现。

这里重点盯三件会静默出错的事：
  1. 预览说「新建 2 个」，真导入却建出 3 个 —— 两个函数必须走同一套判定
  2. 同一型号两种写法（FL-200 / FL200）建出两个产品 —— 客户看到重复条目
  3. 品类拆错或没落库 —— 界面上一排空标签，看着像功能没做

图片用 PIL 现场造，不依赖外部素材。
"""

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image

from server import db, images
from server.image_import import import_files, plan


# ---------------------------------------------------------------- 造环境

def jpeg(w=600, h=400, color=(200, 90, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=88)
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "imp.db"
    db.init_db(dbp)
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(images, "IMAGES_DIR", tmp_path / "images")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "导入册", "CNY", 0.0,
                              now="2026-01-01T00:00:00")
        # 库里已经有一个，用来验证「归入已有」这条路
        db.create_product(conn, aid, "FL-200", "LED投光灯FL-200",
                          category="LED投光灯", now="2026-01-01T00:00:00")
    return {"conn": conn, "album_id": aid, "root": tmp_path / "images"}


def q(conn, sql, args=()):
    return conn.execute(sql, args).fetchall()


def products(conn, aid):
    rows = q(conn, "SELECT id, sku, name, category FROM products"
                   " WHERE album_id=? ORDER BY sort_order, id", (aid,))
    return {r["sku"]: dict(r) for r in rows}


# 一批真实命名的文件：2 个新文件夹 + 1 个已有型号 + 2 张认不出的
BATCH = [
    ("LED投光灯FL-300/01.jpg", (1, 1, 1)),
    ("LED投光灯FL-300/02.jpg", (2, 2, 2)),
    ("工矿灯GK-80/正面.jpg", (3, 3, 3)),
    ("FL-200/03.jpg", (4, 4, 4)),
    ("封面.jpg", (5, 5, 5)),
    ("杂图/随手拍.jpg", (6, 6, 6)),
]


def files(batch):
    return [(p, jpeg(600, 400, c)) for p, c in batch]


# ---------------------------------------------------------------- 预览

def test_plan_counts_match_what_import_does(env):
    """
    预览和真导入必须给出同一个结论。

    这是最容易被改坏的一处：有人给 resolve() 加个分支，预览走新逻辑、
    import_files 忘了同步，用户看到「新建 2 个」实际建出 3 个，
    第一反应是「这软件算错了」，而不是「我的文件夹命名有问题」。
    """
    conn, aid = env["conn"], env["album_id"]
    paths = [p for p, _ in BATCH]

    pl = plan(conn, aid, paths)
    res = import_files(conn, aid, files(BATCH))

    assert pl["total"] == len(BATCH)
    assert pl["new_count"] == 2, "FL-300 与 GK-80 两个新文件夹"
    assert pl["link"] == 1, "FL-200/03.jpg 归入库里已有的产品"
    assert pl["claim"] == 2, "封面.jpg 与 杂图/随手拍.jpg 认不出型号"

    assert len(res["created"]) == pl["new_count"]
    assert res["matched"] == pl["link"] + pl["new"]
    assert res["unmatched"] == pl["claim"]


def test_plan_is_read_only(env):
    """预览不能顺手建产品 —— 用户点取消后库里凭空多两个空产品。"""
    conn, aid = env["conn"], env["album_id"]

    plan(conn, aid, [p for p, _ in BATCH])

    assert len(products(conn, aid)) == 1
    assert q(conn, "SELECT COUNT(*) AS n FROM images")[0]["n"] == 0


def test_plan_allow_new_off(env):
    """
    关掉「按文件夹新建产品」后，所有新文件夹都变成待认领。

    这个开关的用处是：用户只想补图，不想让软件自作主张建一堆产品。
    关掉后预览必须诚实地说「0 个新建」，否则他会以为开关没生效。
    """
    conn, aid = env["conn"], env["album_id"]
    paths = [p for p, _ in BATCH]

    pl = plan(conn, aid, paths, allow_new=False)

    assert pl["new_count"] == 0
    assert pl["new"] == 0
    assert pl["link"] == 1
    assert pl["claim"] == len(BATCH) - 1


def test_plan_counts_products_not_images(env):
    """
    「新建产品」是产品个数，不是图片张数。

    FL-300 有 3 张图但只建 1 个产品。显示 3 会让人以为要建 3 个产品，
    白白不敢点导入。
    """
    conn, aid = env["conn"], env["album_id"]
    pl = plan(conn, aid, ["LED投光灯FL-300/01.jpg", "LED投光灯FL-300/02.jpg",
                          "LED投光灯FL-300/03.jpg"])

    assert pl["new"] == 3, "三张图都会归到这个新产品"
    assert pl["new_count"] == 1, "但只建一个产品"


def test_plan_sorts_claim_first(env):
    """待认领的文件夹排最前 —— 它是唯一需要人动手的那类。"""
    conn, aid = env["conn"], env["album_id"]
    pl = plan(conn, aid, [p for p, _ in BATCH])

    actions = [f["action"] for f in pl["folders"]]
    assert actions[0] == "claim"
    assert actions == sorted(actions, key=lambda a: {"claim": 0, "new": 1,
                                                     "link": 2}[a])


# ---------------------------------------------------------------- 品类

def test_category_split_from_folder_name(env):
    """
    「LED投光灯FL-300」拆成品类「LED投光灯」+ 型号「FL-300」。

    产品名仍用整个文件夹名（人看着顺眼），品类单独存一栏。
    """
    conn, aid = env["conn"], env["album_id"]
    import_files(conn, aid, files(BATCH[:2]))

    p = products(conn, aid)["FL-300"]
    assert p["category"] == "LED投光灯"
    assert p["name"] == "LED投光灯FL-300", "产品名保留完整文件夹名"


def test_category_empty_when_folder_is_pure_sku(env):
    """
    文件夹就叫 FL-300 时品类留空，不硬编一个假分类。

    猜错的品类会在界面上显示成一个不存在的分类，比留空更糟。
    """
    conn, aid = env["conn"], env["album_id"]
    import_files(conn, aid, [("FL-300/01.jpg", jpeg(600, 400))])

    p = products(conn, aid)["FL-300"]
    assert p["category"] == ""


def test_category_visible_in_plan(env):
    """预览也要带品类 —— 用户在上传前就该看到「这批图会归到哪个品类」。"""
    conn, aid = env["conn"], env["album_id"]
    pl = plan(conn, aid, [p for p, _ in BATCH])

    by_sku = {x["sku"]: x for x in pl["new_products"]}
    assert by_sku["FL-300"]["category"] == "LED投光灯"
    assert by_sku["GK-80"]["category"] == "工矿灯"

    folder_row = {f["folder"]: f for f in pl["folders"]}["LED投光灯FL-300"]
    assert folder_row["category"] == "LED投光灯"


def test_category_of_existing_product_shown_in_plan(env):
    """
    归入已有产品时也要显示品类，否则预览里新文件夹有品类、老文件夹空白，
    看着像坏了。
    """
    conn, aid = env["conn"], env["album_id"]
    pl = plan(conn, aid, ["FL-200/03.jpg"])

    assert pl["link"] == 1
    row = {f["folder"]: f for f in pl["folders"]}["FL-200"]
    assert row["category"] == "LED投光灯"


# ---------------------------------------------------------------- 归并

def test_two_spellings_of_same_sku_merge(env):
    """
    'FL-900/' 与 'FL900/' 是同一个型号，只能建一个产品。

    建两个的话客户在画册里看到两条一样的灯，只会认为报价做重了。
    两个文件夹的图都要挂到同一个产品上。
    """
    conn, aid = env["conn"], env["album_id"]
    res = import_files(conn, aid, [
        ("LED投光灯FL-900/01.jpg", jpeg(600, 400, (1, 1, 1))),
        ("FL900/02.jpg", jpeg(600, 400, (2, 2, 2))),
    ])

    ps = products(conn, aid)
    assert list(ps.keys()).count("FL-900") == 1
    assert "FL900" not in ps, "第二种写法要跟着归一，不能自成一个产品"
    assert len(res["created"]) == 1

    pid = ps["FL-900"]["id"]
    n = q(conn, "SELECT COUNT(*) AS n FROM images WHERE product_id=?",
          (pid,))[0]["n"]
    assert n == 2, "两个文件夹的图都该归到这个产品，不能有一个掉进待认领"


def test_folder_beats_filename(env):
    """
    文件夹名里的型号优先于文件名。

    'LED投光灯GK-80/FL-200_正面.jpg' 这种（图是从别的目录搬过来的）
    应该归 GK-80，而不是按文件名归 FL-200。
    """
    conn, aid = env["conn"], env["album_id"]
    res = import_files(conn, aid, [
        ("工矿灯GK-80/FL-200_正面.jpg", jpeg(600, 400)),
    ])

    ps = products(conn, aid)
    item = res["items"][0]
    assert item["matched_by"] == "folder"
    assert item["sku"] == "GK-80"
    assert item["product_id"] == ps["GK-80"]["id"]


def test_filename_fallback_in_root(env):
    """根目录下的 'FL-200 正面.jpg' 没有文件夹可用，靠文件名归位。"""
    conn, aid = env["conn"], env["album_id"]
    res = import_files(conn, aid, [("FL-200 正面.jpg", jpeg(600, 400))])

    ps = products(conn, aid)
    item = res["items"][0]
    assert item["matched_by"] == "file"
    assert item["product_id"] == ps["FL-200"]["id"]


def test_numeric_folder_skipped(env):
    """
    '01/' 这种纯数字目录是导出工具建的临时层级，不能当型号。

    往上一层找：'LED投光灯FL-700/01/02.jpg' 要归 FL-700。
    """
    conn, aid = env["conn"], env["album_id"]
    res = import_files(conn, aid, [
        ("LED投光灯FL-700/01/02.jpg", jpeg(600, 400)),
    ])

    assert "01" not in products(conn, aid)
    assert res["items"][0]["sku"] == "FL-700"


# ---------------------------------------------------------------- 入库

def test_import_creates_products_in_natural_order(env):
    """同样的文件夹拖两次，建出来的产品顺序必须一样（否则每次导入画册顺序都跳）。"""
    conn, aid = env["conn"], env["album_id"]

    def order():
        rows = q(conn, "SELECT sku FROM products WHERE album_id=?"
                       " ORDER BY sort_order, id", (aid,))
        return [r["sku"] for r in rows]

    import_files(conn, aid, files(BATCH))
    first = order()

    with db.transaction(conn):
        conn.execute("DELETE FROM products WHERE album_id=? AND sku!=?",
                     (aid, "FL-200"))
    import_files(conn, aid, files(BATCH))

    assert order() == first


def test_import_marks_dirty_and_bumps_once(env):
    """一次导入建 2 个产品 + 归 1 张，版本号只该 +1。"""
    conn, aid = env["conn"], env["album_id"]
    before = q(conn, "SELECT revision FROM albums WHERE id=?", (aid,))[0]["revision"]

    import_files(conn, aid, files(BATCH))
    after = q(conn, "SELECT revision FROM albums WHERE id=?", (aid,))[0]["revision"]

    assert after == before + 1
    for r in q(conn, "SELECT dirty FROM products WHERE album_id=?", (aid,)):
        assert r["dirty"] in (0, 1)


def test_reimport_all_duplicate(env):
    """同一批拖第二次：一张不新增，全部记为重复。"""
    conn, aid = env["conn"], env["album_id"]
    import_files(conn, aid, files(BATCH))
    second = import_files(conn, aid, files(BATCH))

    assert second["added"] == 0
    assert second["duplicates"] == len(BATCH)
    assert second["created"] == []


def test_import_sorts_images_by_filename(env):
    """'10' 排在 '2' 后面，按数字而不是字符串 —— 客户翻画册时看的就是这个序。"""
    conn, aid = env["conn"], env["album_id"]
    import_files(conn, aid, [
        ("LED投光灯FL-300/10.jpg", jpeg(600, 400, (1, 1, 1))),
        ("LED投光灯FL-300/2.jpg", jpeg(600, 400, (2, 2, 2))),
        ("LED投光灯FL-300/1.jpg", jpeg(600, 400, (3, 3, 3))),
    ])

    pid = products(conn, aid)["FL-300"]["id"]
    rows = q(conn, "SELECT filename FROM images WHERE product_id=?"
                   " ORDER BY sort_order", (pid,))
    assert [r["filename"] for r in rows] == ["1.jpg", "2.jpg", "10.jpg"]


def test_unclaimed_images_persisted(env):
    """认不出的图留在库里等认领，不丢。"""
    conn, aid = env["conn"], env["album_id"]
    res = import_files(conn, aid, [("封面.jpg", jpeg(600, 400))])

    assert res["items"][0]["product_id"] is None
    assert q(conn, "SELECT COUNT(*) AS n FROM images WHERE product_id IS NULL"
            )[0]["n"] == 1


def test_bad_file_does_not_kill_batch(env):
    """一张坏图只该拒绝它自己，其余照常入库。"""
    conn, aid = env["conn"], env["album_id"]
    res = import_files(conn, aid, [
        ("LED投光灯FL-300/01.jpg", jpeg(600, 400)),
        ("LED投光灯FL-300/02.jpg", b"\xff\xd8\xff\xe0garbage"),
        ("LED投光灯FL-300/03.jpg", jpeg(600, 401)),
    ])

    assert res["added"] == 2
    assert res["rejected_count"] == 1
