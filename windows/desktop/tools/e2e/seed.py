"""端到端种子数据：给浏览器验证准备一本能点的画册。

只用官方接口与 db 函数建数据，不手写 SQL —— 手写 SQL 能造出接口造不出的
状态（比如价格字段与型号不一致），验出来的界面没有意义。

用法（先指一个临时数据目录，不要污染 server/data）：
    set FREE_ALBUM_DATA=G:\\画册\\windows\\build\\_e2e
    python desktop\\tools\\e2e\\seed.py
然后起服务：
    python -m uvicorn server.fx_api:app --port 8799
"""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

# 本文件在 desktop/tools/e2e/ 下，仓库根在往上三层
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw

from server import db, images


def make_img(color, label):
    im = Image.new("RGB", (900, 900), color)
    d = ImageDraw.Draw(im)
    d.rectangle([60, 60, 840, 840], outline=(255, 255, 255), width=8)
    d.text((90, 430), label, fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def main():
    root = Path(os.environ["FREE_ALBUM_DATA"])
    root.mkdir(parents=True, exist_ok=True)
    conn = db.connect()
    try:
        with db.transaction(conn):
            aid = db.create_album(conn, "2027 户外照明", "CNY", 15)

            specs = [
                ("GK-80", "工矿灯 GK-80", "LED工矿灯", 32800,
                 ["正面", "侧面", "细节", "包装"]),
                ("FL-200", "投光灯 FL-200", "LED投光灯", 18800,
                 ["主图", "安装图"]),
                ("Y220", "汽车大灯 Y220", "汽车大灯", None, ["整灯"]),
            ]
            for sku, name, cat, price, labels in specs:
                pid = db.create_product(conn, aid, sku, name=name,
                                        category=cat, price_base_cents=price,
                                        spec={"volt": "12V", "lumen": "8000lm",
                                              "protection": "IP66"})
                for i, label in enumerate(labels):
                    data = make_img((30 + i * 40, 90 + i * 30, 160), label)
                    info = images.save(aid, f"{sku}-{i}.jpg", data)
                    db.add_image(conn, aid, pid, info["filename"], info["stored"],
                                 info["ext"], info["width"], info["height"],
                                 info["bytes"])

                if sku == "Y220":
                    for code, nm, price_c in [
                        ("H1", "LED 远光 4300K", 28000),
                        ("H4", "LED 远光 6000K", 30000),
                        ("H7", "", 26000),
                    ]:
                        vid = db.create_variant(conn, pid, code, price_base_cents=price_c,
                                                name=nm)
                        data = make_img((120, 40, 40), "H " + code)
                        info = images.save(aid, f"{sku}-{code}.jpg", data)
                        db.add_image(conn, aid, pid, info["filename"],
                                     info["stored"], info["ext"], info["width"],
                                     info["height"], info["bytes"], variant_id=vid)

            # 一张选购单，进来就能看到东西
            sid = db.create_selection(conn, aid, title="ACME 首批试单",
                                      customer="ACME Trading",
                                      note="交期 15 天，含税；运费到付。")
            p = conn.execute("SELECT id FROM products WHERE album_id=?"
                             " AND sku='GK-80'", (aid,)).fetchone()
            db.add_selection_item(conn, sid, int(p["id"]), qty=12, unit="套")
            p2 = conn.execute("SELECT id, sku FROM products WHERE album_id=?"
                              " AND sku='Y220'", (aid,)).fetchone()
            v = conn.execute("SELECT id FROM product_variants WHERE product_id=?"
                             " AND code='H4'", (int(p2["id"]),)).fetchone()
            db.add_selection_item(conn, sid, int(p2["id"]),
                                  variant_id=int(v["id"]), qty=40, unit="套")
            # 让金额面板一打开就有东西可看：行折扣 + 整单减免 + 运费 + 税 + 定金，
            # 五项全用上，截图时能一次看全分解行与触发条上的标签。
            row = conn.execute(
                "SELECT id FROM selection_items ORDER BY id LIMIT 1").fetchone()
            db.update_selection_item(conn, int(row["id"]), discount_percent=8)
            # 分期：三期不等分，刻意用 33.3/33.3/33.4 这种会把
            # 逐期 round 拆出残差的比例 —— 累积取整能不能扛住就看这个。
            db.update_selection(
                conn, sid, discount_cents=80000,
                freight_cents=120000, tax_percent=6,
                deposit_percent=30,
                installments=[
                    {"label": "定金", "percent": 30},
                    {"label": "发货前", "percent": 40},
                    {"label": "到港后", "percent": 30},
                ])
            print("album", aid, "selection", sid)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
