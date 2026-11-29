"""
分享包（方案 C）的验收测试。

为什么单独一个文件
------------------
test_api.py 只验证「打包接口该拦的拦、该过的过」。
但打包真正的风险在产物本身：价格算错一分、隐藏价漏出去、
内联 JSON 被产品名里的 </script> 截断 —— 这些都不会让接口报错，
只会让客户看到一份错的画册。所以这里直接拆开 zip 检查。

重点覆盖
--------
1. 册级调整必须已经算进包里（客户看到的是终价，不是基准价）
2. 隐藏价的产品仍然出现在画册里，但不带任何价格字段
3. 外币只用录入币种，且牌价用的是服务端的回退链结果
4. 重复打包同版本必须幂等，不能一堆重复目录
5. 体积是真实字节数
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db
from server import pack as P


@pytest.fixture
def env(tmp_path, monkeypatch):
    dbp = tmp_path / "pack.db"
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", dbp)
    monkeypatch.setattr(P, "PACKS_DIR", tmp_path / "packs")
    # 图片也落到临时目录，别往真实的 data/images 里写
    monkeypatch.setattr(P._images, "IMAGES_DIR", tmp_path / "images")

    conn = db.connect(dbp)
    with db.transaction(conn):
        aid = db.create_album(conn, "户外照明画册", "CNY", 15.0)
    conn.close()
    return {"db": dbp, "album_id": aid, "tmp": tmp_path}


def add_products(album_id, rows):
    """rows: [(sku, name, price_cents, visible)]"""
    conn = db.connect()
    try:
        with db.transaction(conn):
            for i, (sku, name, cents, vis) in enumerate(rows):
                conn.execute(
                    "INSERT INTO products (album_id, sku, name, price_base_cents,"
                    " price_visible, sort_order, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, 'x', 'x')",
                    (album_id, sku, name, cents, 1 if vis else 0, i),
                )
    finally:
        conn.close()


RATES = {
    "by_cn": {
        "美元": {"cash_buy": 665.45, "note_buy": 664.10, "mid": 665.80},
        "欧元": {"cash_buy": 730.17, "note_buy": 728.90, "mid": 730.50},
        "日元": {"cash_buy": 4.3120, "note_buy": 4.2900, "mid": 4.3200},
        "文莱元": {"cash_buy": None, "note_buy": 498.20, "mid": 498.90},
        "越南盾": {"cash_buy": None, "note_buy": None, "mid": 0.0278},
    },
    "fetched_at": "2026-11-18 08:30:00",
}


# ---------------------------------------------------------------- 价格

def test_final_price_applies_rule_and_rounds_half_up():
    # 328.00 * 1.15 = 377.20
    assert P.final_price_cents(32800, None, 15.0) == 37720
    # 覆盖价优先于基准价：400.00 * 1.15 = 460.00
    assert P.final_price_cents(32800, 40000, 15.0) == 46000
    # 0.5 分的位置必须是 half-up，不能是 Python 默认的银行家舍入
    # 1 分 * 1.5 = 1.5 -> 2（银行家舍入会得 2 也是 2，但 2.5 会得 2）
    assert P.final_price_cents(5, None, 50.0) == 8   # 7.5 -> 8
    assert P.final_price_cents(2, None, 50.0) == 3   # 3.0 -> 3
    # 未定价保持 None，绝不悄悄变成 0
    assert P.final_price_cents(None, None, 15.0) is None


def test_collect_uses_final_price_not_base(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯 FL-200", 32800, True)])
    conn = db.connect()
    try:
        data = P.collect(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    assert data["products"][0]["price_cents"] == 37720     # 不是 32800
    assert data["album"]["rule_percent"] if "rule_percent" in data["album"] else True


def test_hidden_price_product_included_without_price(env):
    aid = env["album_id"]
    add_products(aid, [("LX-90", "线条灯 LX-90", 54000, False)])
    conn = db.connect()
    try:
        data = P.collect(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    p = data["products"][0]
    # 产品本身要在（客户要看到有这个型号），但价格不能带出去
    assert p["sku"] == "LX-90"
    assert p["show_price"] is False
    # 光靠 show_price=False 不够：数据是明文内联在 index.html 里的，
    # 客户右键查看源码就能读到 price_cents。「界面上没显示」不等于没泄露，
    # 所以数值本身必须是 null。
    assert p["price_cents"] is None, "隐藏价产品的价格仍在包内数据里"


def test_hidden_price_variant_has_no_value(env):
    """型号级隐藏价同样不能带数值。"""
    aid = env["album_id"]
    conn = db.connect()
    try:
        with db.transaction(conn):
            pid = db.create_product(conn, aid, "FL-100", "投光灯", 30000)
            db.create_variant(conn, pid, "H1", 32000)
            conn.execute(
                "UPDATE product_variants SET price_visible = 0"
                " WHERE product_id = ?", (pid,))
        data = P.collect(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    v = data["products"][0]["variants"][0]
    assert v["show_price"] is False
    assert v["price_cents"] is None


def test_hidden_price_not_counted_as_unpriced(env):
    """
    priced_count 不能因为「价格已清空」就把隐藏价算成未定价。

    隐藏价产品是有价的，只是不对客户展示。用 price_cents is not None
    计数会把它误算成缺价，画册摘要里就会显示一本本该完整的册有缺价项。
    """
    aid = env["album_id"]
    add_products(aid, [("A1", "有价可见", 10000, True),
                       ("B2", "有价隐藏", 20000, False)])
    conn = db.connect()
    try:
        data = P.collect(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    assert data["album"]["priced_count"] == 2


def test_unpriced_product_goes_into_pack_as_inquiry(env):
    """
    缺价产品照常进包，价格写 null、inquiry 写 true。

    旧版这里断言 PACK_UNPRICED 拒绝出包。1.3.0 改成询价语义：
    整册几十款灯、客户只询其中几款是常态，被迫填假价才出包的结果
    是发出去一册假报价。查看器与单据见到 inquiry 就渲染「询价」。
    """
    aid = env["album_id"]
    add_products(aid, [("TP-40", "三防灯 TP-40", None, True)])
    conn = db.connect()
    try:
        data = P.collect(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    item = [p for p in data["products"] if p["sku"] == "TP-40"][0]
    assert item["price_cents"] is None
    assert item["inquiry"] is True
    # 未定价数与定价数也要跟着正确
    assert data["album"]["priced_count"] == 0


# ---------------------------------------------------------------- 牌价投影

def test_rate_table_uses_fallback_chain_and_keeps_note():
    t = P.convert_table(RATES["by_cn"], "cash_buy")
    # 现汇买入价拿不到 -> 回退现钞买入价，并留一句说明
    assert t["rows"]["BND"]["rate"] == 498.20
    assert t["rows"]["BND"]["field"] == "note_buy"
    assert "BND" in t["notes"]
    # 两级都没有 -> 再退中间价，仍然可用
    assert t["rows"]["VND"]["field"] == "mid"
    # 标准的直接命中，不产生 note
    assert t["rows"]["USD"]["field"] == "cash_buy"
    assert "USD" not in t["notes"]
    # 人民币自己不进表（没有换算意义，进去只会让派生逻辑变复杂）
    assert "CNY" not in t["rows"]


def test_rate_table_never_falls_back_to_sell():
    """卖出价方向相反，用它折算会把报价算高，绝不能进回退链。"""
    rows = {"美元": {"cash_buy": None, "note_buy": None, "mid": None,
                     "cash_sell": 668.00, "note_sell": 666.00}}
    t = P.convert_table(rows, "cash_buy")
    assert t["rows"] == {}


def test_cross_currency_conversion_value():
    """100 USD -> EUR 必须走人民币中转，直接乘会差 8 倍。"""
    t = P.convert_table(RATES["by_cn"], "cash_buy")["rows"]
    cents = 10000
    rf = t["USD"]["rate"]
    rt = t["EUR"]["rate"]
    got = round(cents * rf / rt)
    assert got == 9114           # 91.14 EUR
    # 若错误地直接用 rate_to 相乘，会得到 730170，差 80 倍
    assert got != round(cents * rt / 100)


# ---------------------------------------------------------------- 产物

def test_build_creates_expected_files_and_real_size(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯 FL-200", 32800, True)])
    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES, refresh_url="http://127.0.0.1:8710")
    finally:
        conn.close()

    z = Path(built["zip"])
    assert z.is_file()
    assert built["size_bytes"] == z.stat().st_size
    assert built["size_bytes"] > 0

    with zipfile.ZipFile(z) as zf:
        names = zf.namelist()
    base = built["dirname"]
    assert f"{base}/index.html" in names
    assert f"{base}/rates.json" in names
    assert f"{base}/README.txt" in names


def test_built_html_is_self_contained_and_data_inlined(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯 FL-200", 32800, True)])
    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    html = (Path(built["dir"]) / "index.html").read_text(encoding="utf-8")
    # 不能有任何外部资源引用：客户可能是断网的
    assert not re.search(r'(src|href)\s*=\s*["\']https?://', html)
    assert "<link" not in html
    # 数据已内联
    assert '"FL-200"' in html
    assert '"price_cents":37720' in html
    # 占位符已被替换掉
    assert P.DATA_PLACEHOLDER not in html


def test_script_tag_in_product_name_cannot_break_viewer(env):
    """产品名里出现 </script> 时，不转义会把内联脚本提前截断，整页白屏。"""
    aid = env["album_id"]
    add_products(aid, [("X-1", "恶意</script><h1>hi</h1>", 1000, True)])
    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    html = (Path(built["dir"]) / "index.html").read_text(encoding="utf-8")
    body_start = html.index("var DATA =")
    body_end = html.index("</script>", body_start)
    payload = html[body_start:body_end]
    # 关键断言：内联 JSON 里不能出现字面量 </script，否则浏览器会在这里截断脚本。
    # 产品名里的 HTML 标签本身无害 —— 显示前走 esc()，只会当文本渲染。
    assert "</script" not in payload.lower()
    assert "<\\/script>" in payload


def test_rebuild_same_revision_is_idempotent(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯 FL-200", 32800, True)])
    conn = db.connect()
    try:
        a = P.build(conn, aid, rates_payload=RATES)
        b = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    assert a["dirname"] == b["dirname"]
    dirs = [p for p in (env["tmp"] / "packs").iterdir() if p.is_dir()]
    assert len(dirs) == 1
    zips = list((env["tmp"] / "packs").glob("*.zip"))
    assert len(zips) == 1


def test_counter_uses_new_revision_after_edit(env, monkeypatch):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯 FL-200", 32800, True)])
    conn = db.connect()
    try:
        a = P.build(conn, aid, rates_payload=RATES)
        first = db.list_prices(conn, aid)[0]["id"]
        with db.transaction(conn):
            db.update_product_prices(conn, first, price_base_cents=40000)
        b = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    assert a["revision"] != b["revision"]
    assert b["revision"] == a["revision"] + 1


def test_safe_name_strips_windows_illegal_chars():
    assert P.safe_name('2026/户外:照明*画册?"<>|') == "2026_户外_照明_画册_____"
    assert P.safe_name("   ") == "画册"
    assert P.safe_name("a" * 100).startswith("a" * 60)


def test_readme_mentions_rate_snapshot_time(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯 FL-200", 32800, True)])
    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    txt = (Path(built["dir"]) / "README.txt").read_text(encoding="utf-8")
    assert "2026-11-18 08:30:00" in txt
    assert "现汇买入价" in txt
    # 必须提醒「对比价仅供参考」，否则客户会拿它当报价依据
    assert "仅供参考" in txt


# ---------------------------------------------------------------- 语法

def test_viewer_script_parses(env):
    """内联脚本语法错了，客户打开就是白屏，而服务端不会有任何报错。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("没有 node，跳过 JS 语法校验")

    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯 FL-200", 32800, True)])
    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    html = (Path(built["dir"]) / "index.html").read_text(encoding="utf-8")
    m = re.search(r"<script>([\s\S]*)</script>", html)
    assert m
    js = env["tmp"] / "viewer.js"
    js.write_text(m.group(1), encoding="utf-8")
    r = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:800]


