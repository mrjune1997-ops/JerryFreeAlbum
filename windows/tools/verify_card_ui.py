"""
分享长图的前端验收：真开浏览器，走「多选 → 勾选 → 生成长图 → 结果面板」。

为什么必须看界面
----------------
后端已经有 47 项 e2e（tools/verify_card.py）证明「给了 product_ids 就出对图」，
但它证明不了：
  - 产品管理页那个「多选」开关点下去，列表行有没有真的长出勾选框；
  - 勾选是不是只改勾选态、不把右边详情页换掉（用户勾三个产品时画面不能跳）；
  - 「生成长图（N）」的 N 有没有跟着勾选数走，0 项时是不是真的禁用；
  - 结果面板里的尺寸/体积/主题/路径是不是渲染出来了；
  - 单品「分享图」按钮用的是不是当前生效的 data-theme（需求第 4 条：
    白色主题出白图、暗色主题出暗图）。

运行：python tools/verify_card_ui.py
截图落到 build/verify_card_ui/
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "verify_card_ui"
DATA = OUT / "data"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def post(base, path, obj):
    req = urllib.request.Request(
        base + path, method="POST",
        data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())


def upload(base, aid, pid):
    """真传一张图。product_id 必须走 multipart body（接口声明的是 Form）。"""
    import io
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (900, 700), (200, 55, 45))
    ImageDraw.Draw(im).ellipse([150, 100, 750, 600], fill=(248, 248, 252))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=90)

    b = b"--X" + os.urandom(4).hex().encode()
    body = io.BytesIO()
    body.write(b"--" + b + b'\r\nContent-Disposition: form-data; name="file";'
               b' filename="ui.jpg"\r\nContent-Type: application/octet-stream\r\n\r\n')
    body.write(buf.getvalue())
    body.write(b"\r\n--" + b + b"\r\n")
    body.write(b'Content-Disposition: form-data; name="product_id"\r\n\r\n')
    body.write(str(pid).encode())
    body.write(b"\r\n--" + b + b"--\r\n")

    req = urllib.request.Request(
        base + f"/api/albums/{aid}/images/single", method="POST",
        data=body.getvalue(),
        headers={"Content-Type": "multipart/form-data; boundary=" + b.decode()})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())


def close_card(pg):
    """用 closeDlg 关面板：比按 × 稳，不会因为遮罩层级/动画点空。"""
    pg.evaluate("closeDlg('mCard')")
    pg.wait_for_timeout(400)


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
    for _ in range(160):
        try:
            with urllib.request.urlopen(base + "/api/fx/health", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.25)

    try:
        print("== 准备数据 ==")
        aid = post(base, "/api/albums", {
            "name": "YOBIS 汽车照明 2026", "base_currency": "CNY",
            "rule_percent": 12})["album"]["id"]
        pids = []
        for name, sku, price in (("LED 前照灯 H4 远近光一体", "H4-6000K", 128000),
                                 ("LED 前照灯 H7", "H7-6000K", 138000),
                                 ("LED 雾灯 H11", "H11-FOG", 68000)):
            pids.append(post(base, f"/api/albums/{aid}/products",
                             {"name": name, "sku": sku,
                              "price_base_cents": price})["product"]["id"])
        # 第 4 个无名价的，用来验证「询价」在勾选和出图里都不炸
        pids.append(post(base, f"/api/albums/{aid}/products",
                         {"name": "雾灯黄金光（询价）", "sku": "H8-GOLD"
                          })["product"]["id"])
        up = upload(base, aid, pids[0])
        ck("准备：图挂到产品上", up.get("product_id") == pids[0], str(up)[:80])
        post(base, "/api/profiles", {"name": "潘俊杰", "title": "销售经理",
                                     "company": "YOBIS 车灯"})

        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            ctx = br.new_context(viewport={"width": 1440, "height": 940},
                                 device_scale_factor=2, locale="zh-CN")
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: errs.append("console:" + m.text)
                  if m.type == "error" else None)

            pg.goto(base + "/app", wait_until="networkidle")
            pg.wait_for_timeout(1000)

            # 进产品管理页：先回列表点画册卡片（工作页要先选中一本册）
            # 点左侧空白区，避免误触卡片里的「设」「删除」按钮。
            print("\n== 进入产品管理页 ==")
            pg.locator('.nav button[data-p="list"]').click()
            pg.wait_for_timeout(700)
            pg.locator(".card.cat").first.click(position={"x": 40, "y": 40})
            pg.wait_for_timeout(1500)
            ck("产品列表已渲染", pg.locator(".pti").count() == 4,
               str(pg.locator(".pti").count()))

            print("\n== 单品分享图：跟随当前主题 ==")
            ck("「分享图」按钮存在", pg.locator("#btnShareCard").count() == 1)
            pg.locator('.pti[data-pid="%d"]' % pids[0]).click()
            pg.wait_for_timeout(900)
            pg.locator("#btnShareCard").click()
            pg.wait_for_timeout(2500)
            ck("结果面板已打开", pg.locator("#mCard").is_visible())
            light_txt = pg.locator("#cardBody").inner_text()
            ck("面板显示浅色", "浅色" in light_txt, light_txt[:60].replace("\n", " | "))
            ck("面板有尺寸", "×" in light_txt)
            ck("面板有路径", "cards" in light_txt.lower(), "")
            pg.screenshot(path=str(OUT / "01-single-light.png"))

            # 关掉面板，切深色再出一张
            close_card(pg)
            pg.wait_for_timeout(400)
            pg.evaluate("setTheme('dark')")
            pg.wait_for_timeout(500)
            pg.locator("#btnShareCard").click()
            pg.wait_for_timeout(2500)
            dark_txt = pg.locator("#cardBody").inner_text()
            ck("面板显示深色（需求第 4 条）", "深色" in dark_txt,
               dark_txt[:60].replace("\n", " | "))
            ck("明暗两版是不同文件", light_txt != dark_txt)
            pg.screenshot(path=str(OUT / "02-single-dark.png"))
            pg.evaluate("setTheme('light')")
            pg.wait_for_timeout(400)
            close_card(pg)
            pg.wait_for_timeout(400)

            print("\n== 多选开关 ==")
            ck("「多选」按钮存在", pg.locator("#btnMulti").count() == 1)
            ck("多选工具条默认隐藏",
               not pg.locator("#multiRow").is_visible())
            ck("非多选时没有勾选框", pg.locator(".pti .pchk").count() == 0)

            pg.locator("#btnMulti").click()
            pg.wait_for_timeout(600)
            ck("按钮变成「退出多选」",
               pg.locator("#btnMulti").inner_text().strip() == "退出多选",
               pg.locator("#btnMulti").inner_text())
            ck("多选工具条出现", pg.locator("#multiRow").is_visible())
            ck("每行都长出勾选框", pg.locator(".pti .pchk").count() == 4,
               str(pg.locator(".pti .pchk").count()))
            ck("未勾选时按钮禁用", pg.locator("#multiGo").is_disabled())
            ck("未勾选时文案是「生成长图」",
               pg.locator("#multiGo").inner_text().strip() == "生成长图",
               pg.locator("#multiGo").inner_text())
            ck("提示是「勾选要分享的产品」",
               "勾选" in pg.locator("#multiHint").inner_text(),
               pg.locator("#multiHint").inner_text())
            pg.screenshot(path=str(OUT / "03-multi-on.png"))

            print("\n== 勾选：不能把右边详情页换掉 ==")
            keep_pid = pg.evaluate("curPid")
            pg.locator('.pti[data-pid="%d"]' % pids[0]).click()
            pg.wait_for_timeout(250)
            ck("第一行变成已选",
               pg.locator('.pti[data-pid="%d"]' % pids[0]).get_attribute("class").find("sel") >= 0)
            ck("勾选不改当前编辑产品", pg.evaluate("curPid") == keep_pid,
               f"{pg.evaluate('curPid')} vs {keep_pid}")
            ck("计数变 1", pg.locator("#multiGo").inner_text().strip() == "生成长图（1）",
               pg.locator("#multiGo").inner_text())
            ck("按钮解禁", not pg.locator("#multiGo").is_disabled())

            pg.locator('.pti[data-pid="%d"]' % pids[1]).click()
            pg.locator('.pti[data-pid="%d"]' % pids[3]).click()   # 询价那款
            pg.wait_for_timeout(350)
            ck("计数变 3", pg.locator("#multiGo").inner_text().strip() == "生成长图（3）",
               pg.locator("#multiGo").inner_text())
            ck("提示显示已选 3 项", "3" in pg.locator("#multiHint").inner_text(),
               pg.locator("#multiHint").inner_text())
            ck("三行都带 sel 类", pg.locator(".pti.sel").count() == 3,
               str(pg.locator(".pti.sel").count()))

            # 再点一次取消
            pg.locator('.pti[data-pid="%d"]' % pids[1]).click()
            pg.wait_for_timeout(250)
            ck("取消勾选计数回落 2",
               pg.locator("#multiGo").inner_text().strip() == "生成长图（2）",
               pg.locator("#multiGo").inner_text())
            pg.locator('.pti[data-pid="%d"]' % pids[1]).click()
            pg.wait_for_timeout(250)

            print("\n== 全选本页 / 取消全选 ==")
            ck("按钮初始是「全选本页」",
               pg.locator("#multiPageBtn").inner_text().strip() == "全选本页",
               pg.locator("#multiPageBtn").inner_text())
            pg.locator("#multiPageBtn").click()
            pg.wait_for_timeout(400)
            ck("全选后计数 4",
               pg.locator("#multiGo").inner_text().strip() == "生成长图（4）",
               pg.locator("#multiGo").inner_text())
            ck("全选后按钮变「取消全选」",
               pg.locator("#multiPageBtn").inner_text().strip() == "取消全选",
               pg.locator("#multiPageBtn").inner_text())
            pg.locator("#multiPageBtn").click()
            pg.wait_for_timeout(400)
            ck("取消全选后计数 0", pg.locator("#multiGo").is_disabled())
            ck("取消全选后勾选框都没了", pg.locator(".pti.sel").count() == 0)

            print("\n== 生成长图 ==")
            pg.locator('.pti[data-pid="%d"]' % pids[0]).click()
            pg.locator('.pti[data-pid="%d"]' % pids[1]).click()
            pg.locator('.pti[data-pid="%d"]' % pids[2]).click()
            pg.wait_for_timeout(350)
            pg.locator("#multiGo").click()
            pg.wait_for_timeout(4000)
            ck("长图结果面板已打开", pg.locator("#mCard").is_visible())
            ttl = pg.locator("#cardTitle").inner_text()
            ck("标题带款数", "3" in ttl, ttl)
            body = pg.locator("#cardBody").inner_text()
            ck("面板有尺寸", "×" in body, body[:70].replace("\n", " | "))
            ck("面板有体积", "KB" in body or "MB" in body, "")
            ck("文件名是多产品命名",
               "3" in body and ("清单" in body or "multi" in body.lower()),
               body[-80:].replace("\n", " | "))
            pg.screenshot(path=str(OUT / "04-multi-result.png"))

            print("\n== 退出多选：勾选要清空 ==")
            close_card(pg)
            pg.wait_for_timeout(400)
            pg.locator("#btnMulti").click()
            pg.wait_for_timeout(500)
            ck("按钮变回「多选」",
               pg.locator("#btnMulti").inner_text().strip() == "多选",
               pg.locator("#btnMulti").inner_text())
            ck("工具条收起", not pg.locator("#multiRow").is_visible())
            ck("勾选框消失", pg.locator(".pti .pchk").count() == 0)
            ck("内部勾选状态已清空",
               pg.evaluate("MULTI.order.length") == 0,
               str(pg.evaluate("MULTI.order.length")))
            # 再进多选：不该残留上次的勾选
            pg.locator("#btnMulti").click()
            pg.wait_for_timeout(400)
            ck("重新进入多选不残留勾选", pg.locator(".pti.sel").count() == 0)
            pg.locator("#btnMulti").click()
            pg.wait_for_timeout(300)

            print("\n== 无 JS 报错 ==")
            hard = [e for e in errs if "favicon" not in e]
            ck("页面无 JS 错误", not hard, str(hard[:3]))

            br.close()

        print("\n== 落盘产物 ==")
        cards = DATA / "cards"
        if cards.exists():
            for f in sorted(cards.glob("*.png")):
                print(f"  {f.name:34s} {f.stat().st_size // 1024:5d} KB")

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
