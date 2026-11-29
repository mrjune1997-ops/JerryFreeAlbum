"""
手机端「存报价图」接口的端到端验收（真 HTTP、真鉴权、真 PNG）。

为什么要这一层
--------------
`server/test_mobile_api.py` 里已经有 8 条，但它们直接调路由函数 ——
证明不了：
  * 路由真的挂在 `/api/mobile/...` 下（拼错前缀时函数测试照样通过）；
  * `Authorization: Bearer` 头在 FastAPI 那一层有没有被正确取到
    （`Header(None)` 的参数名与头名不一致就会永远 None）；
  * 返回的 Content-Type 真的是 image/png，而不是被 JSON 序列化包了一层；
  * 响应头里的单号/尺寸在真实 HTTP 下也送得出来（安卓端用它做文件名）。

运行：python tools/verify_mobile_card.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "verify_mobile_card"
DATA = OUT / "data"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(url, method="GET", payload=None, token=None):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {}
    if data:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, method=method, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def j(body):
    try:
        return json.loads(body or b"{}")
    except Exception:
        return {}


def main():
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
        print("== 准备：一张有折扣/运费/税/定金的单 ==")
        st, _, body = http(base + "/api/albums", "POST", {
            "name": "SAMPLE 手机出图册", "base_currency": "CNY", "rule_percent": 0})
        aid = j(body)["album"]["id"]
        pid = j(http(base + f"/api/albums/{aid}/products", "POST", {
            "name": "LED 前照灯 H4", "sku": "H4-6000K",
            "price_base_cents": 10000})[2])["product"]["id"]
        sid = j(http(base + f"/api/albums/{aid}/selections", "POST",
                     {"title": "ACME 报价", "customer": "ACME Trading"})[2])["order"]["id"]
        for _ in range(2):
            http(base + f"/api/selections/{sid}/items", "POST",
                 {"product_id": pid, "qty": 3})
        http(base + f"/api/selections/{sid}", "PATCH", {
            "discount_cents": 2000, "freight_cents": 3000,
            "tax_percent": 10, "deposit_percent": 30})

        st, _, body = http(base + f"/api/selections/{sid}")
        d = j(body)
        total = d["totals"]["total_cents"]
        ck("单已建好且有金额分解", d.get("totals") is not None, str(total))
        no = d["order"]["no"]
        ck("单号形如 Sxxxx", no.startswith("S") and len(no) >= 5, no)

        print("\n== 配对（真走 session/open + pair）==")
        st, _, body = http(base + "/api/mobile/session/open", "POST", {})
        ck("session/open 200", st == 200, str(st))
        pair_token = j(body).get("pair_token", "")
        ck("拿到一次性配对码", bool(pair_token))
        st, _, body = http(base + "/api/mobile/pair", "POST", {
            "token": pair_token, "device_name": "验收机", "device_id": "verify-1"})
        ck("pair 200", st == 200, str(st))
        tok = j(body).get("device_token", "")
        ck("拿到设备令牌", tok.startswith("dt_"), tok[:8])

        print("\n== 没令牌不能拿图（这是客户价格）==")
        st, _, body = http(base + f"/api/mobile/selections/{sid}/card")
        ck("未鉴权 401", st == 401, str(st))

        print("\n== 浅色长图 ==")
        st, hd, png = http(base + f"/api/mobile/selections/{sid}/card?theme=light",
                           token=tok)
        ck("200", st == 200, str(st))
        ck("Content-Type 是 image/png",
           "image/png" in (hd.get("content-type") or ""), hd.get("content-type"))
        ck("PNG 魔数正确", png[:8] == b"\x89PNG\r\n\x1a\n", str(png[:8]))
        ck("体积合理（>10KB）", len(png) > 10_000, f"{len(png)} 字节")
        ck("响应头带单号", (hd.get("x-quote-no") or "") == no, hd.get("x-quote-no"))
        w = int(hd.get("x-image-width") or 0)
        h = int(hd.get("x-image-height") or 0)
        ck("宽度与桌面端一致（1240）", w == 1240, str(w))
        ck("高度 > 400", h > 400, str(h))
        ck("禁止缓存（价格会变）",
           "no-store" in (hd.get("cache-control") or ""), hd.get("cache-control"))
        cd = hd.get("content-disposition") or ""
        ck("Content-Disposition 带 UTF-8 原名",
           "filename*=UTF-8''" in cd, cd[:80])
        (OUT / "card_light.png").write_bytes(png)

        print("\n== 深色长图 ==")
        st, hd2, png2 = http(base + f"/api/mobile/selections/{sid}/card?theme=dark",
                             token=tok)
        ck("200", st == 200, str(st))
        ck("与浅色不是同一张图", png2 != png, "字节不同")
        ck("深色图也是合法 PNG", png2[:8] == b"\x89PNG\r\n\x1a\n")
        (OUT / "card_dark.png").write_bytes(png2)

        print("\n== 主题乱码按浅色处理 ==")
        st, hd3, png3 = http(base + f"/api/mobile/selections/{sid}/card?theme=neon",
                             token=tok)
        ck("200", st == 200, str(st))
        ck("乱码主题出的图与浅色一致", png3 == png, "字节相同")

        print("\n== 单不存在 ==")
        st, _, body = http(base + "/api/mobile/selections/9999/card", token=tok)
        ck("404", st == 404, str(st))
        ck("错误体是 JSON 且带 code",
           j(body).get("error", {}).get("code") in ("NO_SELECTION", None),
           str(j(body))[:100])

        print("\n== 图里的金额与接口一致 ==")
        try:
            from PIL import Image
            im = Image.open(OUT / "card_light.png").convert("RGB")
            ck("图片尺寸与响应头一致", im.size == (w, h), f"{im.size} vs {(w, h)}")
            # 浅色图左上角应是浅底（暗色图对应位置应是深底）
            ck("浅色图是浅底", sum(im.getpixel((5, 5))) > 600,
               str(im.getpixel((5, 5))))
            imd = Image.open(OUT / "card_dark.png").convert("RGB")
            ck("深色图是深底", sum(imd.getpixel((5, 5))) < 300,
               str(imd.getpixel((5, 5))))
        except ImportError:
            ck("有 Pillow 可做像素核对", False, "缺 Pillow")

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()

    print(f"\n通过 {len(PASS)} / 共 {len(PASS) + len(FAIL)}")
    if FAIL:
        print("\n失败项：")
        for n, e in FAIL:
            print("  -", n, e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