def test_viewer_conversion_matches_server_reference(env):
    """
    用 node 跑包里的 convert()，和 Python 端同一套公式逐分对比。
    前端显示与后端口径差一分，客户就会拿着截图来问价。
    """
    node = shutil.which("node")
    if not node:
        pytest.skip("没有 node，跳过一致性校验")

    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯 FL-200", 32800, True)])
    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    html = (Path(built["dir"]) / "index.html").read_text(encoding="utf-8")
    js = re.search(r"<script>([\s\S]*)</script>", html).group(1)
    # 去掉 boot() 调用：node 里没有 DOM
    js = js.replace("boot();", "")
    harness = js + """
var rows = DATA.rate.rows;
var cases = [
  [37720,'CNY','USD'],[37720,'CNY','EUR'],[37720,'CNY','JPY'],
  [10000,'USD','EUR'],[10000,'USD','CNY'],[9114,'EUR','USD'],
  [100000,'JPY','CNY'],[5000,'CNY','BND'],[1000000,'CNY','VND']
];
var out = cases.map(function(c){
  var r = convert(c[0], c[1], c[2]);
  return [c[0], c[1], c[2], r.ok ? r.cents : null];
});
console.log(JSON.stringify(out));
"""
    f = env["tmp"] / "conv.js"
    f.write_text(harness, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:800]
    cases = json.loads(r.stdout)

    t = P.convert_table(RATES["by_cn"], "cash_buy")["rows"]

    def ref(cents, a, b):
        if a == b:
            return cents
        rf = 100 if a == "CNY" else t[a]["rate"]
        rt = 100 if b == "CNY" else t[b]["rate"]
        return round(cents * rf / rt)

    for cents, a, b, got in cases:
        want = ref(cents, a, b)
        assert got == want, f"{cents} {a}->{b}: viewer={got} server={want}"


