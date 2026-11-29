"""
分享长图的端到端验证：真起 HTTP 服务，真建册建产品传图，真出 PNG 再读回来看。

不 mock —— 出图这条链路上有三处只有真跑才会暴露：
  1. 路由有没有真的挂上（历史上「改了 mobile_api 忘记重打 exe」踩过）
  2. 字体在打包后的机器上还找不找得到（找不到就全是方块）
  3. 主题是不是真的换了一套颜色（而不是同一张图换名字）

运行：python tools/verify_card.py
产物落到 build/verify_card/ 供人眼复核。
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
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / "build" / "verify_card"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def http(url, method="GET", body=None, headers=None, timeout=60):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def jpost(url, obj):
    return http(url, "POST", json.dumps(obj).encode(),
                {"Content-Type": "application/json"})


def jget(url):
    st, b, _ = http(url)
    return st, json.loads(b)


def multipart(field, filename, payload, extra=None):
    """
    extra 里的字段必须是 Form 字段，不能拼在 URL 上。

    上传接口的 product_id 声明为 Form(...)，走的是 multipart body；
    拼成 ?product_id=1 时 FastAPI 收不到，图会静默落进「待认领」，
    卡片照常出图但没有主图 —— 不报错，只是少了整块内容。
    """
    b = b"--X" + os.urandom(4).hex().encode()
    out = io.BytesIO()
    out.write(b"--" + b + b"\r\n")
    out.write(b'Content-Disposition: form-data; name="' + field.encode()
              + b'"; filename="' + filename.encode() + b'"\r\n')
    out.write(b"Content-Type: application/octet-stream\r\n\r\n")
    out.write(payload)
    for k, v in (extra or {}).items():
        out.write(b"\r\n--" + b + b"\r\n")
        out.write(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
        out.write(str(v).encode())
    out.write(b"\r\n--" + b + b"--\r\n")
    return out.getvalue(), "multipart/form-data; boundary=" + b.decode()


def jpeg(w=1200, h=900, color=(210, 60, 40)):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), color)
    d = ImageDraw.Draw(im)
    d.ellipse([w // 6, h // 6, w * 5 // 6, h * 5 // 6], fill=(245, 245, 250))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def main():
    if TMP.exists():
        shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)

    port = free_port()
    env = dict(os.environ, FREE_ALBUM_DATA=str(TMP / "data"),
               PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"

    for _ in range(160):
        try:
            st, _, _ = http(base + "/api/fx/health", timeout=2)
            if st == 200:
                break
        except Exception:
            time.sleep(0.25)
    else:
        print("服务没起来")
        if proc.stdout:
            print(proc.stdout.read().decode("utf-8", "ignore")[:2000])
        proc.kill()
        return 1

    try:
        print("\n== 准备：画册 / 产品 / 图 / 身份 ==")
        st, b, _ = jpost(base + "/api/albums",
                         {"name": "YOBIS 汽车照明 2026", "base_currency": "CNY",
                          "rule_percent": 12})
        j = json.loads(b)
        ck("建册 200", st == 200, str(j)[:120])
        aid = j["album"]["id"]

        st, b, _ = jpost(base + f"/api/albums/{aid}/products", {
            "name": "LED 前照灯 H4 远近光一体", "sku": "H4-6000K",
            "price_base_cents": 128000,
            "spec": {"功率": "55W", "色温": "6000K", "流明": "12000lm",
                     "寿命": "50000h", "防水等级": "IP68"}})
        j = json.loads(b)
        ck("建产品 200", st == 200, str(j)[:120])
        pid = j["product"]["id"]

        st, b, _ = jpost(base + f"/api/products/{pid}/variants",
                         {"code": "H4", "name": "单光束",
                          "price_base_cents": 128000})
        ck("加型号 H4", st == 200, str(json.loads(b))[:100])
        st, b, _ = jpost(base + f"/api/products/{pid}/variants",
                         {"code": "H7", "name": "双光束"})
        ck("加型号 H7（无价）", st == 200, str(json.loads(b))[:100])

        body, ctype = multipart("file", "a.jpg", jpeg(), {"product_id": pid})
        st, b, _ = http(base + f"/api/albums/{aid}/images/single",
                        "POST", body, {"Content-Type": ctype})
        ck("传图 200", st == 200, str(json.loads(b))[:120])
        # 图上没挂到产品上时卡片会静默少掉整块主图，必须显式断言归属
        up = json.loads(b)
        ck("图挂到了产品上", up.get("product_id") == pid, str(up.get("product_id")))

        st, b, _ = jpost(base + "/api/profiles", {
            "name": "潘俊杰", "title": "销售经理", "company": "YOBIS 车灯",
            "phone": "13800138000", "whatsapp": "+8613800138000"})
        ck("建身份 200", st == 200, str(json.loads(b))[:100])

        print("\n== 单产品分享图：浅色 ==")
        st, b, _ = jpost(base + f"/api/products/{pid}/card", {"theme": "light"})
        j = json.loads(b)
        ck("生成 200", st == 200, str(j)[:160])
        ck("宽度是 1240", j["width"] == 1240, str(j["width"]))
        ck("高度 > 900（有主图）", j["height"] > 900, str(j["height"]))
        ck("体积 > 20KB", j["size_bytes"] > 20000, str(j["size_bytes"]))
        ck("主题回显 light", j["theme"] == "light", j["theme"])
        light_path = Path(j["path"])
        ck("文件已落盘", light_path.is_file(), str(light_path))
        ck("落在 cards 目录", "cards" in str(light_path), str(light_path))
        shutil.copy(light_path, TMP / "01-light.png")

        print("\n== 单产品分享图：深色（必须真的不同）==")
        st, b, _ = jpost(base + f"/api/products/{pid}/card", {"theme": "dark"})
        j = json.loads(b)
        ck("深色生成 200", st == 200, str(j)[:120])
        ck("主题回显 dark", j["theme"] == "dark", j["theme"])
        dark_path = Path(j["path"])
        ck("深色文件名不同", dark_path.name != light_path.name,
           f"{light_path.name} vs {dark_path.name}")
        shutil.copy(dark_path, TMP / "02-dark.png")

        from PIL import Image
        a = Image.open(TMP / "01-light.png")
        d = Image.open(TMP / "02-dark.png")
        ck("两张尺寸一致（只有配色不同）", a.size == d.size,
           f"{a.size} vs {d.size}")
        ck("浅色底确实是浅的", sum(a.getpixel((4, 4))) > 600,
           str(a.getpixel((4, 4))))
        ck("深色底确实是深的", sum(d.getpixel((4, 4))) < 200,
           str(d.getpixel((4, 4))))
        ck("像素确实不同", a.getpixel((4, 4)) != d.getpixel((4, 4)))
        ck("输出是 RGB（存相册不会被铺黑底）", a.mode == "RGB", a.mode)

        # 主图必须真的画上去了。曾经因为 product_id 拼在 URL 而不是
        # multipart body 里，图静默落进待认领，卡片照常出图但整块主图是空的，
        # 而其他断言全都通过 —— 只有比对原图颜色才能发现。
        import numpy as np
        arr = np.asarray(a.convert("RGB")).astype(int)
        red = int(((arr[:, :, 0] > 150) & (arr[:, :, 1] < 110)
                   & (arr[:, :, 2] < 100)).sum())
        ck("主图真的画上去了（原图色块出现在成图里）", red > 50000, str(red))

        print("\n== 字体：中文必须真的画出来，不能是方块 ==")
        # 方块的特征是整张图里几乎没有中间色调（只有黑/白/纯色）。
        # 这里用一个更直接的判据：卡片上的文字区应该有足够多的
        # 与底色不同的像素，且颜色分布分散（文字有抗锯齿灰阶）。
        crop = a.crop((56, 300, 700, 420)).convert("L")
        hist = crop.histogram()
        non_bg = sum(hist[40:215])          # 中间灰阶像素数
        ck("文字区有抗锯齿灰阶（字体已生效）", non_bg > 2000, str(non_bg))

        print("\n== 询价产品：不能出现 0.00 ==")
        st, b, _ = jpost(base + f"/api/albums/{aid}/products",
                         {"name": "未定价的灯", "sku": "X-1"})
        j = json.loads(b)
        pid_x = j["product"]["id"]
        st, b, _ = jpost(base + f"/api/products/{pid_x}/card", {"theme": "light"})
        j = json.loads(b)
        ck("询价产品也能出图", st == 200, str(j)[:120])
        shutil.copy(Path(j["path"]), TMP / "03-inquiry.png")
        # 「0.00」如果被画出来，必然伴随一串数字字形；这里退一步，
        # 用「卡片能出、且高度正常」作为可用性判据，
        # 金额语义由 server/test_card.py 的 money() 单测锁死。
        ck("询价卡片高度正常", j["height"] > 300, str(j["height"]))

        print("\n== 多产品清单长图 ==")
        st, b, _ = jpost(base + f"/api/albums/{aid}/products",
                         {"name": "LED 雾灯 H11 黄金光", "sku": "H11-3000K",
                          "price_base_cents": 88000})
        pid2 = json.loads(b)["product"]["id"]
        st, b, _ = jpost(base + f"/api/albums/{aid}/products",
                         {"name": "LED 示宽灯 T10 超薄款", "sku": "T10"})
        pid3 = json.loads(b)["product"]["id"]

        st, b, _ = jpost(base + f"/api/albums/{aid}/cards",
                         {"product_ids": [pid, pid2, pid3], "theme": "light",
                          "title": "客户选货清单"})
        j = json.loads(b)
        ck("多产品生成 200", st == 200, str(j)[:160])
        ck("count=3", j["count"] == 3, str(j["count"]))
        ck("宽度 1240", j["width"] == 1240, str(j["width"]))
        multi_path = Path(j["path"])
        ck("多产品文件已落盘", multi_path.is_file())
        shutil.copy(multi_path, TMP / "04-multi.png")

        print("\n== 多产品：去重与跨册拦截 ==")
        st, b, _ = jpost(base + f"/api/albums/{aid}/cards",
                         {"product_ids": [pid, pid, pid2]})
        j = json.loads(b)
        ck("重复 id 被去重", j["count"] == 2, str(j["count"]))

        st, b, _ = jpost(base + "/api/albums",
                         {"name": "另一本册子", "base_currency": "CNY"})
        aid2 = json.loads(b)["album"]["id"]
        st, b, _ = jpost(base + f"/api/albums/{aid2}/products",
                         {"name": "外地货", "sku": "Z-1"})
        foreign = json.loads(b)["product"]["id"]
        st, b, _ = jpost(base + f"/api/albums/{aid}/cards",
                         {"product_ids": [pid, foreign]})
        j = json.loads(b)
        ck("跨册被拒 400", st == 400, str(st))
        ck("错误码 CROSS_ALBUM",
           j.get("error", {}).get("code") == "CROSS_ALBUM",
           str(j.get("error", {}).get("code")))

        print("\n== 字节接口（Android 存相册走这条）==")
        st, b, hdrs = http(base + f"/api/products/{pid}/card/file?theme=dark")
        ck("单产品 file 200", st == 200, str(st))
        ck("是 image/png", "image/png" in hdrs.get("content-type", ""),
           hdrs.get("content-type", ""))
        im = Image.open(io.BytesIO(b))
        ck("字节能解成 PNG", im.format == "PNG", str(im.format))
        ck("尺寸与落盘版一致", im.size == d.size, f"{im.size} vs {d.size}")
        ck("文件名走 RFC 5987",
           "filename*=UTF-8''" in hdrs.get("content-disposition", ""),
           hdrs.get("content-disposition", ""))

        st, b, hdrs = http(
            base + f"/api/albums/{aid}/cards/file"
                   f"?product_ids={pid},{pid2}&theme=light")
        ck("多产品 file 200", st == 200, str(st))
        im = Image.open(io.BytesIO(b))
        ck("多产品字节可解", im.format == "PNG", str(im.format))

        st, b, _ = http(base + f"/api/albums/{aid}/cards/file?product_ids=")
        ck("空 product_ids 被拒 400", st == 400, str(st))
        st, b, _ = http(base + f"/api/albums/{aid}/cards/file?product_ids=abc")
        j = json.loads(b)
        ck("非数字 id 被拒 400", st == 400, str(st))
        ck("错误码 BAD_IDS", j.get("error", {}).get("code") == "BAD_IDS",
           str(j.get("error", {}).get("code")))

        print("\n== 异常参数 ==")
        st, b, _ = jpost(base + "/api/products/99999/card", {"theme": "light"})
        ck("产品不存在 404", st == 404, str(st))
        st, b, _ = jpost(base + f"/api/albums/{aid}/cards", {"product_ids": []})
        ck("空列表被拒 422", st == 422, str(st))
        st, b, _ = jpost(base + f"/api/products/{pid}/card", {"theme": "neon"})
        j = json.loads(b)
        ck("未知主题回落 light", j.get("theme") == "light", str(j.get("theme")))

        print("\n== 不改打包版本号 ==")
        st, j0 = jget(base + f"/api/albums/{aid}")
        rev_before = j0["album"]["revision"]
        jpost(base + f"/api/products/{pid}/card", {"theme": "light"})
        jpost(base + f"/api/albums/{aid}/cards",
              {"product_ids": [pid, pid + 1], "title": "revision 探针"})
        st, j1 = jget(base + f"/api/albums/{aid}")
        ck("出图不动 revision", j1["album"]["revision"] == rev_before,
           f'{j1["album"]["revision"]} vs {rev_before}')

        print("\n== 产出文件（供人眼复核）==")
        for f in sorted(TMP.glob("*.png")):
            from PIL import Image as I
            im = I.open(f)
            print(f"  {f.name:20s} {im.width}x{im.height}  {f.stat().st_size // 1024} KB")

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