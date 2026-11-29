"""
Excel（PI 表格）导出的端到端验收：真起服务 → 真导一份 xlsx → 逐格读回核对。

为什么还要这一层
----------------
server/test_sheet.py 直接调 sheet.build()，证明「给了 data 就能出对表」。
但它证明不了两件事：
  1. POST /api/selections/{id}/sheet 这条路由真的挂着、真的把 detail 传对了；
  2. 导出的文件在「真落盘 + 真被 Excel 读回」之后，格式仍然成立
     （合并单元格、数字格式这类东西写错时 openpyxl 不报错，
       只有读回来数单元格才发现）。

所以这里用一笔能手算的账，逐格核对：
  单价 100.00 × 5   = 500.00
  单价  68.00 × 3   = 204.00
  小计             = 704.00
  整单减免 20.00    → 684.00
  运费 30.00        → 714.00（税基）
  税 10%            → 71.40 → 合计 785.40
  定金 30%          → 235.62 / 尾款 549.78

运行：python tools/verify_sheet.py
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
OUT = ROOT / "build" / "verify_sheet"
DATA = OUT / "data"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def http(url, method="GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, method=method, data=data,
        headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body or b"{}")
        except Exception:
            return e.code, {"raw": body.decode("utf-8", "replace")}


def rows_of(ws):
    """[(行号, [值...])]，只保留有内容的行，便于逐行打印核对。"""
    out = []
    for row in ws.iter_rows():
        vals = [c.value for c in row]
        if any(v is not None for v in vals):
            out.append((row[0].row, vals))
    return out


def main():
    try:
        import openpyxl
    except ImportError:
        print("缺 openpyxl：python -m pip install openpyxl")
        return 2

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
        out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
        print("服务没起来：\n" + out[-3000:])
        return 1

    try:
        print("== 准备：一本册 + 两个产品 + 一个身份 + 一张单 ==")
        st, j = http(base + "/api/albums", "POST", {
            "name": "YOBIS 出表册", "base_currency": "CNY", "rule_percent": 0})
        ck("建册 200", st == 200, str(st))
        aid = j["album"]["id"]

        st, j = http(base + f"/api/albums/{aid}/products", "POST", {
            "name": "LED 前照灯 H4", "sku": "H4-6000K",
            "price_base_cents": 10000})
        ck("建产品 1 200", st == 200, str(st))
        p1 = j["product"]["id"]

        st, j = http(base + f"/api/albums/{aid}/products", "POST", {
            "name": "LED 雾灯 H11", "sku": "H11-FOG",
            "price_base_cents": 6800})
        ck("建产品 2 200", st == 200, str(st))
        p2 = j["product"]["id"]

        st, j = http(base + "/api/profiles", "POST", {
            "name": "潘俊杰", "title": "销售经理", "company": "YOBIS 车灯",
            "phone": "13800138000", "whatsapp": "8613800138000",
            "email": "sales@yobis.example"})
        ck("建身份 200", st == 200, str(st))

        st, j = http(base + f"/api/albums/{aid}/selections", "POST",
                     {"title": "ACME 首发", "customer": "ACME Trading Ltd."})
        ck("建单 200", st == 200, str(st))
        sid = j["order"]["id"]

        st, j = http(base + f"/api/selections/{sid}/items", "POST",
                     {"product_id": p1, "qty": 5})
        ck("加明细 1 200", st == 200, str(st))
        st, j = http(base + f"/api/selections/{sid}/items", "POST",
                     {"product_id": p2, "qty": 3})
        ck("加明细 2 200", st == 200, str(st))

        st, _ = http(base + f"/api/selections/{sid}", "PATCH", {
            "discount_cents": 2000, "freight_cents": 3000,
            "tax_percent": 10, "deposit_percent": 30})
        ck("设金额参数 200", st == 200, str(st))

        _, detail = http(base + f"/api/selections/{sid}")
        t = detail["totals"]
        ck("小计 70400", t["subtotal_cents"] == 70400, str(t["subtotal_cents"]))
        ck("减免后 68400", t["after_discount_cents"] == 68400,
           str(t["after_discount_cents"]))
        ck("税基 71400", t["taxable_cents"] == 71400, str(t["taxable_cents"]))
        ck("税额 7140", t["tax_cents"] == 7140, str(t["tax_cents"]))
        ck("合计 78540", t["total_cents"] == 78540, str(t["total_cents"]))
        ck("定金 23562", t["deposit_cents"] == 23562, str(t["deposit_cents"]))
        ck("尾款 54978", t["balance_cents"] == 54978, str(t["balance_cents"]))

        print("\n== 导出 ==")
        st, j = http(base + f"/api/selections/{sid}/sheet", "POST", {})
        ck("导出 200", st == 200, str(st))
        if st != 200:
            print(json.dumps(j, ensure_ascii=False)[:1200])
            raise SystemExit(1)

        path = Path(j["path"])
        ck("文件存在", path.is_file(), str(path))
        ck("返回 rows == 明细条数 2", j.get("rows") == 2, str(j.get("rows")))
        ck("返回 total_cents == 78540", j.get("total_cents") == 78540,
           str(j.get("total_cents")))
        ck("返回币种 CNY", j.get("currency") == "CNY", str(j.get("currency")))
        ck("文件名叫 PI_xxx.xlsx", j["filename"].startswith("PI_")
           and j["filename"].endswith(".xlsx"), j["filename"])
        ck("文件大小 > 4KB", j["size_bytes"] > 4096, str(j["size_bytes"]))

        print("\n== 读回：逐行内容 ==")
        wb = openpyxl.load_workbook(str(path))
        ws = wb.active
        rows = rows_of(ws)
        for rn, vals in rows:
            shown = [v for v in vals if v is not None]
            print(f"   r{rn:>3}: " + " | ".join(str(v) for v in shown))

        allv = [v for _rn, vals in rows for v in vals if v is not None]
        joined = " ".join(str(v) for v in allv)

        ck("表名是 PI", ws.title == "PI", ws.title)
        ck("标题 PROFORMA INVOICE", "PROFORMA INVOICE" in joined)
        ck("卖方公司出现在表里", "YOBIS 车灯" in joined)
        ck("联系人出现在表里", "潘俊杰" in joined)
        ck("电话出现在表里", "13800138000" in joined)
        ck("PI 单号列出现", "PI No." in joined)
        ck("客户出现在表里", "ACME Trading Ltd." in joined)
        ck("有 Date 行", "Date" in joined)
        ck("表头 Description", "Description" in joined)
        ck("表头 Unit Price", "Unit Price" in joined)
        ck("表头 Amount", "Amount" in joined)
        ck("产品 1 名称", "LED 前照灯 H4" in joined)
        ck("产品 2 名称", "LED 雾灯 H11" in joined)
        ck("SKU H4-6000K", "H4-6000K" in joined)
        ck("SKU H11-FOG", "H11-FOG" in joined)
        ck("Subtotal 行", "Subtotal" in joined)
        ck("Order discount 行", "Order discount" in joined)
        ck("Freight 行", "Freight" in joined)
        ck("Tax (10%) 行", "Tax (10%)" in joined)
        ck("TOTAL (CNY) 行", "TOTAL (CNY)" in joined)
        ck("Deposit (30%) 行", "Deposit (30%)" in joined)
        ck("Balance 行", "Balance" in joined)
        ck("备注区/免责声明", "final confirmation" in joined)

        print("\n== 读回：金额必须是数字、且逐一等于 totals ==")

        def find_money(prefix):
            """找以 prefix 开头的那一行，返回同行最后一个数值单元格的值。"""
            for rn, vals in rows:
                if isinstance(vals[0], str) and vals[0].startswith(prefix):
                    for v in reversed(vals):
                        if isinstance(v, (int, float)):
                            return v
            return None

        def eq(name, got, want):
            ck(name, got is not None and abs(float(got) - want) < 1e-9,
               f"{got} vs {want:.2f}")

        eq("Subtotal = 704.00", find_money("Subtotal"), 704.00)
        eq("Order discount = -20.00", find_money("Order discount"), -20.00)
        eq("Freight = 30.00", find_money("Freight"), 30.00)
        eq("Tax = 71.40", find_money("Tax"), 71.40)
        eq("TOTAL = 785.40", find_money("TOTAL"), 785.40)
        eq("Deposit = 235.62", find_money("Deposit"), 235.62)
        eq("Balance = 549.78", find_money("Balance"), 549.78)

        # 尾款 + 定金必须精确等于合计，一分不差
        tot = find_money("TOTAL")
        dep = find_money("Deposit")
        bal = find_money("Balance")
        ck("定金 + 尾款 == 合计（一分不差）",
           round(dep + bal, 2) == round(tot, 2), f"{dep}+{bal}={dep + bal} vs {tot}")

        print("\n== 读回：明细行的单价 / 数量 / 金额 ==")
        # 明细行 = 有数字序号的行
        data_rows = [(rn, v) for rn, v in rows
                     if isinstance(v[0], int) and not isinstance(v[0], bool)]
        ck("明细行有 2 行", len(data_rows) == 2, str(len(data_rows)))
        if len(data_rows) == 2:
            r1 = data_rows[0][1]
            ck("行1 单价 100.00", isinstance(r1[3], (int, float))
               and abs(r1[3] - 100.0) < 1e-9, str(r1[3]))
            ck("行1 数量 5", r1[4] == 5, str(r1[4]))
            ck("行1 金额 500.00", isinstance(r1[6], (int, float))
               and abs(r1[6] - 500.0) < 1e-9, str(r1[6]))
            r2 = data_rows[1][1]
            ck("行2 单价 68.00", isinstance(r2[3], (int, float))
               and abs(r2[3] - 68.0) < 1e-9, str(r2[3]))
            ck("行2 数量 3", r2[4] == 3, str(r2[4]))
            ck("行2 金额 204.00", isinstance(r2[6], (int, float))
               and abs(r2[6] - 204.0) < 1e-9, str(r2[6]))
            ck("两行金额之和 == Subtotal",
               abs((r1[6] + r2[6]) - 704.0) < 1e-9,
               f"{r1[6] + r2[6]} vs 704.00")

        print("\n== 读回：格式（数字型、两位小数、无浮点尾巴）==")
        moneylike = []
        for rn, vals in rows:
            for ci, v in enumerate(vals, start=1):
                c = ws.cell(row=rn, column=ci)
                if isinstance(v, (int, float)) and c.number_format == "#,##0.00":
                    moneylike.append(v)
        ck("存在带金额格式的单元格", len(moneylike) >= 7, str(len(moneylike)))
        ck("金额都不是字符串", all(isinstance(x, (int, float)) for x in moneylike))
        ck("金额无浮点尾巴（小数 ≤2 位）",
           all(round(x, 2) == x for x in moneylike),
           str([x for x in moneylike if round(x, 2) != x][:3]))

        print("\n== 重复导出覆盖同名文件 ==")
        st, j2 = http(base + f"/api/selections/{sid}/sheet", "POST", {})
        ck("二次导出 200", st == 200, str(st))
        ck("文件名不变（覆盖而非堆副本）", j2["filename"] == j["filename"],
           j2["filename"])
        ck("目录里只有一个 xlsx",
           len(list(path.parent.glob("*.xlsx"))) == 1,
           str(len(list(path.parent.glob("*.xlsx")))))

        print("\n== 换币种，表头跟着变 ==")
        http(base + f"/api/selections/{sid}", "PATCH", {"currency": "USD"})
        st, j3 = http(base + f"/api/selections/{sid}/sheet", "POST", {})
        ck("USD 导出 200", st == 200, str(st))
        wb3 = openpyxl.load_workbook(j3["path"])
        joined3 = " ".join(str(v) for _rn, vals in rows_of(wb3.active)
                           for v in vals if v is not None)
        ck("表头写 TOTAL (USD)", "TOTAL (USD)" in joined3)
        ck("不再写 TOTAL (CNY)", "TOTAL (CNY)" not in joined3)
        ck("金额数字不变（只换币种符号）",
           j3["total_cents"] == 78540, str(j3["total_cents"]))

        print("\n== 不存在的单 → 404 ==")
        st, j4 = http(base + "/api/selections/999999/sheet", "POST", {})
        ck("404", st == 404, str(st))
        ck("错误码 NO_SELECTION",
           (j4.get("error") or {}).get("code") == "NO_SELECTION",
           str((j4.get("error") or {}).get("code")))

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