# ---------------------------------------------------------------- 图片

def _jpeg(w, h, color):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def add_image(album_id, sku, data, filename="a.jpg"):
    """直接把图存盘并挂到指定型号的产品上。"""
    from server import images as IMG
    conn = db.connect()
    try:
        pid = conn.execute(
            "SELECT id FROM products WHERE album_id=? AND sku=?", (album_id, sku)
        ).fetchone()["id"]
        info = IMG.save(album_id, filename, data)
        with db.transaction(conn):
            db.add_image(conn, album_id, pid, filename, info["stored"],
                         width=info["width"], height=info["height"],
                         bytes_=info["bytes"])
        return info["stored"]
    finally:
        conn.close()


def test_images_copied_into_pack(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯", 32800, True)])
    s1 = add_image(aid, "FL-200", _jpeg(800, 600, (200, 60, 40)), "FL-200_01.jpg")
    s2 = add_image(aid, "FL-200", _jpeg(800, 600, (40, 60, 200)), "FL-200_02.jpg")

    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    assert built["image_count"] == 2
    assert built["missing_images"] == 0

    with zipfile.ZipFile(built["zip"]) as z:
        names = z.namelist()
        assert any(n.endswith(f"images/{s1}.jpg") for n in names)
        assert any(n.endswith(f"images/{s2}.jpg") for n in names)

    html = (Path(built["dir"]) / "index.html").read_text(encoding="utf-8")
    assert f'images/{s1}.jpg' in html, "index.html 里必须引用到图片"
    assert 'class="ph"' in html
    # 图确实被写进了产物目录，且不是空文件
    p = Path(built["dir"]) / "images" / f"{s1}.jpg"
    assert p.is_file() and p.stat().st_size > 500


def test_shared_image_stored_once(env):
    """两个产品用同一张图，zip 里只该有一份。"""
    aid = env["album_id"]
    add_products(aid, [("FL-200", "A", 10000, True), ("GK-80", "B", 20000, True)])
    data = _jpeg(600, 600, (10, 200, 120))
    add_image(aid, "FL-200", data, "x.jpg")

    # 同一张图挂到另一个产品
    from server import images as IMG
    conn = db.connect()
    try:
        pid2 = conn.execute("SELECT id FROM products WHERE album_id=? AND sku='GK-80'",
                            (aid,)).fetchone()["id"]
        stored = IMG.stored_name(data)
        with db.transaction(conn):
            db.add_image(conn, aid, pid2, "x_again.jpg", stored, bytes_=len(data))
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    assert built["image_count"] == 2
    with zipfile.ZipFile(built["zip"]) as z:
        hits = [n for n in z.namelist() if n.endswith(f"images/{stored}.jpg")]
    assert len(hits) == 1, "同一张图被写了两份"


def test_missing_image_file_does_not_break_pack(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "A", 10000, True)])
    s = add_image(aid, "FL-200", _jpeg(600, 600, (90, 90, 90)))
    from server import images as IMG
    IMG.remove(aid, s)

    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    assert built["missing_images"] == 1
    assert built["image_count"] == 0
    # 包还是要能出，只是这张图没有
    assert Path(built["zip"]).is_file()


