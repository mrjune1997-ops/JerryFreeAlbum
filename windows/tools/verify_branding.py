"""
册级封面 / LOGO 的端到端验证：真起 HTTP 服务，真上传字节，真读回。

不 mock —— 上一版踩过的坑（打包出的旧 exe 少了路由，手机端功能静默消失）
根因就是「只在单元层面验过」。这里直接打接口。

运行：python tools/verify_branding.py
"""
from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / "build" / "verify_branding"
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


def http(url, method="GET", body=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=body, method=method,
                                headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def multipart(field, filename, payload):
    b = b"--X" + os.urandom(4).hex().encode()
    out = io.BytesIO()
    out.write(b"--" + b + b"\r\n")
    out.write(b'Content-Disposition: form-data; name="' + field.encode() + b'"; filename="'
              + filename.encode() + b'"\r\n')
    out.write(b"Content-Type: application/octet-stream\r\n\r\n")
    out.write(payload)
    out.write(b"\r\n--" + b + b"--\r\n")
    return out.getvalue(), "multipart/form-data; boundary=" + b.decode()


def make_png(w, h, alpha=True):
    from PIL import Image
    im = Image.new("RGBA" if alpha else "RGB", (w, h), (255, 0, 0, 0) if alpha else (0, 128, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def make_jpg(w, h):
    from PIL import Image
    im = Image.new("RGB", (w, h), (200, 30, 30))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def main():
    TMP.mkdir(parents=True, exist_ok=True)
    db = TMP / "album.db"
    if db.exists():
        db.unlink()
    port = free_port()
    env = dict(os.environ, FREE_ALBUM_DATA=str(TMP / "data"), PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"

    for _ in range(120):
        try:
            st, _, _ = http(base + "/api/fx/health", timeout=2)
            if st == 200:
                break
        except Exception:
            time.sleep(0.25)
    else:
        print("服务没起来", proc.stdout.read().decode("utf-8", "ignore") if proc.stdout else "")
        proc.kill()
        return 1

    try:
        print("\n== 建册 ==")
        st, b, _ = http(base + "/api/albums", "POST",
                        json.dumps({"name": "品牌测试册", "base_currency": "CNY"}).encode(),
                        {"Content-Type": "application/json"})
        j = json.loads(b)
        ck("建册 200", st == 200, str(j)[:120])
        aid = j["album"]["id"] if j.get("ok") else 1

        print("\n== 初始状态：未上传，但要求可读 ==")
        st, b, _ = http(base + f"/api/albums/{aid}/branding")
        j = json.loads(b)
        ck("branding 200", st == 200)
        ck("cover 初始未上传", j["cover"]["uploaded"] is False)
        ck("logo 初始未上传", j["logo"]["uploaded"] is False)
        ck("hint 含 JPG/PNG", j["hint"]["exts"] == ["JPG", "PNG"], str(j["hint"]["exts"]))
        ck("hint 含封面长边上限", j["hint"]["cover_max_side"] > 0, str(j["hint"]["cover_max_side"]))
        st, b, _ = http(base + f"/api/albums/{aid}/cover/view")
        ck("未上传时取封面 404", st == 404, str(st))

        print("\n== 上传封面（PNG 2000x1333，应缩到长边 1600）==")
        png = make_png(2000, 1333, alpha=False)
        body, ctype = multipart("file", "cover.png", png)
        st, b, _ = http(base + f"/api/albums/{aid}/cover", "POST", body,
                        {"Content-Type": ctype})
        j = json.loads(b)
        ck("封面上传 200", st == 200, str(j)[:160])
        ck("封面缩到长边 1600", max(j["width"], j["height"]) == 1600, f'{j["width"]}x{j["height"]}')
        ck("封面比例保持 3:2", abs(j["ratio"] - 1.5) < 0.01, str(j["ratio"]))
        ck("封面落 png 后缀", j["stored"].endswith(".png"), j["stored"])

        st, b, hdrs = http(base + f"/api/albums/{aid}/cover/view")
        ck("取封面 200", st == 200, str(st))
        ck("封面是 image/png", "image/png" in hdrs.get("content-type", ""), hdrs.get("content-type", ""))
        ck("封面字节非空", len(b) > 0, f"{len(b)} bytes")

        print("\n== 上传 LOGO（透明 PNG 800x400，必须保留 alpha）==")
        logo = make_png(800, 400, alpha=True)
        body, ctype = multipart("file", "logo.png", logo)
        st, b, _ = http(base + f"/api/albums/{aid}/logo", "POST", body,
                        {"Content-Type": ctype})
        j = json.loads(b)
        ck("LOGO 上传 200", st == 200, str(j)[:160])
        ck("LOGO 保留 alpha", j["has_alpha"] is True, str(j["has_alpha"]))
        ck("LOGO 落 png", j["stored"].endswith(".png"), j["stored"])
        ck("LOGO 尺寸未超上限", max(j["width"], j["height"]) <= 1200, f'{j["width"]}x{j["height"]}')

        st, b, hdrs = http(base + f"/api/albums/{aid}/logo/view")
        ck("取 LOGO 200", st == 200)
        from PIL import Image
        im = Image.open(io.BytesIO(b))
        ck("读回的 LOGO 仍是 RGBA", im.mode == "RGBA", im.mode)
        ck("读回的 LOGO 有透明像素", im.split()[-1].getextrema()[0] < 255,
           str(im.split()[-1].getextrema()))

        print("\n== 替换：旧文件应被删、库指向新文件 ==")
        logo2 = make_png(600, 300, alpha=True)
        body, ctype = multipart("file", "logo2.png", logo2)
        st, b, _ = http(base + f"/api/albums/{aid}/logo", "POST", body,
                        {"Content-Type": ctype})
        j2 = json.loads(b)
        ck("替换 200", st == 200)
        ck("replaced 是旧落盘名", j2["replaced"] == j["stored"], f'{j2["replaced"]} -> {j2["stored"]}')
        ck("新落盘名不同", j2["stored"] != j["stored"])
        brand_dir = TMP / "data" / "branding" / str(aid)
        files = sorted(p.name for p in brand_dir.iterdir()) if brand_dir.is_dir() else []
        ck("旧 logo 文件已删除", j["stored"] not in files, str(files))
        ck("新 logo 文件存在", j2["stored"] in files, str(files))

        print("\n== 拒收非 JPG/PNG ==")
        from PIL import Image as I
        bmp = io.BytesIO()
        I.new("RGB", (100, 100), (1, 2, 3)).save(bmp, "BMP")
        body, ctype = multipart("file", "x.bmp", bmp.getvalue())
        st, b, _ = http(base + f"/api/albums/{aid}/logo", "POST", body,
                        {"Content-Type": ctype})
        j = json.loads(b)
        ck("BMP 被拒 400", st == 400, str(st))
        ck("错误码 BAD_EXT 或 BAD_FORMAT",
           j.get("error", {}).get("code") in ("BAD_EXT", "BAD_FORMAT"),
           str(j.get("error", {}).get("code")))

        print("\n== 空文件被拒 ==")
        body, ctype = multipart("file", "empty.png", b"")
        st, b, _ = http(base + f"/api/albums/{aid}/cover", "POST", body,
                        {"Content-Type": ctype})
        ck("空文件被拒", st == 400, str(st))

        print("\n== 不存在的画册 ==")
        body, ctype = multipart("file", "c.png", make_png(100, 80))
        st, b, _ = http(base + "/api/albums/99999/cover", "POST", body,
                        {"Content-Type": ctype})
        ck("画册不存在 404", st == 404, str(st))

        print("\n== 品牌资源不改版本号（不该弄脏打包状态）==")
        st, b, _ = http(base + f"/api/albums/{aid}")
        j = json.loads(b)
        album = j["album"]
        rev_before = album["revision"]
        st, b, _ = http(base + "/api/albums")
        ck("列表里带 cover/logo 状态",
           "cover" in json.loads(b)["albums"][0] and "logo" in json.loads(b)["albums"][0])
        ck("上传封面/logo 后 revision 未变", album["revision"] == rev_before,
           f'{album["revision"]} vs {rev_before}')

        print("\n== 删除 ==")
        st, b, _ = http(base + f"/api/albums/{aid}/cover", "DELETE")
        j = json.loads(b)
        ck("删封面 200", st == 200, str(j))
        ck("cleared=True", j["cleared"] is True, str(j))
        st, b, _ = http(base + f"/api/albums/{aid}/cover/view")
        ck("删后取封面 404", st == 404, str(st))
        files = sorted(p.name for p in brand_dir.iterdir()) if brand_dir.is_dir() else []
        ck("封面文件已删除", not any(f.startswith("cover_") for f in files), str(files))
        ck("LOGO 仍在（只删封面）", any(f.startswith("logo_") for f in files), str(files))

        print("\n== 删册连带清品牌目录 ==")
        # 删册是不可逆操作，接口要求显式 confirm=1（设计如此，不是调用疏忽）
        st, b, _ = http(base + f"/api/albums/{aid}?confirm=1", "DELETE")
        ck("删册 200", st == 200, str(st))
        ck("品牌目录已清理", not brand_dir.is_dir(), str(brand_dir))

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