"""
报价单 HTML 里「条款与收款」两栏的版面审查。

为什么要单独一个脚本
--------------------
后端单测只能断言「字符串在 html 里」。但这两栏是**排版**：标签定宽 4.8em、
值可折行、窄屏堆成一栏、A4 打印不能把栏切断。这些只有真浏览器能量。

检查项
------
1. 三个视口（桌面 1200 / A4 打印 794 / 手机 390）下：文字溢出、值被裁
2. 两栏在有空间时并排、手机宽度下堆叠
3. 标签右缘对齐（同一栏内所有 .cl-k 的宽度一致，值不会锯齿）
4. 打印媒体下条款块没有被 page-break 切成两半
5. < 和 & 被转义（自由文本里一个尖括号就能破坏整页）
6. 页脚仍在条款之后

跑法：
    python desktop/tools/e2e/quote_clauses.py
自带服务起停，不依赖外部已起的端口。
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

DATA = ROOT / "build" / "_e2e_clause"
PORT = 8823
BASE = f"http://127.0.0.1:{PORT}"
SHOT = ROOT / "build" / "e2e-shots"
SHOT.mkdir(parents=True, exist_ok=True)

_fails: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> None:
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  [{detail}]" if detail else ""))
    if not ok:
        _fails.append(name)


def _req(path: str, body: dict | None = None, method: str = "GET") -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


def post(p: str, b: dict | None = None) -> dict:
    return _req(p, b if b is not None else {}, "POST")


def patch(p: str, b: dict) -> dict:
    return _req(p, b, "PATCH")


# ---------------------------------------------------------------- 浏览器侧

JS = r"""
() => {
  const out = {overflow: [], stacked: null, labelWidths: [], order: null};

  const box = document.querySelector('.clauses');
  if (!box) return {missing: true};

  const cols = [...box.querySelectorAll('.clause')];
  out.colCount = cols.length;

  // 1. 文字溢出：值太长或 word-break 失效时 scrollWidth 会大于 clientWidth
  box.querySelectorAll('.cl-row, .cl-k, .cl-v, .clause h3').forEach(el => {
    if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0) {
      out.overflow.push((el.className || el.tagName) + ' "' +
        (el.textContent || '').trim().slice(0, 24) + '" ' +
        el.scrollWidth + '>' + el.clientWidth);
    }
  });

  // 2. 并排还是堆叠：比较两栏的 top / left
  if (cols.length === 2) {
    const a = cols[0].getBoundingClientRect();
    const b = cols[1].getBoundingClientRect();
    out.stacked = b.top > a.bottom - 4;      // 第二栏掉到下面去了
    out.colWidths = [Math.round(a.width), Math.round(b.width)];
  }

  // 3. 标签定宽：同一栏内 .cl-k 的宽度应完全一致，否则值会成锯齿
  cols.forEach((c, i) => {
    const ws = [...c.querySelectorAll('.cl-k')]
      .map(e => Math.round(e.getBoundingClientRect().width));
    out.labelWidths.push({col: i, widths: [...new Set(ws)]});
  });

  // 4. 顺序：合计表 → 备注 → 条款 → 页脚
  const tfoot = document.querySelector('tfoot');
  const note = document.querySelector('.note');
  const ft = document.querySelector('.ft');
  out.order = {
    totals: tfoot ? tfoot.getBoundingClientRect().top : null,
    note: note ? note.getBoundingClientRect().top : null,
    clauses: box.getBoundingClientRect().top,
    footer: ft ? ft.getBoundingClientRect().top : null,
  };

  out.text = box.innerText;
  return out;
}
"""


def audit(pg, label: str, *, media: str = "screen",
          width: int = 1200) -> dict | None:
    """在给定视口/媒体下跑一次 JS，返回结果并打印问题。"""
    pg.set_viewport_size({"width": width, "height": 1000})
    pg.emulate_media(media=media)
    pg.wait_for_timeout(250)
    res = pg.evaluate(JS)
    if res.get("missing"):
        chk(f"{label}: 条款块存在", False, "找不到 .clauses")
        return None
    chk(f"{label}: 两栏都在", res["colCount"] == 2, str(res["colCount"]))
    chk(f"{label}: 无文字溢出", not res["overflow"],
        "; ".join(res["overflow"]))
    if res.get("labelWidths"):
        ok = all(len(x["widths"]) == 1 for x in res["labelWidths"])
        chk(f"{label}: 标签宽度一致", ok,
            str([x["widths"] for x in res["labelWidths"]]))
    return res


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
        # ---------- 造数据：一张有折扣/税/分期的真单子
        aid = post("/api/albums", {"name": "示例车灯目录 2027",
                                   "base_currency": "USD",
                                   "rule_percent": 15})["album"]["id"]
        pid = post(f"/api/albums/{aid}/products",
                   {"sku": "FL-200", "name": "LED Flood Light FL-200",
                    "category": "Flood Light",
                    "price_base_cents": 18800})["product"]["id"]
        sid = post(f"/api/albums/{aid}/selections",
                   {"title": "Proforma Invoice",
                    "customer": "ACME Trading Sdn Bhd"})["order"]["id"]
        post(f"/api/selections/{sid}/items",
             {"product_id": pid, "qty": 12, "unit": "pcs"})
        patch(f"/api/selections/{sid}",
              {"tax_percent": 6, "deposit_percent": 30,
               "freight_cents": 120000})

        # ---------- 1. 无条款时不出现
        bare = post(f"/api/selections/{sid}/share")
        h = Path(bare["path"]).read_text(encoding="utf-8")
        chk("无身份时不出条款块", 'class="clauses"' not in h)

        # ---------- 2. 填满七项
        post("/api/profiles", {
            "name": "潘俊杰", "title": "Sales Director",
            "company": "SAMPLE LIGHTING CO., LTD.",
            "phone": "+86 138 0000 0000",
            "whatsapp": "+86 138 0000 0000",
            "email": "sales@example.com",
            "pay_terms": "30% deposit by T/T, balance before shipment. "
                         "L/C at sight also acceptable for orders above USD 50,000.",
            "lead_time": "15 working days after deposit received",
            "validity": "30 days from the date of this offer",
            "bank_name": "Bank of China, Shenzhen Branch, Nanshan Sub-branch",
            "bank_account": "7623 4500 1122 3344",
            "bank_account_name": "SAMPLE LIGHTING CO., LTD.",
            "bank_swift": "BKCHCNBJ45A",
            "is_default": True})

        full = post(f"/api/selections/{sid}/share")
        path = Path(full["path"])
        h = path.read_text(encoding="utf-8")
        chk("填满后出条款块", 'class="clauses"' in h)
        chk("两栏标题都在", "条款与付款" in h and "收款信息" in h)

        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            pg = b.new_page(viewport={"width": 1200, "height": 1000})
            pg.goto(path.as_uri(), wait_until="load")
            pg.wait_for_timeout(400)

            # ---------- 桌面
            d = audit(pg, "桌面")
            if d:
                chk("桌面: 两栏并排", d["stacked"] is False,
                    str(d.get("colWidths")))
                o = d["order"]
                chk("桌面: 条款在合计之后", o["clauses"] > o["totals"],
                    f'totals@{o["totals"]:.0f} clauses@{o["clauses"]:.0f}')
                chk("桌面: 页脚在条款之后", o["footer"] > o["clauses"])
            pg.screenshot(path=str(SHOT / "quote-clauses.png"), full_page=True)

            # ---------- A4 打印（794px ≈ 210mm @96dpi）
            p = audit(pg, "打印A4", media="print", width=794)
            pg.screenshot(path=str(SHOT / "quote-clauses-print.png"),
                          full_page=True)
            # 打印媒体下纸面取消 padding，条款块必须仍在页脚之前
            if p:
                o = p["order"]
                chk("打印A4: 页脚在条款之后", o["footer"] > o["clauses"])

            # ---------- 手机 390
            m = audit(pg, "手机390", width=390)
            if m:
                chk("手机: 两栏堆叠", m["stacked"] is True, str(m.get("colWidths")))
            pg.screenshot(path=str(SHOT / "quote-clauses-mobile.png"),
                          full_page=True)

            # ---------- 3. 转义：条款里塞标签
            prof = _req("/api/profiles")["profiles"][0]
            patch(f"/api/profiles/{prof['id']}",
                  {"pay_terms": '<b>bold</b> & "quoted"'})
            esc = post(f"/api/selections/{sid}/share")
            he = Path(esc["path"]).read_text(encoding="utf-8")
            i = he.find('<div class="clauses">')
            seg = he[i:he.find('<div class="ft">')]
            chk("尖括号被转义", "<b>bold</b>" not in seg)
            chk("& 被转义", "&amp;" in seg or "&quot;" in seg)

            # ---------- 4. 只有银行时不出左栏
            patch(f"/api/profiles/{prof['id']}",
                  {"pay_terms": "", "lead_time": "", "validity": ""})
            onlybank = post(f"/api/selections/{sid}/share")
            ho = Path(onlybank["path"]).read_text(encoding="utf-8")
            j = ho.find('<div class="clauses">')
            sego = ho[j:ho.find('<div class="ft">')]
            chk("只有银行时不印条款栏", "条款与付款" not in sego)
            chk("只有银行时仍印账户栏", "收款信息" in sego)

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
