"""
价格计算引擎 —— 纯函数模块，不依赖任何 Web 框架。

计算链（用户已确认「先换算，再调价」）：

    1. 基准价 base_cny
         外币产品：price_foreign × rate          （rate = 人民币 / 1 单位外币）
         人民币产品：price_base
    2. 册级调整 adjusted = base_cny × (1 + rule_percent / 100)
    3. 单品覆盖 final = price_override ?? adjusted
    4. 可见性 visible = false 时前端隐藏

汇率取值（用户已确认「现汇买入价」）
----------------------------------------
中行现汇买入价 = 银行从你手里买入外汇的价格。用这个价，意味着定价逻辑是
「这批货境外卖出后结汇成人民币能拿到多少」—— 成本视角，最保守。

副作用：有 11 个币种中行不公布现汇买入价（只有现钞买入价），
这些币种需要用 RATE_FALLBACK 逐级回退，且必须在结果里标注用了回退价，
否则业务员会以为报价是按标准牌价算的。

关键约定
--------
* 金额一律以「分」为整数存储与计算（int），杜绝 0.1+0.2 这类浮点误差。
  对外输出时再除以 100 转成两位小数的字符串。
* 中行牌价单位是「人民币 / 100 外币」，所以换算时必须先除以 100。
  这一点极易出错，专门用 DIVISOR 常量隔离。
* 四舍五入统一用 ROUND_HALF_UP（中国业务习惯），不用 Python 默认的银行家舍入。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

# 中行牌价单位：人民币 / 100 外币
BOC_DIVISOR = Decimal("100")

# 精确到「分」
CENT = Decimal("0.01")

# 中行牌价字段名（与 fx_parser 输出一致）
RATE_FIELDS = ("cash_buy", "note_buy", "cash_sell", "note_sell", "mid")

RATE_FIELD_LABELS = {
    "cash_buy":  "现汇买入价",
    "note_buy":  "现钞买入价",
    "cash_sell": "现汇卖出价",
    "note_sell": "现钞卖出价",
    "mid":       "中行折算价",
}

# 主用现汇买入价；缺失时依次回退。顺序不能乱：
#   现汇买入 -> 现钞买入（同为「买入」方向，语义接近）
#            -> 中行折算（不含点差的中间价，作为兜底）
# 绝不用「卖出价」回退，方向反了会算高。
RATE_FALLBACK = ("cash_buy", "note_buy", "mid")


def resolve_rate(
    rate_row: Optional[dict],
    preferred: str = "cash_buy",
) -> tuple[Optional[float], str, str]:
    """
    从一行牌价数据里取出可用汇率，带逐级回退。

    参数
    ----
    rate_row  : 形如 {'cash_buy': 665.45, 'note_buy': ..., 'mid': ...}
                或 None（该币种完全没数据）
    preferred : 首选字段，默认 cash_buy（现汇买入价）

    返回
    ----
    (rate, used_field, note)
        rate       : 可用于换算的牌价（人民币/100 外币），None 表示完全取不到
        used_field : 实际用了哪个字段
        note       : 人类可读说明，正常时为空串，回退时写明原因
    """
    if not rate_row:
        return None, "", "该币种无牌价数据"

    order = [preferred] + [f for f in RATE_FALLBACK if f != preferred]
    # 若用户首选卖出类字段，回退链也要跟着调整方向
    if preferred in ("cash_sell", "note_sell"):
        order = [preferred]
        for f in ("note_sell", "mid"):
            if f not in order:
                order.append(f)

    for f in order:
        v = rate_row.get(f)
        if v is not None and float(v) > 0:
            if f == preferred:
                return float(v), f, ""
            note = (
                f"中行未公布{RATE_FIELD_LABELS.get(preferred, preferred)}，"
                f"已回退使用{RATE_FIELD_LABELS.get(f, f)}"
            )
            return float(v), f, note

    return None, "", "该币种所有牌价字段均为空"


def to_cents(amount: Decimal | float | str) -> int:
    """把金额转成整数分。输入可以是 Decimal / float / 字符串。"""
    d = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_cents(cents: int) -> Decimal:
    """整数分 -> Decimal 元，保留两位。"""
    return (Decimal(cents) / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt_cny(cents: int) -> str:
    """整数分 -> '1,057.90' 这样的展示字符串。"""
    d = from_cents(cents)
    return f"{d:,.2f}"


@dataclass
class PriceInput:
    """一个产品的全部价格输入。"""

    price_base_cents: int = 0              # 人民币基本价（分）
    price_foreign: Optional[Decimal] = None  # 外币报价，如 Decimal('128.00')
    currency: str = "CNY"                   # 外币报价的币种代码，如 'USD'
    price_override_cents: Optional[int] = None  # 单品覆盖价（分），一旦设置则无视册级规则
    price_visible: bool = True              # 对外是否可见


@dataclass
class PriceResult:
    """计算结果，字段齐全以便前端直接渲染。"""

    ok: bool
    final_cents: Optional[int] = None
    base_cents: Optional[int] = None       # 换算后、调价前
    adjusted_cents: Optional[int] = None   # 调价后、覆盖前
    source: str = ""                       # 'override' | 'rule' | 'base'
    visible: bool = True
    reason: str = ""                       # 无法定价时说明原因
    note: str = ""                         # 汇率回退说明（正常为空）
    currency: str = "CNY"
    rate_used: Optional[float] = None
    rate_field: str = ""                   # 实际用到的字段名
    rule_percent: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "final": fmt_cny(self.final_cents) if self.final_cents is not None else None,
            "final_cents": self.final_cents,
            "base": fmt_cny(self.base_cents) if self.base_cents is not None else None,
            "adjusted": fmt_cny(self.adjusted_cents) if self.adjusted_cents is not None else None,
            "source": self.source,
            "visible": self.visible,
            "reason": self.reason,
            "note": self.note,
            "currency": self.currency,
            "rate_used": self.rate_used,
            "rate_field": self.rate_field,
            "rate_field_label": RATE_FIELD_LABELS.get(self.rate_field, ""),
            "rule_percent": self.rule_percent,
        }


def compute_price(
    p: PriceInput,
    rule_percent: Optional[float] = 0.0,
    rate: Optional[float] = None,
    rate_row: Optional[dict] = None,
    rate_field: str = "cash_buy",
) -> PriceResult:
    """
    计算单个产品的最终展示价。

    参数
    ----
    rule_percent : 册级统一调整百分比。+15 表示上浮 15%，-30 表示下调 30%。
                   None 或 0 表示不调整。
    rate         : 直接用这个牌价（人民币/100 外币）。给了 rate 就不再查 rate_row。
    rate_row     : 该币种的整行牌价数据，配合 rate_field + 回退链自动取价。
                   如果你只想传一个数字，用 rate 参数即可。
    rate_field   : 首选牌价字段，默认 cash_buy（现汇买入价，用户已确认）。
    """
    # ---------- 确定汇率 ----------
    used_field = ""
    note = ""
    if rate is None and rate_row is not None:
        rate, used_field, note = resolve_rate(rate_row, preferred=rate_field)
    elif rate is not None:
        used_field = rate_field

    # ---------- 1. 基准价 ----------
    if p.price_foreign is not None and p.currency != "CNY":
        if rate is None or rate <= 0:
            # 外币产品但没有汇率 -> 不做任何猜测
            if p.price_override_cents is not None:
                return PriceResult(
                    ok=True,
                    final_cents=p.price_override_cents,
                    source="override",
                    visible=p.price_visible,
                    currency=p.currency,
                    reason=f"缺少 {p.currency} 汇率，仅显示手动覆盖价",
                    note=note,
                    rule_percent=rule_percent,
                )
            return PriceResult(
                ok=False,
                visible=p.price_visible,
                currency=p.currency,
                reason=note or f"缺少 {p.currency} 汇率，无法换算",
                note=note,
                rule_percent=rule_percent,
            )

        # 中行牌价是「100 外币 -> 人民币」，所以要除以 100
        foreign = p.price_foreign if isinstance(p.price_foreign, Decimal) else Decimal(str(p.price_foreign))
        base = (foreign / BOC_DIVISOR) * Decimal(str(rate))
        base_cents = to_cents(base)
    else:
        base_cents = p.price_base_cents
        used_field = ""
        note = ""

    # ---------- 2. 册级调整 ----------
    r = 0.0 if rule_percent is None else float(rule_percent)
    if r == 0.0:
        adjusted_cents = base_cents
    else:
        factor = Decimal("1") + (Decimal(str(r)) / Decimal("100"))
        adjusted_cents = to_cents(from_cents(base_cents) * factor)

    # ---------- 3. 单品覆盖 ----------
    if p.price_override_cents is not None:
        final_cents = p.price_override_cents
        source = "override"
    elif r == 0.0:
        final_cents = base_cents
        source = "base"
    else:
        final_cents = adjusted_cents
        source = "rule"

    return PriceResult(
        ok=True,
        final_cents=final_cents,
        base_cents=base_cents,
        adjusted_cents=adjusted_cents,
        source=source,
        visible=p.price_visible,
        currency=p.currency,
        rate_used=rate,
        rate_field=used_field,
        note=note,
        rule_percent=r,
    )


def compute_many(
    items: list[PriceInput],
    rule_percent: Optional[float] = 0.0,
    rate_rows: Optional[dict[str, dict]] = None,
    rate_field: str = "cash_buy",
) -> list[PriceResult]:
    """
    批量计算，返回与 items 同顺序的结果列表。

    rate_rows : {币种代码或中文名: 该行牌价 dict}
    """
    out = []
    for p in items:
        row = None
        if rate_rows:
            row = rate_rows.get(p.currency)
        out.append(
            compute_price(
                p,
                rule_percent=rule_percent,
                rate_row=row,
                rate_field=rate_field,
            )
        )
    return out


# 币种代码 -> 中行页面上的中文名。
# 放在这里而不是 fx_api：抓取、换算、打包三处都要用它，
# 谁依赖谁都行，唯独不能让 fx_api 反过来依赖 pack 才能拿到它。
CODE_TO_CN = {
    "USD": "美元", "HKD": "港币", "EUR": "欧元", "JPY": "日元",
    "GBP": "英镑", "AUD": "澳大利亚元", "CAD": "加拿大元",
    "SGD": "新加坡元", "NZD": "新西兰元", "CHF": "瑞士法郎",
    "THB": "泰国铢", "KRW": "韩国元", "MOP": "澳门元",
    "SEK": "瑞典克朗", "DKK": "丹麦克朗", "NOK": "挪威克朗",
    "RUB": "卢布", "ZAR": "南非兰特", "PHP": "菲律宾比索",
    "MYR": "林吉特", "TWD": "新台币", "BRL": "巴西雷亚尔",
    "AED": "阿联酋迪拉姆", "SAR": "沙特里亚尔", "TRY": "土耳其里拉",
    "INR": "印度卢比", "VND": "越南盾", "MNT": "蒙古图格里克",
    "NPR": "尼泊尔卢比", "CZK": "捷克克朗", "QAR": "卡塔尔里亚尔",
    "ILS": "以色列谢克尔", "MXN": "墨西哥比索", "HUF": "匈牙利福林",
    "KWD": "科威特第纳尔", "PKR": "巴基斯坦卢比", "KHR": "柬埔寨瑞尔",
    "BND": "文莱元", "RSD": "塞尔维亚第纳尔", "KZT": "哈萨克斯坦坚戈",
    "PLN": "波兰兹罗提", "RON": "罗马尼亚列伊", "ZMW": "赞比亚克瓦查",
    "MUR": "毛里求斯卢比",
}


# ============================ 单元测试 ============================

if __name__ == "__main__":
    import unittest

    class TestPrice(unittest.TestCase):
        def test_cny_simple(self):
            p = PriceInput(price_base_cents=32800)
            r = compute_price(p)
            self.assertEqual(r.final_cents, 32800)
            self.assertEqual(r.source, "base")
            self.assertEqual(fmt_cny(r.final_cents), "328.00")

        def test_cny_with_rule(self):
            p = PriceInput(price_base_cents=32800)
            r = compute_price(p, rule_percent=15)
            self.assertEqual(r.base_cents, 32800)
            self.assertEqual(r.adjusted_cents, 37720)   # 328 * 1.15 = 377.2
            self.assertEqual(r.source, "rule")

        def test_foreign_first_convert_then_adjust(self):
            """先换算再调价：128 USD 按中行 718.00（每 100 美元）= 919.04 元，
            再 ×1.15 = 1056.896 -> 1056.90"""
            p = PriceInput(price_foreign=Decimal("128.00"), currency="USD")
            r = compute_price(p, rule_percent=15, rate=718.0)
            self.assertEqual(r.base_cents, 91904)
            self.assertEqual(r.final_cents, 105690)

        def test_boc_divisor(self):
            """中行牌价单位是 100 外币，忘了除 100 会差 100 倍。"""
            p = PriceInput(price_foreign=Decimal("100"), currency="USD")
            r = compute_price(p, rate=718.0)   # 718 元 / 100 美元 = 7.18
            self.assertEqual(r.final_cents, 71800)

        def test_override_wins_over_rule(self):
            p = PriceInput(price_base_cents=32800, price_override_cents=29900)
            r = compute_price(p, rule_percent=15)
            self.assertEqual(r.final_cents, 29900)
            self.assertEqual(r.source, "override")
            self.assertEqual(r.adjusted_cents, 37720)   # 仍记录理论值，供审计

        def test_negative_rule(self):
            p = PriceInput(price_base_cents=100000)
            r = compute_price(p, rule_percent=-30)
            self.assertEqual(r.final_cents, 70000)

        def test_foreign_without_rate(self):
            p = PriceInput(price_foreign=Decimal("128.00"), currency="USD")
            r = compute_price(p, rule_percent=15, rate=None)
            self.assertFalse(r.ok)
            self.assertIn("缺少 USD 汇率", r.reason)
            self.assertIsNone(r.final_cents)

        def test_foreign_without_rate_but_override(self):
            p = PriceInput(
                price_foreign=Decimal("128.00"), currency="USD",
                price_override_cents=99900,
            )
            r = compute_price(p, rule_percent=15, rate=None)
            self.assertTrue(r.ok)
            self.assertEqual(r.final_cents, 99900)

        def test_hidden(self):
            p = PriceInput(price_base_cents=32800, price_visible=False)
            r = compute_price(p)
            self.assertEqual(r.final_cents, 32800)
            self.assertFalse(r.visible)

        def test_float_precision(self):
            """0.1 + 0.2 类误差不得出现。1.005 元应为 101 分（ROUND_HALF_UP）。"""
            p = PriceInput(price_base_cents=100)
            r = compute_price(p, rule_percent=0.5)
            self.assertEqual(r.final_cents, 101)   # 1.00 * 1.005 = 1.005 -> 1.01

        # ---------- 现汇买入价 + 回退链 ----------

        def test_cash_buy_preferred(self):
            """首选现汇买入价，与实际数据一致：美元 665.45"""
            p = PriceInput(price_foreign=Decimal("128.00"), currency="USD")
            row = {"cash_buy": 665.45, "note_buy": 665.45,
                   "cash_sell": 668.25, "note_sell": 668.25, "mid": 671.32}
            r = compute_price(p, rule_percent=0, rate_row=row, rate_field="cash_buy")
            # 128/100*665.45 = 851.776 -> 851.78
            self.assertEqual(r.base_cents, 85178)
            self.assertEqual(r.rate_field, "cash_buy")
            self.assertEqual(r.note, "")

        def test_fallback_to_note_buy(self):
            """新台币无现汇买入价 -> 回退到现钞买入价，且必须留痕"""
            p = PriceInput(price_foreign=Decimal("1000"), currency="TWD")
            row = {"cash_buy": None, "note_buy": 19.40,
                   "cash_sell": None, "note_sell": 21.26, "mid": 20.21}
            r = compute_price(p, rule_percent=0, rate_row=row, rate_field="cash_buy")
            self.assertTrue(r.ok)
            self.assertEqual(r.rate_field, "note_buy")
            self.assertIn("回退", r.note)
            self.assertIn("现钞买入价", r.note)
            # 1000/100*19.40 = 194.00
            self.assertEqual(r.base_cents, 19400)

        def test_fallback_never_uses_sell(self):
            """买入价缺失时绝不能回退到卖出价（方向反了会算高）"""
            p = PriceInput(price_foreign=Decimal("100"), currency="XXX")
            row = {"cash_buy": None, "note_buy": None,
                   "cash_sell": 999.0, "note_sell": 999.0, "mid": 700.0}
            r = compute_price(p, rule_percent=0, rate_row=row, rate_field="cash_buy")
            self.assertEqual(r.rate_field, "mid")      # 应该用折算价，不是卖出价
            self.assertEqual(r.rate_used, 700.0)

        def test_all_fields_empty(self):
            p = PriceInput(price_foreign=Decimal("100"), currency="XXX")
            row = {"cash_buy": None, "note_buy": None,
                   "cash_sell": None, "note_sell": None, "mid": None}
            r = compute_price(p, rule_percent=0, rate_row=row)
            self.assertFalse(r.ok)
            self.assertIn("均为空", r.reason)

        def test_resolve_rate_direct(self):
            rate, field, note = resolve_rate({"cash_buy": 665.45}, "cash_buy")
            self.assertEqual(rate, 665.45)
            self.assertEqual(field, "cash_buy")
            self.assertEqual(note, "")

        def test_resolve_rate_preferred_sell(self):
            """若用户改选卖出价，回退链方向也要跟着改"""
            row = {"cash_buy": 665.45, "note_buy": 665.45,
                   "cash_sell": None, "note_sell": 668.25, "mid": 671.32}
            rate, field, note = resolve_rate(row, "cash_sell")
            self.assertEqual(field, "note_sell")
            self.assertEqual(rate, 668.25)

        def test_cny_ignores_rate_row(self):
            """人民币产品即使传了牌价行也不参与换算"""
            p = PriceInput(price_base_cents=32800, currency="CNY")
            r = compute_price(p, rule_percent=0, rate_row={"cash_buy": 665.45})
            self.assertEqual(r.base_cents, 32800)
            self.assertEqual(r.rate_field, "")

    unittest.main(verbosity=2)
