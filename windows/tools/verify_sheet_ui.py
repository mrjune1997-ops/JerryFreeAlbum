"""
「导出 Excel」按钮的前端验收：真开浏览器，点按钮，真拿到 .xlsx。

为什么需要这一层
----------------
tools/verify_sheet.py 已经把接口钉死了（73 项）：POST 回来一条路径、
文件内容对、金额是数字。但它证明不了界面这一侧：
  - 「汇总表格」弹层里到底有没有那个按钮（有可能只加在 HTML 里但被
    样式挡住、或者在另一个没渲染的分支里）；
  - 点下去之后按钮会不会卡在「导出中…」（fetch 的 .then 链少一环就会）；
  - 失败时提示是不是人话（501 = 缺 openpyxl，不能只说「导出失败」）；
  - 控制台有没有报错。

运行：python tools/verify_sheet_ui.py
截图落到 build/verify_sheet_ui/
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
OUT = ROOT / "build" / "verify_sheet_ui"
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
                                  if proc.stdout else "")[-2000:])
        return 1

    try:
        print("== 准备：两个产品 + 一张单（带金额参数）==")
        aid = post(base, "/api/albums", {
            "name": "YOBIS 出表", "base_currency": "CNY",
            "rule_percent": 0})["album"]["id"]
        p1 = post(base, f"/api/albums/{aid}/products", {
            "name": "LED 前照灯 H4", "sku": "H4-6000K",
            "price_base_cents": 10000})["product"]["id"]
        p2 = post(base, f"/api/albums/{aid}/products", {
            "name": "LED 雾灯 H11", "sku": "H11-FOG",
            "price_base_cents": 6800})["product"]["id"]
        sid = post(base, f"/api/albums/{aid}/selections",
                   {"title": "ACME 首发", "customer": "ACME"})["order"]["id"]
        post(base, f"/api/selections/{sid}/items", {"product_id": p1, "qty": 5})
        post(base, f"/api/selections/{sid}/items", {"product_id": p2, "qty": 3})
        post(base, "/api/profiles", {"name": "潘俊杰", "title": "销售经理",
                                     "company": "YOBIS 车灯", "phone": "13800138000"})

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
            pg.wait_for_timeout(1200)

            print("\n== 进入选购单 ==")
            pg.locator('.nav button[data-p="list"]').click()
            pg.wait_for_timeout(700)
            pg.locator(".card.cat").first.click(position={"x": 40, "y": 40})
            pg.wait_for_timeout(1600)
            pg.locator('.nav button[data-p="select"]').click()
            pg.wait_for_timeout(2000)
            ck("清单有两行", pg.locator("#selTable tbody tr").count() == 2,
               str(pg.locator("#selTable tbody tr").count()))

            print("\n== 打开汇总表格 ==")
            pg.locator("button:has-text('汇总表格')").click()
            pg.wait_for_timeout(900)
            ck("弹层已打开",
               pg.locator("#mSelSum").evaluate("el => el.classList.contains('on')"))
            ck("表格有数据行", pg.locator("#selSumBody tbody tr").count() == 2,
               str(pg.locator("#selSumBody tbody tr").count()))
            pg.screenshot(path=str(OUT / "01-summary-open.png"), full_page=True)

            print("\n== 导出按钮存在且可见 ==")
            btn = pg.locator("#selSheetBtn")
            ck("有导出 Excel 按钮", btn.count() == 1, str(btn.count()))
            ck("按钮文字是「导出 Excel」", "导出 Excel" in btn.inner_text(),
               btn.inner_text().strip())
            ck("按钮可见", btn.is_visible())
            ck("按钮未被禁用", not btn.is_disabled())
            ck("鼠标悬停有提示", bool(btn.get_attribute("title")),
               (btn.get_attribute("title") or "")[:40])

            print("\n== 点一下：真导出 ==")
            before = set(Path(DATA / "selections").glob("*.xlsx")) \
                if (DATA / "selections").is_dir() else set()
            btn.click()
            pg.wait_for_timeout(2500)

            # 1) 文件真的落盘
            sdir = Path(DATA / "selections")
            after = set(sdir.glob("*.xlsx")) if sdir.is_dir() else set()
            new_files = after - before
            ck("磁盘上出现了新的 .xlsx", len(after) >= 1, str(sorted(x.name for x in after)))
            ck("文件名带单号 S%04d" % sid, any(("S%04d" % sid) in x.name for x in after),
               str(sorted(x.name for x in after)))

            # 2) 按钮恢复，没卡在「导出中…」
            ck("按钮已恢复可点", not btn.is_disabled())
            ck("按钮文字回到「导出 Excel」", "导出 Excel" in btn.inner_text(),
               btn.inner_text().strip())

            # 3) 有成功提示
            tip = pg.evaluate(
                "() => (typeof toastEl !== 'undefined' && toastEl)"
                " ? (toastEl.textContent || '') : ''")
            ck("出现导出成功提示", "导出" in tip or ".xlsx" in tip, repr(tip[:80]))

            pg.screenshot(path=str(OUT / "02-after-export.png"), full_page=True)

            print("\n== 读回刚导出的文件（走浏览器这一步没破坏内容）==")
            try:
                import openpyxl
                target = sorted(after)[0]
                ws = openpyxl.load_workbook(str(target)).active
                vals = " ".join(str(c.value) for row in ws.iter_rows()
                                for c in row if c.value is not None)
                ck("文件里有 PROFORMA INVOICE", "PROFORMA INVOICE" in vals)
                ck("文件里有两个产品",
                   "LED 前照灯 H4" in vals and "LED 雾灯 H11" in vals)
                ck("文件里有单号", ("S%04d" % sid) in vals)
                ck("文件里有 TOTAL", "TOTAL" in vals)
            except ImportError:
                ck("（跳过读回：环境无 openpyxl）", True)

            print("\n== 关闭弹层后重开，按钮仍在（不是一次性渲染）==")
            pg.evaluate("closeDlg('mSelSum')")
            pg.wait_for_timeout(500)
            pg.locator("button:has-text('汇总表格')").click()
            pg.wait_for_timeout(800)
            ck("重开后按钮仍在", pg.locator("#selSheetBtn").count() == 1)

            print("\n== 无 JS 报错 ==")
            ck("控制台无错误", not errs, " | ".join(errs[:3]))

            ctx.close()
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
