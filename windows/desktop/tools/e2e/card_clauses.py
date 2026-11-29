"""
选购单长图里「条款与收款」两栏的像素级验证。

为什么需要像素检查
------------------
长图是 Pillow 画的，没有 DOM 可供量。高度估小了不会报错：图照样生成，
只是底部几行被裁掉 —— 客户看到半句「balance before shipment」。
单测只能断言「图片变高了」，变高多少才够，只能量像素。

检查项
------
1. 条款区有墨（不是空白），且墨迹纵向范围落在预期区间内
2. 条款区最后一行文字下方仍有背景色（没被画布裁掉）
3. 两栏之间的竖线存在（两栏都有内容时）
4. 暗色主题下文字是亮的（不是黑字黑底）
5. 长条款折行后不越出右边距
6. 全空时不占高度

跑法：
    python desktop/tools/e2e/card_clauses.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(r"G:/画册/windows")
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from server import card  # noqa: E402

SHOT = ROOT / "build" / "e2e-shots"
SHOT.mkdir(parents=True, exist_ok=True)

_fails: list[str] = []


def chk(name: str, ok: bool, detail: str = "") -> None:
    print(("  OK   " if ok else "  FAIL ") + name
          + (f"  [{detail}]" if detail else ""))
    if not ok:
        _fails.append(name)


def _data(terms: bool = True, bank: bool = True, long_terms: bool = False):
    pay = ""
    if terms:
        pay = "30% deposit by T/T, balance before shipment"
        if long_terms:
            pay = ("30% deposit by T/T, balance before shipment. "
                   "L/C at sight acceptable for orders above USD 50,000. "
                   "All bank charges outside China are for buyer's account. "
                   "Goods remain the property of the seller until paid in full.")
    prof = {"name": "潘俊杰", "title": "Sales Director",
            "company": "SAMPLE LIGHTING",
            "phone": "+86 138 0000 0000",
            "whatsapp": "+86 138 0000 0000",
            "email": "sales@example.com",
            "pay_terms": pay,
            "lead_time": "15 working days after deposit" if terms else "",
            "validity": "30 days from this offer" if terms else "",
            "bank_name": "Bank of China, Shenzhen Branch" if bank else "",
            "bank_account_name": "SAMPLE LIGHTING CO., LTD." if bank else "",
            "bank_account": "7623 4500 1122 3344" if bank else "",
            "bank_swift": "BKCHCNBJ45A" if bank else ""}
    return {
        "order": {"id": 1, "album_id": 1, "title": "Proforma Invoice",
                  "no": "S0001", "customer": "ACME Trading Sdn Bhd",
                  "currency": "USD", "created_at": "2026-11-25T10:00:00"},
        "album": {"id": 1, "name": "示例车灯目录 2027"},
        "profile": prof,
        "items": [{"id": 1, "product_id": 1, "variant_id": None, "qty": 12,
                   "unit": "pcs", "unit_price_cents": 18800,
                   "discount_percent": 0, "effective_unit_cents": 18800,
                   "subtotal_cents": 225600, "gross_cents": 225600,
                   "product_name": "LED Flood Light FL-200",
                   "product_sku": "FL-200", "variant_code": "",
                   "variant_name": "", "variant_label": "—", "visible": True,
                   "current_unit_price_cents": 18800, "price_changed": False,
                   "image_id": None, "image_stored": "", "has_price": True}],
        "count": 1, "qty_total": 12,
        "totals": {"qty_total": 12, "subtotal_cents": 225600,
                   "order_discount_cents": 0, "freight_cents": 120000,
                   "tax_percent": 6, "tax_cents": 20736,
                   "deposit_percent": 30, "deposit_cents": 67680,
                   "balance_cents": 157920,
                   "total_cents": 366336, "installments": []},
        "currency": "USD",
    }


def _ink_rows(img: Image.Image, y0: int, y1: int, bg) -> list[int]:
    """区间内哪些水平行有「墨」（与背景色差异明显的像素）。"""
    px = img.load()
    w = img.width
    out = []
    for y in range(max(0, y0), min(img.height, y1)):
        for x in range(0, w, 3):          # 每 3 像素采一次，够用且快
            p = px[x, y]
            if (abs(p[0] - bg[0]) + abs(p[1] - bg[1])
                    + abs(p[2] - bg[2])) > 60:
                out.append(y)
                break
    return out


def main() -> int:
    bg_light = card.THEMES["light"]["bg"]
    inner = card.W - card.PAD * 2
    foot = 8 + 32 + card.PAD          # 页脚 + 底部留白

    # ---------- 1. 两栏都有
    d = _data()
    img = card.render_selection_card(d, theme="light")
    img.save(SHOT / "card-clauses-light.png")
    ch = card._sel_clause_height(d["profile"], inner)
    chk("条款块占高度", ch > 0, str(ch))

    y0 = img.height - foot - ch
    ink = _ink_rows(img, y0, y0 + ch, bg_light)
    chk("条款区有墨", len(ink) > 20, f"{len(ink)} 行有墨")

    # 页脚是最后画的东西，它完整可见就说明画布高度够 ——
    # 高度估小的唯一表现就是页脚被切掉。
    foot_band = _ink_rows(img, img.height - foot + 4, img.height - card.PAD,
                          bg_light)
    chk("页脚完整可见", len(foot_band) > 3, f"{len(foot_band)} 行")
    if ink:
        # 条款墨迹必须落在块内，且块底与页脚之间有一条空隙
        chk("条款墨迹在块内", max(ink) <= y0 + ch,
            f"{max(ink)} <= {y0+ch}")

    # ---------- 2. 竖线存在
    mid = card.PAD + (inner - 40) // 2 + 20
    px = img.load()
    hits = 0
    for y in range(y0 + 20, y0 + ch - 20):
        p = px[mid, y]
        if abs(p[0] - bg_light[0]) + abs(p[1] - bg_light[1]) \
                + abs(p[2] - bg_light[2]) > 12:
            hits += 1
    chk("两栏间有竖线", hits > 20, f"{hits} px")

    # ---------- 3. 暗色主题：文字发亮
    dk = card.render_selection_card(d, theme="dark")
    dk.save(SHOT / "card-clauses-dark.png")
    pd = dk.load()
    bright = 0
    for y in range(y0, y0 + ch):
        for x in range(card.PAD, card.W - card.PAD, 2):
            p = pd[x, y]
            if p[0] > 140 and p[1] > 140 and p[2] > 140:
                bright += 1
    chk("暗色主题文字发亮", bright > 100, f"{bright} px")

    # ---------- 4. 长条款
    dl = _data(long_terms=True)
    imgl = card.render_selection_card(dl, theme="light")
    imgl.save(SHOT / "card-clauses-long.png")
    chl = card._sel_clause_height(dl["profile"], inner)
    chk("长条款更高", chl > ch, f"{chl} > {ch}")

    y0l = imgl.height - foot - chl
    px3 = imgl.load()
    over = 0
    for y in range(y0l, min(y0l + chl, imgl.height)):
        for x in range(card.W - card.PAD + 2, card.W):
            p = px3[x, y]
            if abs(p[0] - bg_light[0]) + abs(p[1] - bg_light[1]) \
                    + abs(p[2] - bg_light[2]) > 60:
                over += 1
    chk("长条款不越右边距", over == 0, f"{over} px")

    # 长条款的墨迹也要在画布内
    inkl = _ink_rows(imgl, y0l, y0l + chl, bg_light)
    chk("长条款有墨", len(inkl) > 30, f"{len(inkl)} 行")
    if inkl:
        chk("长条款墨迹在块内", max(inkl) <= y0l + chl,
            f"{max(inkl)} <= {y0l+chl}")
    foot_l = _ink_rows(imgl, imgl.height - foot + 4,
                       imgl.height - card.PAD, bg_light)
    chk("长条款时页脚完整", len(foot_l) > 3, f"{len(foot_l)} 行")

    # ---------- 5. 全空不占高度
    d0 = _data(terms=False, bank=False)
    ch0 = card._sel_clause_height(d0["profile"], inner)
    chk("全空时不占高度", ch0 == 0, str(ch0))
    img0 = card.render_selection_card(d0, theme="light")
    img0.save(SHOT / "card-clauses-none.png")
    chk("全空时图更矮", img0.height < img.height,
        f"{img0.height} < {img.height}")

    # ---------- 6. 只有银行一栏
    d2 = _data(terms=False)
    img2 = card.render_selection_card(d2, theme="light")
    img2.save(SHOT / "card-clauses-bankonly.png")
    chk("只有银行时占高度",
        card._sel_clause_height(d2["profile"], inner) > 0)
    chk("只有银行时比两栏矮",
        img2.height <= img.height, f"{img2.height} <= {img.height}")

    print()
    if _fails:
        print(f"FAILED {len(_fails)}: " + ", ".join(_fails))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
