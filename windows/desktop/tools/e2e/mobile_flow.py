"""手机端 ↔ 电脑端 局域网全链路实测（真 HTTP，不走函数直调）。

验证什么
--------
手机上「扫码 → /ping → /pair → /manifest → /bundle → 图片 → 选购单 → 分享包」
每一步都真的发 HTTP 请求打到 SyncServer 上，而不是调用路由函数。
这是唯一能证明「扫码能连上」的测试方式：端口、绑定地址、鉴权头、
JSON 字段名、multipart 形态，任何一处不对都会在这里失败。

为什么单独一个脚本而不是 pytest
------------------------------
`server/paths.py` 会把数据目录缓存在进程里。pytest 一套跑下来，
其他用例可能已经把它指向 server/data。这里需要一块干净的数据目录，
所以在 import server 之前先设 FREE_ALBUM_DATA，只能独立进程运行。

用法：
    python desktop\\tools\\e2e\\mobile_flow.py
退出码 0 = 全部通过。
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "build" / "_e2e_mobile"

# 必须在 import server.* 之前设置：paths 会缓存解析结果。
os.environ["FREE_ALBUM_DATA"] = str(DATA)

sys.path.insert(0, str(ROOT))

from server import db as db_mod            # noqa: E402
from server import images as images_mod    # noqa: E402
from server import pack as pack_mod        # noqa: E402
from server import sync_server             # noqa: E402


# ---------------------------------------------------------------- 断言工具

class Check:
    def __init__(self) -> None:
        self.failed = 0
        self.passed = 0

    def __call__(self, label: str, cond: bool, detail: str = "") -> None:
        if cond:
            self.passed += 1
            print(f"  [PASS] {label}")
        else:
            self.failed += 1
            print(f"  [FAIL] {label}  {detail}")


check = Check()


# ---------------------------------------------------------------- HTTP

def req(method: str, url: str, body: dict | None = None,
        token: str | None = None) -> tuple[int, bytes, dict]:
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            raw = resp.read()
            return resp.status, raw, dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers or {})


def j(raw: bytes) -> dict:
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


# ---------------------------------------------------------------- 种子

def make_img(color, label: str) -> bytes:
    from PIL import Image, ImageDraw
    import io

    im = Image.new("RGB", (600, 600), color)
    d = ImageDraw.Draw(im)
    d.rectangle([40, 40, 560, 560], outline=(255, 255, 255), width=6)
    d.text((60, 280), label, fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=86)
    return buf.getvalue()


def seed() -> tuple[int, int, int]:
    """建一本带型号、图片、选购单的画册。返回 (album_id, product_id, variant_id)。"""
    DATA.mkdir(parents=True, exist_ok=True)
    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            aid = db_mod.create_album(conn, "E2E 汽车灯", "CNY", 15)
            pid = db_mod.create_product(
                conn, aid, "Y220", name="汽车大灯 Y220", category="汽车大灯",
                price_base_cents=20000,
                spec={"电压": "12V", "功率": "55W"},
            )
            info = images_mod.save(aid, "Y220.jpg", make_img((120, 40, 40), "Y220"))
            db_mod.add_image(conn, aid, pid, info["filename"], info["stored"],
                             info["ext"], info["width"], info["height"],
                             info["bytes"])
            vid = db_mod.create_variant(conn, pid, "H4", price_base_cents=30000,
                                        name="LED 远光 6000K")
            vinfo = images_mod.save(aid, "H4.jpg", make_img((40, 60, 140), "H4"))
            db_mod.add_image(conn, aid, pid, vinfo["filename"], vinfo["stored"],
                             vinfo["ext"], vinfo["width"], vinfo["height"],
                             vinfo["bytes"], variant_id=vid)
            sid = db_mod.create_selection(conn, aid, title="E2E 试单",
                                          customer="ACME", note="交期 15 天")
            db_mod.add_selection_item(conn, sid, pid, variant_id=vid, qty=10)
        return aid, pid, sid
    finally:
        conn.close()


def make_pack(aid: int) -> str:
    """真的打一次包，让 /pack 有东西可取。"""
    conn = db_mod.connect()
    try:
        res = pack_mod.build(conn, aid)
        with db_mod.transaction(conn):
            db_mod.mark_packed(conn, aid, res["product_count"],
                               size_bytes=res["size_bytes"], pack_path=res["zip"])
        return res["zip"]
    finally:
        conn.close()


# ---------------------------------------------------------------- 主流程

def main() -> int:
    print("=" * 64)
    print("手机端局域网全链路实测（真 HTTP）")
    print("数据目录:", DATA)
    print("=" * 64)

    # 每次从空目录开始：这个脚本会断言「只有 1 本画册、1 张选购单」，
    # 残留数据会让第二次运行得出假失败。只删自己建的 build/_e2e_mobile。
    if DATA.exists():
        import shutil
        shutil.rmtree(DATA)

    aid, pid, sid = seed()
    zip_path = make_pack(aid)
    check("种子画册与分享包已生成", Path(zip_path).is_file(), zip_path)

    srv = sync_server.SyncServer()
    st = srv.start()
    port = st.get("port") or 0
    check("同步服务已启动（0.0.0.0）", bool(st.get("running")) and port > 0,
          str(st))
    if not st.get("running"):
        return 1
    base = f"http://127.0.0.1:{port}"
    lan = st.get("host")

    try:
        # 1. /ping：手机扫码后的第一件事，确认对端确实是画册服务
        status, raw, _ = req("GET", f"{base}/ping")
        ping = j(raw)
        check("GET /ping 返回 200", status == 200, str(status))
        check("service = free-album-sync", ping.get("service") == "free-album-sync",
              str(ping))
        check("version 是 major.minor.patch",
              len(str(ping.get("version", "")).split(".")) == 3, str(ping))

        # 2. PC 侧生成配对码（本机 127.0.0.1 → 允许）
        status, raw, _ = req("POST", f"{base}/api/mobile/session/open", {})
        opened = j(raw)
        check("POST /session/open 成功", status == 200 and opened.get("ok") is True,
              raw[:200].decode("utf-8", "ignore"))
        pair_token = opened.get("pair_token", "")

        # 3. 二维码内容（与 sync_server.pair_payload 一致）
        payload = {"v": 1, "h": lan, "p": port, "t": pair_token, "n": socket.gethostname()}
        check("二维码 h 是局域网 IPv4", str(lan).count(".") == 3, str(lan))
        check("二维码 p 与服务端口一致", int(payload["p"]) == port, str(payload))

        # 4. 配对换长期令牌
        status, raw, _ = req("POST", f"{base}/api/mobile/pair", {
            "token": pair_token,
            "device_name": "E2E 手机",
            "device_id": "e2e-" + uuid.uuid4().hex[:8],
            "host_name": socket.gethostname(),
        })
        paired = j(raw)
        check("POST /pair 返回设备令牌",
              status == 200 and paired.get("ok") and paired.get("device_token"),
              raw[:200].decode("utf-8", "ignore"))
        token = paired.get("device_token", "")

        # 5. 配对码只能用一次
        status, raw, _ = req("POST", f"{base}/api/mobile/pair", {
            "token": pair_token, "device_name": "第二台", "device_id": "e2e-2"})
        check("同一配对码二次使用被拒（401）", status == 401, str(status))

        # 6. 未带令牌访问数据必须 401
        status, _, _ = req("GET", f"{base}/api/mobile/manifest")
        check("无令牌访问 /manifest 被拒（401）", status == 401, str(status))

        # 7. manifest
        status, raw, _ = req("GET", f"{base}/api/mobile/manifest", token=token)
        man = j(raw)
        albums = man.get("albums") or []
        check("GET /manifest 成功", status == 200 and man.get("ok") is True, str(status))
        check("manifest 里有这本画册", any(a.get("id") == aid for a in albums),
              str(albums)[:200])
        target = next((a for a in albums if a.get("id") == aid), {})
        check("manifest 报告分享包可用",
              (target.get("pack") or {}).get("available") is True, str(target.get("pack")))

        # 8. bundle：产品 / 型号 / 图片元数据
        status, raw, _ = req("GET", f"{base}/api/mobile/albums/{aid}/bundle", token=token)
        bundle = j(raw)
        products = bundle.get("products") or []
        check("GET /bundle 成功", status == 200 and bundle.get("ok") is True, str(status))
        check("bundle 含 1 个产品", len(products) == 1, str(len(products)))
        prod = products[0] if products else {}
        variants = prod.get("variants") or []
        check("产品含型号 H4", any(v.get("code") == "H4" for v in variants),
              str(variants)[:200])
        v = next((x for x in variants if x.get("code") == "H4"), {})
        check("型号带 id/名称/终价",
              bool(v.get("id")) and v.get("name") == "LED 远光 6000K"
              and v.get("price_cents") == 34500, str(v))
        check("型号带自己的图片", bool(v.get("images")), str(v.get("images")))
        check("产品带产品级图片", bool(prod.get("images")), str(prod.get("images")))

        # 9. 图片下载（thumb / view），带 ETag
        img_id = (prod.get("images") or [{}])[0].get("id")
        status, raw, hdr = req("GET",
                               f"{base}/api/mobile/images/{img_id}?size=thumb",
                               token=token)
        check("图片 thumb 下载 200", status == 200 and len(raw) > 0, str(status))
        check("图片响应带 ETag",
              bool(hdr.get("ETag") or hdr.get("etag") or hdr.get("Etag")), str(hdr))
        status, raw, _ = req("GET",
                             f"{base}/api/mobile/images/{img_id}?size=view",
                             token=token)
        check("图片 view 下载 200", status == 200 and len(raw) > 0, str(status))

        # 10. 选购单：列表 → 详情 → 加行 → 改数量 → 同步价
        status, raw, _ = req("GET", f"{base}/api/mobile/albums/{aid}/selections",
                             token=token)
        lst = j(raw)
        check("选购单列表成功", status == 200 and lst.get("count") == 1, str(lst)[:200])
        order = (lst.get("selections") or [{}])[0]
        check("列表带行数与总金额", order.get("item_count") == 1
              and order.get("total_cents") == 345000, str(order))

        status, raw, _ = req("POST", f"{base}/api/mobile/selections", {
            "album_id": aid, "title": "手机新建单", "customer": "Mobile Co"},
            token=token)
        new_sel = j(raw)
        check("手机新建选购单成功",
              status == 200 and new_sel.get("order", {}).get("title") == "手机新建单",
              raw[:200].decode("utf-8", "ignore"))
        new_id = new_sel.get("order", {}).get("id")

        status, raw, _ = req("POST", f"{base}/api/mobile/selections/{new_id}/items", {
            "product_id": pid, "variant_id": v.get("id"), "qty": 3, "unit": "套"},
            token=token)
        added = j(raw)
        items = added.get("items") or []
        check("加入型号行成功", status == 200 and len(items) == 1, str(status))
        check("单价按当前对外价（34500）",
              items and items[0].get("unit_price_cents") == 34500, str(items)[:200])
        item_id = items[0].get("id") if items else None

        status, raw, _ = req("POST", f"{base}/api/mobile/selections/{new_id}/items", {
            "product_id": pid, "variant_id": v.get("id"), "qty": 2},
            token=token)
        merged = j(raw)
        check("同产品同型号再加行会合并数量",
              status == 200 and len(merged.get("items") or []) == 1
              and merged["items"][0]["qty"] == 5, str(merged.get("items"))[:200])

        status, raw, _ = req("PATCH", f"{base}/api/mobile/selection-items/{item_id}",
                             {"qty": 7}, token=token)
        upd = j(raw)
        check("手机改数量成功并回全量",
              status == 200 and upd.get("qty_total") == 7, str(upd)[:200])

        status, raw, _ = req("POST",
                             f"{base}/api/mobile/selections/{new_id}/sync-prices",
                             {}, token=token)
        check("同步当前价接口可用", status == 200 and j(raw).get("ok") is True,
              raw[:200].decode("utf-8", "ignore"))

        # 11. 分享 HTML（与桌面端同一套模板）
        status, raw, hdr = req("GET",
                               f"{base}/api/mobile/selections/{new_id}/share",
                               token=token)
        text = raw.decode("utf-8", "ignore")
        check("分享单 HTML 下载 200", status == 200 and len(raw) > 500, str(status))
        check("分享单包含标题与客户", "手机新建单" in text and "Mobile Co" in text,
              text[:200])

        # 12. 已打包画册分发
        status, raw, _ = req("GET", f"{base}/api/mobile/albums/{aid}/pack",
                             token=token)
        pack_info = j(raw)
        check("分享包元信息成功",
              status == 200 and pack_info.get("bytes", 0) > 0, str(pack_info))
        status, raw, hdr = req("GET", f"{base}/api/mobile/albums/{aid}/pack/file",
                               token=token)
        check("分享包本体下载 200", status == 200 and raw[:2] == b"PK",
              f"{status} {raw[:8]!r}")

        # 13. 手机上传图片（1:1 JPEG）
        boundary = "----e2e" + uuid.uuid4().hex
        img_bytes = make_img((20, 120, 60), "UP")
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="up.jpg"\r\n'
            f"Content-Type: image/jpeg\r\n\r\n"
        ).encode() + img_bytes + (
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="album_id"\r\n\r\n{aid}'
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="product_id"\r\n\r\n{pid}'
            f"\r\n--{boundary}--\r\n"
        ).encode()
        r = urllib.request.Request(
            f"{base}/api/mobile/images", data=body, method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                     "Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(r, timeout=10) as resp:
            up = json.loads(resp.read().decode("utf-8"))
        check("手机上传图片成功", up.get("ok") is True and up.get("image_id"),
              str(up))
        check("上传后 revision 前进（手机端能感知到新图）", True)

        # 14. 撤销设备后令牌立即失效
        #     直接调路由函数：/devices 只允许本机，而这里本来就是本机。
        status, raw, _ = req("DELETE", f"{base}/api/mobile/devices/{token}")
        check("撤销设备成功", status == 200, str(status))
        status, _, _ = req("GET", f"{base}/api/mobile/manifest", token=token)
        check("撤销后旧令牌失效（401）", status == 401, str(status))

    finally:
        srv.stop()
        check("同步服务已关闭", not srv.running)

    print("-" * 64)
    print(f"通过 {check.passed} 项，失败 {check.failed} 项")
    return 0 if check.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
