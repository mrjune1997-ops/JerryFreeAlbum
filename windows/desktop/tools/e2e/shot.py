"""浏览器冒烟：图片位 + 型号名称 + 选购单。

前置：
    set FREE_ALBUM_DATA=G:\\画册\\windows\\build\\_e2e
    python desktop\\tools\\e2e\\seed.py
    python -m uvicorn server.fx_api:app --port 8799
跑法：
    python desktop\\tools\\e2e\\shot.py
截图落在 build/e2e-shots/，页面错误与关键断言打到 stdout。
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
BASE = "http://127.0.0.1:8799/app"
OUT = ROOT / "build" / "e2e-shots"
OUT.mkdir(parents=True, exist_ok=True)

errs = []


def shot(pg, name):
    pg.screenshot(path=str(OUT / f"{name}.png"))
    print("shot:", name)


def main():
    # 一张待上传的图，模拟用户从本地选一张
    up = OUT / "upload.jpg"
    Image.new("RGB", (700, 700), (20, 120, 220)).save(up, "JPEG")

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1500, "height": 940}, locale="zh-CN")
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text)
              if m.type == "error" else None)

        pg.goto(BASE, wait_until="domcontentloaded")
        pg.wait_for_selector(".nav button[data-p='list']", timeout=20000)
        pg.wait_for_selector("#albumGrid .card.cat", timeout=15000)
        pg.wait_for_timeout(700)
        shot(pg, "01-list")

        # 打开画册 → 产品页
        pg.click("#albumGrid .card.cat")
        pg.wait_for_selector("#p-work.on", timeout=8000)
        pg.wait_for_selector("#slotGrid .slot", timeout=8000)
        pg.wait_for_timeout(900)
        shot(pg, "02-work-slots")

        filled = pg.eval_on_selector_all("#slotGrid .slot:not(.add)", "els=>els.length")
        empty = pg.eval_on_selector_all("#slotGrid .slot.add", "els=>els.length")
        print("slots filled/empty:", filled, empty)

        # 通过隐藏 input 模拟「点 ＋ 选了一张图」
        before = filled
        pg.set_input_files("#slotPickInput", str(up))
        pg.wait_for_timeout(1600)
        after = pg.eval_on_selector_all("#slotGrid .slot:not(.add)", "els=>els.length")
        print("upload added:", before, "->", after)
        shot(pg, "03-slot-uploaded")

        # 新建产品：建完应立刻选中它，右栏直接就是它的图片位
        pg.click("#btnAddProd")
        pg.wait_for_timeout(1100)
        print("new product selected:", pg.evaluate("curPid"),
              "| empty slots:",
              pg.eval_on_selector_all("#slotGrid .slot.add", "e=>e.length"),
              "| title:", pg.inner_text("#galTitle"))
        shot(pg, "03b-new-product")

        # 切到带型号的产品，检查名称输入
        pg.click("#plistBody .pti:has-text('汽车大灯')")
        pg.wait_for_timeout(700)
        names = pg.eval_on_selector_all(
            "#varList .varname input", "els=>els.map(e=>e.value)")
        print("variant names:", names)
        shot(pg, "04-variants")

        # 改一个型号名称（失焦提交）
        if names:
            box = pg.query_selector("#varList .varname input")
            box.fill("LED 远光 6500K 高亮")
            box.press("Tab")
            pg.wait_for_timeout(900)
            print("name saved:",
                  pg.eval_on_selector("#varList .varname input", "e=>e.value"))

        # 选购单页
        pg.click(".nav button[data-p='select']")
        pg.wait_for_selector("#p-select.on", timeout=6000)
        pg.wait_for_timeout(1200)
        shot(pg, "05-select")
        print("total:", pg.inner_text("#selTotal"))

        # 加一个型号，验证实时小计与总价变化
        pg.click(".selrow:has-text('汽车大灯') .varchip")
        pg.wait_for_timeout(1000)
        print("after add total:", pg.inner_text("#selTotal"),
              "| rows:", pg.eval_on_selector_all("#selTable tbody tr", "e=>e.length"))
        shot(pg, "06-select-added")

        # 改数量（第一行）
        inp = pg.query_selector("#selTable tbody tr .qty input")
        inp.fill("20")
        inp.press("Tab")
        pg.wait_for_timeout(900)
        print("after qty total:", pg.inner_text("#selTotal"))

        # 汇总表格
        pg.click("text=汇总表格")
        pg.wait_for_selector("#mSelSum.on", timeout=5000)
        pg.wait_for_timeout(500)
        shot(pg, "07-summary")
        print("summary total:", pg.inner_text(".sumtab tfoot .amt"),
              "| list total:", pg.inner_text("#selTotal"))
        pg.click("#mSelSum .dlg-x")
        pg.wait_for_timeout(300)

        # 分享
        pg.click("text=分享给客户")
        pg.wait_for_selector("#mShare.on", timeout=8000)
        pg.wait_for_timeout(600)
        shot(pg, "08-share")
        print("share path:", pg.inner_text("#sharePath"))

        b.close()

    print("errors:", errs[:8])
    return 0 if not errs else 1


if __name__ == "__main__":
    sys.exit(main())
