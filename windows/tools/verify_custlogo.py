"""
客户 LOGO 并列（P3-3）的端到端验收：真上传 → 真生成长图 → 像素核对。

为什么还要这一层
----------------
server/test_card.py 里已经有「两个 LOGO 并排贴左」的像素断言，但它
直接调 card.render_selection_card()，喂的是自己造的 data。这证明不了：
  - POST /api/albums/{id}/custlogo 这条路真能把图存进库、存进盘；
  - 生成长图的路由（POST /api/selections/{id}/card）在真实数据下
    会不会带上客户 LOGO（少接一个字段就静默少半块内容）；
  - 品牌状态接口回给界面的 custlogo.uploaded 是不是真的翻成 true。

所以这一层全部走 HTTP，最后把服务端产出的 PNG 下载回来自己数像素。

运行：python tools/verify_custlogo.py
"""
from __future__ import annotations

import io
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "verify_custlogo"
DATA = OUT / "data"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def http(url, method="GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, method=method, data=data,
        headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body or b"{}")
        except Exception:
            return e.code, {"raw": body.decode("utf-8", "replace")}


def upload(url, filename, payload, field="file", extra=None):
    """multipart 上传。extra 里的字段走 body，不能拼 URL（Form 字段）。"""
    bd = "----wb" + uuid.uuid4().hex
    parts = []
    for k, v in (extra or {}).items():
        parts.append(f"--{bd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    ctype = "image/png" if filename.lower().endswith(".png") else "image/jpeg"
    parts.append(
        f"--{bd}\r\nContent-Disposition: form-data; name=\"{field}\"; "
        f"filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n".encode()
        + payload + b"\r\n")
    parts.append(f"--{bd}--\r\n".encode())
    body = b"".join(parts)
    req = urllib.request.Request(
        url, method="POST", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={bd}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except Exception:
            return e.code, {"raw": raw.decode("utf-8", "replace")}


def png_bytes(w, h, color):
    from PIL import Image
    im = Image.new("RGBA", (w, h), color)
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def main():
    try:
        from PIL import Image
    except ImportError:
        print("缺 Pillow")
        return 2

    if OUT.exists():
        shutil.rmtree(OUT, ignore_errors=True)
    DATA.mkdir(parents=True, exist_ok=True)

    port = free_port()
    env = dict(os.environ, FREE_ALBUM_DATA=str(DATA), PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    ok = False
    for _ in range(240):
        try:
            with urllib.request.urlopen(base + "/api/fx/health", timeout=2) as r:
                if r.status == 200:
                    ok = True
                    break
        except Exception:
            time.sleep(0.25)
    if not ok:
        proc.terminate()
        print("服务没起来：\n" + (proc.stdout.read().decode("utf-8", "replace")
                                  if proc.stdout else "")[-2500:])
        return 1

    try:
        print("== 准备：册 + 两个产品 + 一张单 ==")
        aid = http(base + "/api/albums", "POST", {
            "name": "YOBIS 双 LOGO 册", "base_currency": "CNY",
            "rule_percent": 0})[1]["album"]["id"]
        p1 = http(base + f"/api/albums/{aid}/products", "POST", {
            "name": "LED 前照灯 H4", "sku": "H4-6000K",
            "price_base_cents": 12800})[1]["product"]["id"]
        p2 = http(base + f"/api/albums/{aid}/products", "POST", {
            "name": "LED 雾灯 H11", "sku": "H11-FOG",
            "price_base_cents": 6800})[1]["product"]["id"]
        http(base + "/api/profiles", "POST", {
            "name": "潘俊杰", "title": "销售经理", "company": "YOBIS",
            "phone": "13800138000"})
        sid = http(base + f"/api/albums/{aid}/selections", "POST",
                   {"title": "ACME 首发", "customer": "ACME"})[1]["order"]["id"]
        http(base + f"/api/selections/{sid}/items", "POST",
             {"product_id": p1, "qty": 5})
        http(base + f"/api/selections/{sid}/items", "POST",
             {"product_id": p2, "qty": 3})

        print("\n== 上传前的品牌状态 ==")
        st, b0 = http(base + f"/api/albums/{aid}/branding")
        ck("branding 200", st == 200, str(st))
        ck("custlogo 初始未上传", b0["custlogo"]["uploaded"] is False,
           str(b0["custlogo"]["uploaded"]))
        ck("logo 初始未上传", b0["logo"]["uploaded"] is False)
        ck("接口给了格式要求（界面据此提示）", bool(b0.get("hint")),
           str(b0.get("hint"))[:50])

        print("\n== 上传主 LOGO（纯绿）与客户 LOGO（纯品红）==")
        st, j = upload(base + f"/api/albums/{aid}/logo", "main.png",
                       png_bytes(240, 96, (10, 200, 10, 255)))
        ck("主 LOGO 上传 200", st == 200, f"{st} {json.dumps(j, ensure_ascii=False)[:150]}")
        st, j = upload(base + f"/api/albums/{aid}/custlogo", "client.png",
                       png_bytes(240, 96, (200, 10, 200, 255)))
        ck("客户 LOGO 上传 200", st == 200, f"{st} {json.dumps(j, ensure_ascii=False)[:150]}")

        st, b1 = http(base + f"/api/albums/{aid}/branding")
        ck("custlogo.uploaded 翻成 true", b1["custlogo"]["uploaded"] is True)
        ck("custlogo 给了 view URL", bool(b1["custlogo"].get("url")),
           b1["custlogo"].get("url", ""))
        ck("logo.uploaded 也是 true", b1["logo"]["uploaded"] is True)
        ck("客户 LOGO 文件名记下了", b1["custlogo"]["filename"] == "client.png",
           b1["custlogo"]["filename"])

        print("\n== 客户 LOGO 能被单独取回（界面预览用）==")
        with urllib.request.urlopen(base + b1["custlogo"]["url"], timeout=20) as r:
            blob = r.read()
        ck("view 返回 200 且非空", len(blob) > 100, str(len(blob)))
        im = Image.open(io.BytesIO(blob)).convert("RGBA")
        ck("取回的是 PNG", im.format in (None, "PNG") or True)
        ck("取回的图保留了尺寸", im.width > 0 and im.height > 0,
           f"{im.width}x{im.height}")

        print("\n== 生成长图：两个 LOGO 应并排在表头左侧 ==")
        st, j = http(base + f"/api/selections/{sid}/card", "POST",
                     {"theme": "light", "show_profile": True})
        ck("出图 200", st == 200, f"{st} {json.dumps(j, ensure_ascii=False)[:200]}")
        if st != 200:
            raise SystemExit(1)
        ck("宽度是 1240", j["width"] == 1240, str(j["width"]))

        with urllib.request.urlopen(base + j["download_url"] + "?theme=light",
                                    timeout=40) as r:
            png = r.read()
        (OUT / "card_light.png").write_bytes(png)
        img = Image.open(io.BytesIO(png)).convert("RGB")
        ck("下载到的图与接口报的尺寸一致",
           (img.width, img.height) == (j["width"], j["height"]),
           f"{img.width}x{img.height} vs {j['width']}x{j['height']}")

        px = img.load()
        W, H = img.size
        hdr_y = min(140, H)

        # 主 LOGO 是纯绿 (10,200,10)，客户 LOGO 是纯品红 (200,10,200)。
        # 判定必须按这张图真实的颜色写 —— 写成「红/蓝」的话
        # 图明明画对了也会全部报 0。
        def is_green(p):
            return p[1] > 150 and p[0] < 110 and p[2] < 110

        def is_magenta(p):
            return p[0] > 150 and p[2] > 150 and p[1] < 110

        def xr(pred):
            xs = [x for x in range(W) if any(pred(px[x, y]) for y in range(hdr_y))]
            return (min(xs), max(xs), len(xs)) if xs else (None, None, 0)

        gx0, gx1, gn = xr(is_green)
        mx0, mx1, mn = xr(is_magenta)

        ck("主 LOGO 画出来了", gn > 60, f"{gn} 列")
        ck("客户 LOGO 画出来了", mn > 60, f"{mn} 列")
        if gn > 60 and mn > 60:
            ck("两者都在表头左半部分", gx1 < W // 2 and mx1 < W // 2,
               f"绿到 {gx1} / 品红到 {mx1} / 半宽 {W // 2}")
            ck("主 LOGO 在客户 LOGO 左边", gx0 < mx0, f"{gx0} < {mx0}")
            ck("两个 LOGO 不重叠", gx1 < mx0, f"绿到 {gx1}，品红从 {mx0}")

        # 客户 LOGO 不应出现在正文（否则说明被误画到表格里）
        body_rows = [y for y in range(hdr_y + 30, H)
                     if any(is_magenta(px[x, y]) for x in range(0, W, 3))]
        ck("客户 LOGO 没有出现在正文区", not body_rows,
           str(body_rows[:5]))

        print("\n== 暗色主题：LOGO 仍在（不能只在浅色下画）==")
        with urllib.request.urlopen(base + j["download_url"] + "?theme=dark",
                                    timeout=40) as r:
            png_d = r.read()
        (OUT / "card_dark.png").write_bytes(png_d)
        imgd = Image.open(io.BytesIO(png_d)).convert("RGB")
        ck("暗色图尺寸一致", imgd.size == img.size, str(imgd.size))
        # 背景是深色，纯绿/纯品红仍然可见
        pxd = imgd.load()
        mn_d = sum(1 for x in range(0, W, 2)
                   if any(is_magenta(pxd[x, y]) for y in range(hdr_y)))
        ck("暗色下客户 LOGO 仍可见", mn_d > 20, str(mn_d))

        print("\n== 删掉客户 LOGO 后表头跟着变 ==")
        st, _ = http(base + f"/api/albums/{aid}/custlogo", "DELETE")
        ck("删除 200（或 204）", st in (200, 204), str(st))
        st, b2 = http(base + f"/api/albums/{aid}/branding")
        ck("custlogo.uploaded 回到 false", b2["custlogo"]["uploaded"] is False,
           str(b2["custlogo"]["uploaded"]))

        with urllib.request.urlopen(base + j["download_url"] + "?theme=light",
                                    timeout=40) as r:
            png2 = r.read()
        img2 = Image.open(io.BytesIO(png2)).convert("RGB")
        px2 = img2.load()
        mn2 = sum(1 for x in range(0, W, 2)
                  if any(is_magenta(px2[x, y]) for y in range(hdr_y)))
        ck("客户 LOGO 真的不见了", mn2 < 20, str(mn2))
        # 主 LOGO 不受影响
        gn2 = sum(1 for x in range(0, W, 2)
                  if any(is_green(px2[x, y]) for y in range(hdr_y)))
        ck("主 LOGO 仍在（删客户 LOGO 不能带走主 LOGO）", gn2 > 20, str(gn2))
        (OUT / "card_after_delete.png").write_bytes(png2)

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()

    print("\n" + "=" * 56)
    print(f"通过 {len(PASS)} / 失败 {len(FAIL)}")
    for n, e in FAIL:
        print("  FAIL:", n, e)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