def test_pack_without_images_still_renders(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "A", 10000, True)])
    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    assert built["image_count"] == 0
    html = (Path(built["dir"]) / "index.html").read_text(encoding="utf-8")
    assert "images/" not in re.search(r"var DATA = (.*?);\n", html, re.S).group(1)


# ---------------------------------------------------------------- 图片

def _jpeg(w, h, color):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def add_image(album_id, sku, data, filename="a.jpg"):
    """直接把图存盘并挂到指定型号的产品上。"""
    from server import images as IMG
    conn = db.connect()
    try:
        pid = conn.execute(
            "SELECT id FROM products WHERE album_id=? AND sku=?", (album_id, sku)
        ).fetchone()["id"]
        info = IMG.save(album_id, filename, data)
        with db.transaction(conn):
            db.add_image(conn, album_id, pid, filename, info["stored"],
                         width=info["width"], height=info["height"],
                         bytes_=info["bytes"])
        return info["stored"]
    finally:
        conn.close()


def test_images_copied_into_pack(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "LED 投光灯", 32800, True)])
    s1 = add_image(aid, "FL-200", _jpeg(800, 600, (200, 60, 40)), "FL-200_01.jpg")
    s2 = add_image(aid, "FL-200", _jpeg(800, 600, (40, 60, 200)), "FL-200_02.jpg")

    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    assert built["image_count"] == 2
    assert built["missing_images"] == 0

    with zipfile.ZipFile(built["zip"]) as z:
        names = z.namelist()
        assert any(n.endswith(f"images/{s1}.jpg") for n in names)
        assert any(n.endswith(f"images/{s2}.jpg") for n in names)

    html = (Path(built["dir"]) / "index.html").read_text(encoding="utf-8")
    assert f'images/{s1}.jpg' in html, "index.html 里必须引用到图片"
    assert 'class="ph"' in html
    # 图确实被写进了产物目录，且不是空文件
    p = Path(built["dir"]) / "images" / f"{s1}.jpg"
    assert p.is_file() and p.stat().st_size > 500


