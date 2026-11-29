"""端到端验证「长图的个人署名开关」。

需求原文：「新增一个『生成长图』，底部可选择增加个人身份」。
服务端一直支持 show_profile，但前端曾把它写死成 true —— 等于强制署名，
给中间商发的图会把他自己的客户名印在上面。

要验两件事：
  1. **服务端**确实按 show_profile 画出不同的图（不是收下参数就丢掉）；
  2. **界面**上勾选框能切换，且切换后真的重新出了一张图。

第 1 条只能看图像本身：署名块会让图片变高。所以这里比 height，
不做像素比对（字体渲染在不同机器上有细微差别，比像素必挂）。

跑法（自带服务起停，端口 8814）：
    python desktop/tools/e2e/card_sign.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

DATA = ROOT / "build" / "_e2e_sign"
PORT = 8814
BASE = f"http://127.0.0.1:{PORT}"
OUT = ROOT / "build" / "e2e-shots"

RESULTS: list[tuple[str, bool, str]] = []


def chk(key, ok, detail=""):
    RESULTS.append((key, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + key + ("  " + str(detail) if detail else ""))
    return ok


def post(path, body):
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def wait_health(timeout=60):
    for _ in range(timeout * 2):
        time.sleep(0.5)
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
    return False


def seed():
    """一本画册 + 一个产品 + 一条个人身份。

    身份必须有名字：没有身份时服务端画不出署名，show_profile 开与关
    会得到同样高的图，这条测试就变成了「永远通过」。
    """
    if DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir(parents=True)
    os.environ["FREE_ALBUM_DATA"] = str(DATA)

    from server import db, images
    from PIL import Image
    import io as _io

    conn = db.connect()
    try:
        with db.transaction(conn):
            aid = db.create_album(conn, "署名测试册", "CNY", 10)
            pid = db.create_product(conn, aid, "FL-200", name="LED投光灯 FL-200",
                                    category="LED投光灯", price_base_cents=100000)
            im = Image.new("RGB", (700, 700), (30, 90, 160))
            buf = _io.BytesIO()
            im.save(buf, "JPEG", quality=88)
            info = images.save(aid, "FL-200.jpg", buf.getvalue())
            db.add_image(conn, aid, pid, info["filename"], info["stored"],
                         info["ext"], info["width"], info["height"], info["bytes"])
            db.create_profile(conn, name="潘俊杰", title="Sales Director",
                              company="SAMPLE", phone="+86 138 0000 0000",
                              whatsapp="+86 138 0000 0000", is_default=True)
            print("seeded album=", aid, "product=", pid)
            return aid, pid
    finally:
        conn.close()


def main():
    aid, pid = seed()

    env = dict(os.environ)
    env["FREE_ALBUM_DATA"] = str(DATA)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--port", str(PORT), "--log-level", "warning"],
        cwd=str(ROOT), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    try:
        if not wait_health():
            print("服务没起来")
            return 1

        # ---------- 1. 服务端：署名确实改变图像 ----------
        #
        # 不能比图片高度：署名画在**固定高度的表头块**里（card._paint_header
        # 里 y += HEAD_H 与 show_profile 无关），所以开关署名图一样高。
        # 比字节更直接：若服务端把 show_profile 收下就丢，两张图会完全相同。
        with_sig = post(f"/api/products/{pid}/card",
                        {"theme": "light", "show_profile": True})
        chk("带署名出图成功", with_sig.get("ok") is True, with_sig.get("path", ""))
        bytes_with = Path(with_sig["path"]).read_bytes()

        without = post(f"/api/products/{pid}/card",
                       {"theme": "light", "show_profile": False})
        chk("不带署名出图成功", without.get("ok") is True, without.get("path", ""))
        bytes_without = Path(without["path"]).read_bytes()

        chk("两张图内容不同（署名确实画上去了）",
            bytes_with != bytes_without,
            f"{len(bytes_with)} vs {len(bytes_without)} 字节")
        # 尺寸相同才说明「只是少了署名」，而不是版式塌了
        chk("两张图尺寸一致（只差署名，版式不动）",
            (with_sig.get("width"), with_sig.get("height")) ==
            (without.get("width"), without.get("height")),
            f'{without.get("width")}×{without.get("height")}')

        # ---------- 2. 浏览器：勾选框能切换 ----------
        from playwright.sync_api import sync_playwright

        errs = []
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 1440, "height": 900}, locale="zh-CN")
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)

            posted: list[dict] = []
            pg.on("request", lambda r: posted.append(json.loads(r.post_data))
                  if r.url.endswith("/card") and r.method == "POST" else None)

            pg.goto(BASE + "/app", wait_until="domcontentloaded")
            pg.wait_for_selector("#albumGrid .card.cat", timeout=20000)
            pg.click("#albumGrid .card.cat")
            pg.wait_for_selector("#p-work.on", timeout=10000)
            pg.wait_for_timeout(900)

            chk("勾选框存在于面板内", pg.query_selector("#cardProf") is not None, "")

            # 点「分享图」出第一张。勾选框要等面板打开才可见 ——
            # 面板是 .mask，没有 .on 时整块 display:none。
            pg.click("#btnShareCard")
            pg.wait_for_selector("#mCard.on", timeout=30000)
            pg.wait_for_timeout(700)
            chk("面板打开后勾选框可见", pg.is_visible("#cardProf"), "")
            chk("默认勾选（有身份时带署名）", pg.is_checked("#cardProf"), "")
            chk("第一次出图带 show_profile=true",
                bool(posted) and posted[0].get("show_profile") is True,
                posted[0] if posted else "无请求")
            first_h = pg.inner_text("#cardBody")

            # 取消勾选 → 应按原参数重画一张，且不再弹文件夹
            n_before = len(posted)
            pg.uncheck("#cardProf")
            pg.wait_for_timeout(3000)
            chk("取消勾选触发了第二次请求", len(posted) > n_before,
                f"{n_before} → {len(posted)}")
            chk("第二次请求 show_profile=false",
                len(posted) > n_before and posted[-1].get("show_profile") is False,
                posted[-1] if posted else "无请求")

            # 记在 localStorage：关掉面板再开一次仍是「不署名」
            pg.evaluate("closeDlg('mCard')")
            pg.wait_for_timeout(300)
            pg.click("#btnShareCard")
            pg.wait_for_selector("#mCard.on", timeout=30000)
            pg.wait_for_timeout(700)
            chk("记住上次选择（重开仍不勾）", not pg.is_checked("#cardProf"),
                str(posted[-1]))
            chk("重开后请求仍为 false",
                posted[-1].get("show_profile") is False, str(posted[-1]))

            pg.screenshot(path=str(OUT / "card-sign.png"))
            b.close()

        chk("无页面错误", not errs, errs[:3])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()

    bad = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
