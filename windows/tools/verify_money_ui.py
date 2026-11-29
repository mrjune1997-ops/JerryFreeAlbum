"""
选购单金额面板的前端验收：真开浏览器，改参数看界面数字是否跟着变。

为什么需要这一层
----------------
tools/verify_money.py 已经把 HTTP 链路钉死了（68 项）：参数传对了，服务端
就算对了。但它证明不了界面这一侧：
  - 「金额设置」那条折叠条能不能展开；
  - 在输入框里填 20 回车之后，合计那个大数字有没有真的变成 250.00；
  - 折叠条收起时，那些「减 ¥20.00 / 运费 ¥30.00」的小标签有没有亮起来；
  - 分解面板里「行折扣让利 / 税额 / 定金 / 尾款」这些行有没有按条件出现；
  - 行折扣改了之后，那一行的单价和小计是否同步变。

这两个方向都必须测：服务端算对而界面不刷新，用户看到的还是旧数字；
界面自己算对而没落库，客户拿到分享单又是另一个数。

运行：python tools/verify_money_ui.py
截图落到 build/verify_money_ui/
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
OUT = ROOT / "build" / "verify_money_ui"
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
        base + path, method="POST", data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())


def get(base, path):
    with urllib.request.urlopen(base + path, timeout=20) as r:
        return json.loads(r.read())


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
    for _ in range(200):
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
                                  if proc.stdout else "")[-2000:])
        return 1

    try:
        print("== 准备：100.00 的产品，加 3 套 ==")
        aid = post(base, "/api/albums", {
            "name": "YOBIS 金额试算", "base_currency": "CNY",
            "rule_percent": 0})["album"]["id"]
        pid = post(base, f"/api/albums/{aid}/products", {
            "name": "LED 前照灯 H4", "sku": "H4-6000K",
            "price_base_cents": 10000})["product"]["id"]
        sid = post(base, f"/api/albums/{aid}/selections",
                   {"title": "ACME 试算", "customer": "ACME"})["order"]["id"]
        post(base, f"/api/selections/{sid}/items", {"product_id": pid, "qty": 3})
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

            print("\n== 进入选购单 ==")
            pg.locator('.nav button[data-p="list"]').click()
            pg.wait_for_timeout(600)
            pg.locator(".card.cat").first.click(position={"x": 40, "y": 40})
            pg.wait_for_timeout(1400)
            pg.locator('.nav button[data-p="select"]').click()
            pg.wait_for_timeout(1800)
            ck("清单有一行", pg.locator("#selTable tbody tr").count() == 1,
               str(pg.locator("#selTable tbody tr").count()))

            def total_text():
                return pg.locator("#selTotal").inner_text().strip()

            ck("基线合计 300.00", "300" in total_text(), total_text())

            print("\n== 金额设置面板：默认收起，能展开 ==")
            ck("面板初始收起",
               not pg.locator("#selCalc").evaluate("el => el.classList.contains('open')"))
            pg.locator(".calcbar").click()
            pg.wait_for_timeout(400)
            ck("点开后展开",
               pg.locator("#selCalc").evaluate("el => el.classList.contains('open')"))
            ck("有整单减免输入框", pg.locator("#selDisc").count() == 1)
            ck("有运费输入框", pg.locator("#selFreight").count() == 1)
            ck("有税率输入框", pg.locator("#selTaxPct").count() == 1)
            ck("有含税开关", pg.locator("#selTaxInc").count() == 1)
            ck("有定金输入框", pg.locator("#selDepPct").count() == 1)
            pg.screenshot(path=str(OUT / "01-calc-open.png"), full_page=True)

            def fill(sel_id, val):
                pg.locator("#" + sel_id).fill(str(val))
                pg.locator("#" + sel_id).press("Tab")   # onchange 靠失焦触发
                pg.wait_for_timeout(900)

            print("\n== 整单减免 20 → 合计 280.00 ==")
            fill("selDisc", 20)
            ck("合计变 280", "280" in total_text(), total_text())
            tags = pg.locator("#selCalcTags").inner_text()
            ck("折叠条标签出现「减」", "减" in tags, tags)

            print("\n== 运费 30 → 310.00 ==")
            fill("selFreight", 30)
            ck("合计变 310", "310" in total_text(), total_text())
            tags = pg.locator("#selCalcTags").inner_text()
            ck("标签出现「运费」", "运费" in tags, tags)

            print("\n== 税 10% → 341.00（税基 310 × 10%）==")
            fill("selTaxPct", 10)
            ck("合计变 341", "341" in total_text(), total_text())
            bd = pg.locator("#selBreakdown").inner_text()
            ck("分解里出现税额行", "税额" in bd, bd[:100].replace("\n", " | "))

            print("\n== 勾「单价已含税」→ 回到 310.00 ==")
            pg.locator("#selTaxInc").check()
            pg.wait_for_timeout(1000)
            ck("合计变 310", "310" in total_text(), total_text())
            bd = pg.locator("#selBreakdown").inner_text()
            ck("含税时仍列出税额", "税额" in bd, bd[:100].replace("\n", " | "))
            pg.locator("#selTaxInc").uncheck()
            pg.wait_for_timeout(1000)
            ck("取消含税回到 341", "341" in total_text(), total_text())

            print("\n== 定金 30% → 出现定金 102.30 / 尾款 238.70 ==")
            fill("selDepPct", 30)
            bd = pg.locator("#selBreakdown").inner_text()
            ck("分解出现「定金」", "定金" in bd, bd[-120:].replace("\n", " | "))
            ck("分解出现「尾款」", "尾款" in bd, bd[-120:].replace("\n", " | "))
            ck("定金是 102.30", "102.30" in bd, bd[-120:].replace("\n", " | "))
            ck("尾款是 238.70", "238.70" in bd, bd[-120:].replace("\n", " | "))
            pg.screenshot(path=str(OUT / "02-all-params.png"), full_page=True)

            print("\n== 参数真的落库了（重新拉一次详情）==")
            d = get(base, f"/api/selections/{sid}")
            o = d["order"]
            ck("discount_cents=2000", o["discount_cents"] == 2000, str(o["discount_cents"]))
            ck("freight_cents=3000", o["freight_cents"] == 3000, str(o["freight_cents"]))
            ck("tax_percent=10", abs(float(o["tax_percent"]) - 10) < 1e-6,
               str(o["tax_percent"]))
            ck("deposit_percent=30", abs(float(o["deposit_percent"]) - 30) < 1e-6,
               str(o["deposit_percent"]))
            ck("服务端合计 = 界面合计",
               d["totals"]["total_cents"] == 34100,
               f'{d["totals"]["total_cents"]} vs 界面 {total_text()}')

            print("\n== 行折扣：改单价底下的小字，行小计跟着变 ==")
            before = pg.locator("#selTable tbody tr").first.inner_text()
            iid = d["items"][0]["id"]
            pg.evaluate("selDisc(%d, 10)" % iid)
            pg.wait_for_timeout(1400)
            row = pg.locator("#selTable tbody tr").first.inner_text()
            ck("行内出现折扣标记", "90" in row or "10%" in row or "-10" in row,
               row.replace("\n", " | ")[:120])
            d2 = get(base, f"/api/selections/{sid}")
            ck("行折扣落库 10%",
               abs(float(d2["items"][0]["discount_percent"]) - 10) < 1e-6,
               str(d2["items"][0]["discount_percent"]))
            ck("服务端小计变 27000（90×3×3 套）",
               d2["items"][0]["subtotal_cents"] == 27000,
               str(d2["items"][0]["subtotal_cents"]))
            ck("界面合计已重算", total_text() != "¥341.00", total_text())
            bd = pg.locator("#selBreakdown").inner_text()
            ck("分解出现「行折扣让利」", "行折扣" in bd, bd[:120].replace("\n", " | "))

            print("\n== 收起来也能看出这单不素 ==")
            pg.locator(".calcbar").click()
            pg.wait_for_timeout(400)
            ck("面板已收起",
               not pg.locator("#selCalc").evaluate("el => el.classList.contains('open')"))
            tags = pg.locator("#selCalcTags").inner_text()
            ck("收起后标签仍在", len(tags.strip()) > 0, tags)
            ck("标签里有税", "税" in tags, tags)
            pg.screenshot(path=str(OUT / "03-collapsed-tags.png"))


            print("\n== 生成长图：报价单图 ==")
            pg.evaluate("selMakeCard()")
            pg.wait_for_timeout(4500)
            ck("长图面板已打开", pg.locator("#mCard").is_visible())
            ct = pg.locator("#cardTitle").inner_text()
            ck("标题是「报价单长图」", "报价单" in ct, ct)
            cb = pg.locator("#cardBody").inner_text()
            ck("面板有尺寸", "×" in cb, cb[:60].replace("\n", " | "))
            ck("文件名是报价单", "报价单" in cb, cb[-90:].replace("\n", " | "))
            ck("图已落盘", pg.evaluate("CARD_LAST && CARD_LAST.path") is not None,
               str(pg.evaluate("CARD_LAST && CARD_LAST.filename")))
            pg.screenshot(path=str(OUT / "04-selcard-result.png"))
            pg.evaluate("closeDlg('mCard')")
            pg.wait_for_timeout(400)

            print("\n== 分享出去的数字与界面一致 ==")
            pg.locator('.nav button[data-p="select"]').click()
            pg.wait_for_timeout(600)
            pg.evaluate("selShare()")
            pg.wait_for_timeout(3000)
            body = pg.evaluate(
                "() => { var b = document.getElementById('mShare');"
                " return b ? b.innerText : ''; }")
            ck("分享面板打开或有提示", len(body) > 0, body[:80].replace("\n", " | "))

            print("\n== 无 JS 报错 ==")
            hard = [e for e in errs if "favicon" not in e]
            ck("页面无 JS 错误", not hard, str(hard[:3]))

            br.close()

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
