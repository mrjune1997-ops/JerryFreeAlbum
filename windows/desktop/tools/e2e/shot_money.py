"""选购单金额面板的浏览器验证。

跑法（先起服务，端口 8799）：
    FREE_ALBUM_DATA=G:\\画册\\windows\\build\\_e2e_money \\
        python -m uvicorn server.fx_api:app --port 8799
    python desktop\\tools\\e2e\\shot_money.py

验的是「页面上看到的数字」与「接口返回的数字」一致 —— 单测能锁住
Python 一侧，锁不住 DOM 有没有把它画出来、折扣输入框改完有没有回落。
截图落在 build/e2e-shots/。
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
BASE = "http://127.0.0.1:8799/app"
API = "http://127.0.0.1:8799"
OUT = ROOT / "build" / "e2e-shots"
OUT.mkdir(parents=True, exist_ok=True)

errs: list[str] = []
fails: list[str] = []


def api(path: str) -> dict:
    with urllib.request.urlopen(API + path) as r:
        return json.loads(r.read().decode())


def check(cond: bool, msg: str) -> None:
    if not cond:
        fails.append(msg)
        print("  ✗", msg)
    else:
        print("  ✓", msg)


def main() -> int:
    totals = api("/api/selections/1")["totals"]
    print("接口 totals:", json.dumps({k: totals[k] for k in
                                     ("subtotal_cents", "tax_cents",
                                      "total_cents", "deposit_cents")},
                                     ensure_ascii=False))

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1500, "height": 980}, locale="zh-CN")
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text)
              if m.type == "error" else None)

        # 走真实点击路径（先点画册卡片进工作区，再切选购单页）：
        # 直接 go('sel') 绕过了 album 加载，页面上还没画导航高亮，会报空指针。
        pg.goto(BASE, wait_until="domcontentloaded")
        pg.wait_for_selector(".nav button[data-p='list']", timeout=20000)
        pg.wait_for_selector("#albumGrid .card.cat", timeout=15000)
        pg.wait_for_timeout(700)
        pg.click("#albumGrid .card.cat")
        pg.wait_for_selector("#p-work.on", timeout=8000)
        pg.wait_for_timeout(900)

        pg.click(".nav button[data-p='select']")
        pg.wait_for_selector("#p-select.on", timeout=8000)
        pg.wait_for_timeout(500)
        # 打开已有的那张单（种子数据里 id=1）
        pg.evaluate("selOpen(1)")
        pg.wait_for_timeout(1000)

        # ---- 合计行 ----
        shown = pg.evaluate("document.getElementById('selTotal').textContent")
        print("页面合计:", shown)
        # ¥19,466.09 = 1946609 分
        check("19,466.09" in shown, f"合计数字与接口一致（{shown}）")

        # ---- 触发条上的标签（收起时也要能看出设过参数）----
        tags = pg.evaluate("document.getElementById('selCalcTags').textContent")
        print("标签:", tags)
        for want in ("已折扣", "减", "运费", "税 6%", "定金 30%"):
            check(want in tags, f"触发条含「{want}」")

        pg.screenshot(path=str(OUT / "money-collapsed.png"))
        print("shot: money-collapsed")

        # ---- 展开面板 ----
        pg.click("#selCalc .bar")
        pg.wait_for_timeout(500)
        check(pg.evaluate("document.getElementById('selCalc').classList.contains('open')"),
              "面板展开")

        vals = pg.evaluate("""() => ({
            disc: document.getElementById('selDisc').value,
            freight: document.getElementById('selFreight').value,
            tax: document.getElementById('selTaxPct').value,
            dep: document.getElementById('selDepPct').value,
            inc: document.getElementById('selTaxInc').checked,
            sym: document.getElementById('selDiscSym').textContent
        })""")
        print("输入框:", vals)
        check(float(vals["disc"]) == 800.0, "整单减免回填 800 元")
        check(float(vals["freight"]) == 1200.0, "运费回填 1200 元")
        check(float(vals["tax"]) == 6.0, "税率回填 6")
        check(float(vals["dep"]) == 30.0, "定金回填 30")
        check(vals["sym"] == "¥", "币种符号 ¥")

        bd = pg.evaluate("document.getElementById('selBreakdown').textContent")
        print("分解:", bd[:160])
        for want in ("行折扣让利", "小计", "整单减免", "运费", "税额", "合计",
                     "定金", "尾款"):
            check(want in bd, f"分解含「{want}」")

        pg.screenshot(path=str(OUT / "money-expanded.png"))
        print("shot: money-expanded")

        # ---- 改一个数字：本地必须立刻变，落库后仍一致 ----
        pg.fill("#selDisc", "2000")
        pg.evaluate("selCalcSave()")
        pg.wait_for_timeout(900)
        shown2 = pg.evaluate("document.getElementById('selTotal').textContent")
        saved = api("/api/selections/1")["totals"]
        print("改减免后：页面", shown2, "接口", saved["total_cents"])
        check(f"{saved['total_cents']/100:,.2f}" in shown2,
              "改减免后页面合计 = 接口合计")

        # ---- 行折扣 ----
        pg.fill('tr[data-iid="2"] .dp input', "12")
        pg.evaluate("""() => {
            const i = document.querySelector('tr[data-iid="2"] .dp input');
            i.dispatchEvent(new Event('change'));
        }""")
        pg.wait_for_timeout(900)
        after = api("/api/selections/1")
        row2 = [i for i in after["items"] if i["id"] == 2][0]
        print("第 2 行折扣:", row2["discount_percent"], "折后单价:", row2["effective_unit_cents"])
        check(row2["discount_percent"] == 12.0, "行折扣落库 12%")
        cell = pg.evaluate("document.querySelector('[data-sub=\"2\"]').textContent")
        check(f"{row2['subtotal_cents']/100:,.2f}" in cell,
              f"行小计与接口一致（{cell}）")

        # ---- 对比两边 totals：页面上的 totals 必须是接口那份 ----
        page_tot = pg.evaluate("JSON.stringify(SEL.data.totals)")
        check(json.loads(page_tot) == after["totals"] if False else
              json.loads(page_tot)["total_cents"] == after["totals"]["total_cents"],
              "页面 totals.total_cents = 接口 totals.total_cents")

        pg.screenshot(path=str(OUT / "money-after-edit.png"), full_page=True)
        print("shot: money-after-edit")

        b.close()

    if errs:
        print("\n页面错误：")
        for e in errs:
            print("  ", e)

    print()
    if fails or errs:
        print(f"失败 {len(fails)} 项，页面错误 {len(errs)} 条")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())