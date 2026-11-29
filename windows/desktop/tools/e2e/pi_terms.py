"""
PI 条款与收款信息的端到端验证。

验证什么
--------
1. 身份弹窗里能填这七项，保存后读回来一致（PATCH 的「空串 = 清掉」语义）
2. 导出的 Excel 里两栏都印在合计下面
3. 全部留空时 PI 上不出现这两栏（自提、现款单子不该有空白账户）
4. 只填部分字段时，空标签不印

为什么必须走界面
----------------
后端单测（test_sheet.py）直接调 sheet.build，绕过了前端。
而这次改动最容易错的地方正是前端：回填少写一个键 = 编辑时那个框空白，
保存后原值被静默清掉 —— 用户不会发现，直到客户的 PI 上账户是空的。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(r"G:/画册/windows")
sys.path.insert(0, str(ROOT))

DATA = ROOT / "build" / "_e2e_pi"
PORT = 8821
BASE = f"http://127.0.0.1:{PORT}"

_fails: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> None:
    print(("  OK   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        _fails.append(name)


def post(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def patch(path: str, body: dict) -> dict:
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="PATCH")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=60) as r:
        return json.loads(r.read())


def main() -> int:
    if DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir(parents=True)
    env = dict(os.environ)
    env["FREE_ALBUM_DATA"] = str(DATA)

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--port", str(PORT), "--log-level", "warning"],
        cwd=str(ROOT), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(80):
        time.sleep(0.5)
        try:
            urllib.request.urlopen(BASE + "/api/health", timeout=2)
            break
        except Exception:
            pass

    try:
        # ---------- 造数据
        a = post("/api/albums", {"name": "示例车灯目录 2027",
                                 "base_currency": "USD", "rule_percent": 15})
        aid = a["album"]["id"]
        p = post(f"/api/albums/{aid}/products",
                 {"sku": "FL-200", "name": "LED Flood Light FL-200",
                  "category": "Flood Light", "price_base_cents": 18800})
        pid = p["product"]["id"]
        sid = post(f"/api/albums/{aid}/selections",
                   {"title": "ACME 首批",
                    "customer": "ACME Trading Sdn Bhd"})["order"]["id"]
        post(f"/api/selections/{sid}/items",
             {"product_id": pid, "qty": 12, "unit": "pcs"})
        patch(f"/api/selections/{sid}", {"tax_percent": 6, "deposit_percent": 30})

        # ---------- 1. 后端：留空时 PI 没有那两栏
        before = post(f"/api/selections/{sid}/sheet", {})
        chk("留空时导出成功", before.get("ok") is True, before.get("path", ""))

        from openpyxl import load_workbook
        ws = load_workbook(before["path"]).active
        vals = " ".join(str(c.value) for row in ws.iter_rows()
                        for c in row if c.value is not None)
        chk("留空时不印条款栏", "Terms & payment" not in vals)
        chk("留空时不印账户栏", "Bank details" not in vals)

        # ---------- 2. 建身份并填满七项
        prof = post("/api/profiles", {
            "name": "潘俊杰", "title": "Sales Director",
            "company": "SAMPLE LIGHTING CO., LTD.",
            "phone": "+86 138 0000 0000", "whatsapp": "+86 138 0000 0000",
            "email": "sales@example.com",
            "pay_terms": "30% deposit, balance before shipment",
            "lead_time": "15 days after deposit",
            "validity": "30 days from issue",
            "bank_name": "Bank of China, Shenzhen Branch",
            "bank_account": "7623 4500 1122 3344",
            "bank_account_name": "SAMPLE LIGHTING CO., LTD.",
            "bank_swift": "BKCHCNBJ45A",
            "is_default": True})
        pid_p = prof["profile"]["id"]
        chk("身份建成功且 has_bank=true", prof["profile"]["has_bank"] is True,
            str(prof["profile"].get("bank_name")))

        # ---------- 3. 导出：两栏都在合计下面
        after = post(f"/api/selections/{sid}/sheet", {})
        ws = load_workbook(after["path"]).active
        rowmap = {}
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str):
                    rowmap.setdefault(c.value.strip(), c.row)
        vals = " ".join(str(c.value) for row in ws.iter_rows()
                        for c in row if c.value is not None)

        chk("导出后印出条款栏", "Terms & payment" in vals)
        chk("导出后印出账户栏", "Bank details" in vals)
        chk("条款文案完整", "30% deposit, balance before shipment" in vals)
        chk("账号完整", "7623 4500 1122 3344" in vals)
        chk("SWIFT 完整", "BKCHCNBJ45A" in vals)

        total_row = next((r for k, r in rowmap.items() if k.startswith("TOTAL")), 0)
        chk("条款栏在合计下面",
            rowmap.get("Terms & payment", 0) > total_row,
            f'total@{total_row} terms@{rowmap.get("Terms & payment")}')
        chk("账户栏在合计下面",
            rowmap.get("Bank details", 0) > total_row)

        # ---------- 4. PATCH 语义：只改一项不动别的
        r = patch(f"/api/profiles/{pid_p}", {"bank_swift": "BKCHCNBJ999"})
        chk("改 SWIFT 后其它字段还在",
            r["profile"]["bank_name"] == "Bank of China, Shenzhen Branch"
            and r["profile"]["pay_terms"].startswith("30% deposit"))

        # 空串 = 清掉
        r = patch(f"/api/profiles/{pid_p}", {"bank_swift": ""})
        chk("空串能清掉 SWIFT", r["profile"]["bank_swift"] == "")
        chk("清掉 SWIFT 后仍有银行信息", r["profile"]["has_bank"] is True)

        # ---------- 5. 只剩银行名时，账号标签不印
        patch(f"/api/profiles/{pid_p}", {
            "pay_terms": "", "lead_time": "", "validity": "",
            "bank_account": "", "bank_account_name": "", "bank_swift": ""})
        r2 = post(f"/api/selections/{sid}/sheet", {})
        vals = " ".join(str(c.value) for row in load_workbook(r2["path"]).active.iter_rows()
                        for c in row if c.value is not None)
        chk("只剩银行名时仍印账户栏", "Bank details" in vals)
        chk("没填账号时不印 Account No.", "Account No." not in vals)
        chk("没填 SWIFT 时不印 SWIFT", "SWIFT" not in vals)
        chk("条款全空时不印条款栏", "Terms & payment" not in vals)

        # ---------- 6. 界面：弹窗能填能回填
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            pg = b.new_page(viewport={"width": 1440, "height": 900})
            pg.goto(BASE + "/app", wait_until="domcontentloaded")
            pg.wait_for_selector("#albumGrid .card.cat", timeout=25000)

            # 回填：打开已有身份，七个框都应是刚才的值。
            # 走真实点击（.nav button[data-p=set]）而不是 go('set')：
            # go() 不是公开入口，直接调会踩到未初始化的页面元素。
            pg.click(".nav button[data-p='set']")
            pg.wait_for_selector("#p-set.on", timeout=8000)
            pg.wait_for_timeout(600)
            # 用 onclick 属性定位而不是按钮文案：按钮文字会跟着界面语言变，
            # 找「编辑」在英文界面下必然超时。
            pg.click("#profList button[onclick^='openProfile']")
            pg.wait_for_selector("#mProf.on", timeout=8000)
            got = pg.evaluate("""() => ({
              bank: document.getElementById('profBankName').value,
              terms: document.getElementById('profPayTerms').value,
              swift: document.getElementById('profBankSwift').value
            })""")
            chk("弹窗回填银行名", got["bank"] == "Bank of China, Shenzhen Branch",
                got["bank"])
            chk("弹窗回填 SWIFT（已清空应为空）", got["swift"] == "", got["swift"])

            # 写入新值并保存
            pg.fill("#profBankSwift", "BKCHCNBJ777")
            pg.fill("#profPayTerms", "T/T in advance")
            pg.click("#mProf .btn.pri")
            pg.wait_for_timeout(1800)

            saved = get("/api/profiles")["profiles"][0]
            chk("界面保存的 SWIFT 落库", saved["bank_swift"] == "BKCHCNBJ777",
                saved["bank_swift"])
            chk("界面保存的条款落库", saved["pay_terms"] == "T/T in advance",
                saved["pay_terms"])
            chk("界面保存没清掉银行名",
                saved["bank_name"] == "Bank of China, Shenzhen Branch",
                saved["bank_name"])

            pg.screenshot(path=str(ROOT / "build" / "e2e-shots" / "prof-pi.png"))
            b.close()

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    print()
    if _fails:
        print(f"FAILED {len(_fails)}: " + ", ".join(_fails))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
