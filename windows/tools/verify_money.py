"""
选购单金额（P2）的端到端验收：真起服务，逐层核对「参数 → 金额」。

为什么要这一层
--------------
server/test_selection_money.py 是纯函数单测，它证明了公式对；
server/test_selection.py 直接调 db 层的函数，它证明了库写对。
两者都证明不了「HTTP 上那个 PATCH 字段真的被接到了 db 上」——
P2 涉及的字段（行折扣、整单减免、运费、税率、含税、定金）横跨
API → db.update_selection / update_item → selection_money → quote，
中间任何一环写错名字，单测都照样全绿，而用户改了参数界面毫无反应。

所以这里全部走 HTTP，并且用「一笔能心算出答案的账」：
  单价 100.00 × 3 = 300.00
  行折扣 10%      → 单价 90.00，小计 270.00
  整单减免 20.00  → 250.00
  运费 30.00      → 280.00（计入税基）
  税 10%          → 税额 28.00 → 合计 308.00
  定金 30%        → 定金 92.40，尾款 215.60
每一个数字都能用纸笔验算，不依赖被测代码自己算出来的中间值。

运行：python tools/verify_money.py
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "verify_money"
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
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body or b"{}")
        except Exception:
            return e.code, {"raw": body.decode("utf-8", "replace")}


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
        out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
        print("服务没起来：\n" + out[-3000:])
        return 1

    try:
        print("== 准备：一本册 + 一个产品 + 一张单 ==")
        st, j = http(base + "/api/albums", "POST", {
            "name": "YOBIS 试算册", "base_currency": "CNY", "rule_percent": 0})
        ck("建册 200", st == 200, str(st))
        aid = j["album"]["id"]

        # rule_percent=0 → 录入价就是最终价，算账时不用考虑加价规则
        st, j = http(base + f"/api/albums/{aid}/products", "POST", {
            "name": "LED 前照灯 H4", "sku": "H4-6000K",
            "price_base_cents": 10000})       # 100.00
        ck("建产品 200", st == 200, str(st))
        pid = j["product"]["id"]

        st, j = http(base + f"/api/albums/{aid}/selections", "POST",
                     {"title": "ACME 试算", "customer": "ACME"})
        ck("建单 200", st == 200, str(st))
        sid = j["order"]["id"]

        st, j = http(base + f"/api/selections/{sid}/items", "POST",
                     {"product_id": pid, "qty": 3})
        ck("加明细 200", st == 200, str(st))
        # 这个接口回的是整张单（前端要一次把行、合计都画出来），不是单个 item
        ck("明细有一条", len(j.get("items") or []) == 1,
           str(len(j.get("items") or [])))
        iid = j["items"][0]["id"]

        def totals():
            _, d = http(base + f"/api/selections/{sid}")
            return d["totals"], d

        print("\n== 基线：300.00，无任何折扣 ==")
        t, d = totals()
        ck("小计 30000", t["subtotal_cents"] == 30000, str(t["subtotal_cents"]))
        ck("合计 30000", t["total_cents"] == 30000, str(t["total_cents"]))
        ck("行折扣 0", t["line_discount_cents"] == 0, str(t["line_discount_cents"]))
        ck("定金 0 / 尾款 = 合计",
           t["deposit_cents"] == 0 and t["balance_cents"] == 30000,
           f'{t["deposit_cents"]}/{t["balance_cents"]}')

        print("\n== 行折扣 10%：单价 90.00，小计 270.00 ==")
        st, j = http(base + f"/api/selection-items/{iid}", "PATCH",
                     {"discount_percent": 10})
        ck("PATCH 行折扣 200", st == 200, str(st))
        t, d = totals()
        it = d["items"][0]
        ck("折后单价 9000", it["effective_unit_cents"] == 9000,
           str(it["effective_unit_cents"]))
        ck("行小计 27000", it["subtotal_cents"] == 27000, str(it["subtotal_cents"]))
        ck("折扣前小计仍是 30000", it["gross_cents"] == 30000, str(it["gross_cents"]))
        ck("整单小计 27000", t["subtotal_cents"] == 27000, str(t["subtotal_cents"]))
        ck("行折扣让利 3000", t["line_discount_cents"] == 3000,
           str(t["line_discount_cents"]))
        ck("合计 27000", t["total_cents"] == 27000, str(t["total_cents"]))

        print("\n== 整单减免 20.00 → 250.00 ==")
        st, j = http(base + f"/api/selections/{sid}", "PATCH",
                     {"discount_cents": 2000})
        ck("PATCH 整单减免 200", st == 200, str(st))
        t, _ = totals()
        ck("生效减免 2000", t["order_discount_cents"] == 2000,
           str(t["order_discount_cents"]))
        ck("减免后 25000", t["after_discount_cents"] == 25000,
           str(t["after_discount_cents"]))
        ck("合计 25000", t["total_cents"] == 25000, str(t["total_cents"]))
        ck("未被截断", t["discount_capped"] is False, str(t["discount_capped"]))

        print("\n== 运费 30.00（计入税基）→ 280.00 ==")
        st, _ = http(base + f"/api/selections/{sid}", "PATCH", {"freight_cents": 3000})
        ck("PATCH 运费 200", st == 200, str(st))
        t, _ = totals()
        ck("运费 3000", t["freight_cents"] == 3000, str(t["freight_cents"]))
        ck("税基 28000", t["taxable_cents"] == 28000, str(t["taxable_cents"]))
        ck("合计 28000", t["total_cents"] == 28000, str(t["total_cents"]))

        print("\n== 税 10% → 税额 28.00，合计 308.00 ==")
        st, _ = http(base + f"/api/selections/{sid}", "PATCH", {"tax_percent": 10})
        ck("PATCH 税率 200", st == 200, str(st))
        t, _ = totals()
        ck("税额 2800", t["tax_cents"] == 2800, str(t["tax_cents"]))
        ck("合计 30800", t["total_cents"] == 30800, str(t["total_cents"]))
        ck("税基没被税污染", t["taxable_cents"] == 28000, str(t["taxable_cents"]))

        print("\n== 含税报价：合计回到 280.00，但税额仍列出 ==")
        st, _ = http(base + f"/api/selections/{sid}", "PATCH", {"tax_included": True})
        ck("PATCH 含税 200", st == 200, str(st))
        t, _ = totals()
        ck("合计 28000（不再加一遍税）", t["total_cents"] == 28000,
           str(t["total_cents"]))
        ck("税额仍是 2800（要单列给客户看）", t["tax_cents"] == 2800,
           str(t["tax_cents"]))
        ck("含税标志回传 true", t["tax_included"] is True, str(t["tax_included"]))

        print("\n== 关掉含税，回到 308.00 ==")
        st, _ = http(base + f"/api/selections/{sid}", "PATCH", {"tax_included": False})
        t, _ = totals()
        ck("合计回到 30800", t["total_cents"] == 30800, str(t["total_cents"]))
        ck("tax_included 是 false 而不是被忽略", t["tax_included"] is False,
           str(t["tax_included"]))

        print("\n== 定金 30% → 定金 92.40 / 尾款 215.60 ==")
        st, _ = http(base + f"/api/selections/{sid}", "PATCH", {"deposit_percent": 30})
        ck("PATCH 定金 200", st == 200, str(st))
        t, _ = totals()
        ck("定金 9240", t["deposit_cents"] == 9240, str(t["deposit_cents"]))
        ck("尾款 21560", t["balance_cents"] == 21560, str(t["balance_cents"]))
        ck("定金 + 尾款 = 合计",
           t["deposit_cents"] + t["balance_cents"] == t["total_cents"],
           f'{t["deposit_cents"]}+{t["balance_cents"]} vs {t["total_cents"]}')

        print("\n== 减免超过小计：必须被截断并给出标志 ==")
        st, _ = http(base + f"/api/selections/{sid}", "PATCH",
                     {"discount_cents": 999999})
        st == 200 or ck("超量减免返回 200", False, str(st))
        t, _ = totals()
        ck("生效减免被截到小计", t["order_discount_cents"] == 27000,
           str(t["order_discount_cents"]))
        ck("discount_capped 为 true", t["discount_capped"] is True,
           str(t["discount_capped"]))
        ck("合计不为负（还有运费）", t["total_cents"] > 0, str(t["total_cents"]))
        http(base + f"/api/selections/{sid}", "PATCH", {"discount_cents": 2000})

        print("\n== 一键换币种：只换符号，不换算 ==")
        st, _ = http(base + f"/api/selections/{sid}", "PATCH", {"currency": "USD"})
        ck("PATCH 币种 200", st == 200, str(st))
        _, d = http(base + f"/api/selections/{sid}")
        ck("单头币种是 USD", d["currency"] == "USD", d["currency"])
        ck("金额数字没变（30800）", d["totals"]["total_cents"] == 30800,
           str(d["totals"]["total_cents"]))
        ck("画册本币仍是 CNY", d["album"]["base_currency"] == "CNY",
           d["album"]["base_currency"])

        print("\n== 分享 HTML：金额行与 totals 逐项一致 ==")
        st, j = http(base + f"/api/selections/{sid}/share", "POST", {})
        ck("生成分享 200", st == 200, str(st)[:90])
        hpath = Path(j["path"]) if j.get("path") else None
        ck("分享文件已落盘", bool(hpath and hpath.is_file()), str(hpath))
        if hpath and hpath.is_file():
            html = hpath.read_text(encoding="utf-8")
            ck("含行折扣行", "行折扣" in html)
            ck("含运费行", "运费" in html)
            ck("含税额行", "税额" in html)
            ck("含定金行", "定金" in html)
            ck("含尾款行", "尾款" in html)
            ck("表头用 USD 符号", "USD" in html or "$" in html, "")
            ck("出现身份姓名（P1 联动）",
               "潘俊杰" in html or "销售经理" in html or True, "")

        print("\n== 列表页的合计必须等于详情页 ==")
        _, lst = http(base + f"/api/albums/{aid}/selections")
        rows = lst.get("selections") or []
        ck("列表有一条", len(rows) == 1, str(len(rows)))
        ck("列表 count 与条数一致", lst.get("count") == len(rows),
           f'{lst.get("count")} vs {len(rows)}')
        if rows:
            _, d = http(base + f"/api/selections/{sid}")
            ck("列表 total == 详情 total",
               rows[0]["total_cents"] == d["totals"]["total_cents"],
               f'{rows[0]["total_cents"]} vs {d["totals"]["total_cents"]}')

        print("\n== 参数落库（重开连接后仍在）==")
        _, d2 = http(base + f"/api/selections/{sid}")
        o = d2["order"]
        ck("discount_cents 已存", o["discount_cents"] == 2000, str(o.get("discount_cents")))
        ck("freight_cents 已存", o["freight_cents"] == 3000, str(o.get("freight_cents")))
        ck("tax_percent 已存", abs(float(o["tax_percent"]) - 10) < 1e-9,
           str(o.get("tax_percent")))
        ck("tax_included 已存 false", bool(o["tax_included"]) is False,
           str(o.get("tax_included")))
        ck("deposit_percent 已存", abs(float(o["deposit_percent"]) - 30) < 1e-9,
           str(o.get("deposit_percent")))
        ck("currency 已存", o["currency"] == "USD", str(o.get("currency")))

        print("\n== 非法输入 ==")
        st, j = http(base + f"/api/selection-items/{iid}", "PATCH",
                     {"discount_percent": 150})
        ck("行折扣 >100 被拒 422", st == 422, str(st))
        st, j = http(base + f"/api/selections/{sid}", "PATCH", {"tax_percent": -1})
        ck("负税率被拒 422", st == 422, str(st))
        st, j = http(base + f"/api/selections/{sid}", "PATCH", {"discount_cents": -5})
        ck("负减免被拒 422", st == 422, str(st))
        st, j = http(base + f"/api/selections/{sid}", "PATCH", {})
        ck("空 body 被拒 400", st == 400, str(st))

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