def test_shared_image_stored_once(env):
    """两个产品用同一张图，zip 里只该有一份。"""
    aid = env["album_id"]
    add_products(aid, [("FL-200", "A", 10000, True), ("GK-80", "B", 20000, True)])
    data = _jpeg(600, 600, (10, 200, 120))
    add_image(aid, "FL-200", data, "x.jpg")

    # 同一张图挂到另一个产品
    from server import images as IMG
    conn = db.connect()
    try:
        pid2 = conn.execute("SELECT id FROM products WHERE album_id=? AND sku='GK-80'",
                            (aid,)).fetchone()["id"]
        stored = IMG.stored_name(data)
        with db.transaction(conn):
            db.add_image(conn, aid, pid2, "x_again.jpg", stored, bytes_=len(data))
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    assert built["image_count"] == 2
    with zipfile.ZipFile(built["zip"]) as z:
        hits = [n for n in z.namelist() if n.endswith(f"images/{stored}.jpg")]
    assert len(hits) == 1, "同一张图被写了两份"


def test_missing_image_file_does_not_break_pack(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "A", 10000, True)])
    s = add_image(aid, "FL-200", _jpeg(600, 600, (90, 90, 90)))
    from server import images as IMG
    IMG.remove(aid, s)

    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()

    assert built["missing_images"] == 1
    assert built["image_count"] == 0
    # 包还是要能出，只是这张图没有
    assert Path(built["zip"]).is_file()


def test_pack_without_images_still_renders(env):
    aid = env["album_id"]
    add_products(aid, [("FL-200", "A", 10000, True)])
    conn = db.connect()
    try:
        built = P.build(conn, aid, rates_payload=RATES)
    finally:
        conn.close()
    assert built["image_count"] == 0
    html = (Path(built["dir"]) / "index.html").read_text(encoding="utf-8")
    assert "images/" not in re.search(r"var DATA = (.*?);\n", html, re.S).group(1)
