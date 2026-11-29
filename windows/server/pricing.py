"""
定价的唯一实现。

为什么单独一个模块
------------------
在收敛之前，这套规则散在五个地方：`db.unpriced_count`、`db.album_summary`、
`db.list_albums`、`db.category_index`、`pack.collect`，加上前端 `finalCents`。
同一个产品在列表页、详情页、打包产物、手机端可以算出四种结果，
而且已经真实发生过两次「型号都有价、底部却说未定价」这类不一致。

这里只回答两个问题，别的地方不许自己再算一遍：

    1. 这个产品定价了吗         → is_unpriced()
    2. 客户最终看到多少钱       → final_cents() / product_final()

SQL 与 Python 两份判断必须等价
------------------------------
聚合查询（画册列表要一次算几十本画册的未定价数）没法改成 Python 循环，
所以保留了一份 SQL 表达式 `UNPRICED_SQL`。**它是和 Python 版并列的第二实现**，
这是刻意的妥协，代价是必须靠测试锁死两者等价（见 test_pricing.py）。
除这个常量外，任何地方都不许再手写 `price_base_cents IS NULL`。

价格链
------
    录入成本价 → 单品覆盖价 → 册级规则百分比 → 终值（分）

有型号的产品以型号价为准，产品级价格不参与；产品终值取「最低的有价型号」，
列表页显示的「起 ¥x」就是它。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Optional


def money(cents: int, currency: str = "CNY") -> str:
    symbols = {"CNY": "¥", "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥",
               "HKD": "HK$", "AUD": "A$", "CAD": "C$", "SGD": "S$", "TWD": "NT$"}
    return f"{symbols.get(currency, currency + ' ')}{int(cents) / 100:,.2f}"


def format_price(product: dict, rule_percent: float = 0, currency: str = "CNY") -> str:
    if product.get("pricing_mode") == "lump_sum":
        kind = product.get("lump_type")
        if kind == "negotiable":
            return "面议"
        if kind == "range":
            low = final_cents(product.get("lump_min_cents"), None, rule_percent)
            high = final_cents(product.get("lump_max_cents"), None, rule_percent)
            return f"{money(low, currency)}–{money(high, currency)}" if low is not None and high is not None else "—"
    amount = product_final(product, rule_percent)
    if amount is None:
        return "面议" if product.get("pricing_mode", "per_variant") == "per_variant" else "—"
    suffix = " 起" if product.get("pricing_mode", "per_variant") == "per_variant" and len(product.get("variants") or []) > 1 else ""
    return money(amount, currency) + suffix


# ------------------------------------------------------------------ 价格

def final_cents(
    base_cents: Optional[int],
    override_cents: Optional[int],
    rule_percent: float = 0,
) -> Optional[int]:
    """
    成本价终值 = (覆盖价 ?? 基准价) × (1 + 册级调整%)，四舍五入到分。

    与前端展示必须完全一致：JS 的 Math.round 对正数是 half-up，
    所以这里用 ROUND_HALF_UP，而不是 Python 默认的银行家舍入 ——
    否则 0.5 分的位置会差一分，客户对账时看得到。
    """
    amt = override_cents if override_cents is not None else base_cents
    if amt is None:
        return None
    factor = Decimal(1) + Decimal(str(rule_percent or 0)) / Decimal(100)
    return int((Decimal(int(amt)) * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def variant_final(variant: dict, rule_percent: float = 0) -> Optional[int]:
    """单个型号的终值。"""
    return final_cents(
        variant.get("price_base_cents"),
        variant.get("price_override_cents"),
        rule_percent,
    )


def product_final(product: dict, rule_percent: float = 0) -> Optional[int]:
    """
    产品对外的价格。

    有型号：取所有「有价型号」里的最低值 —— 列表页显示的「起 ¥x」。
            若所有型号都没填价、而产品级有价，则回落成产品级价格
            （「细分了型号但没逐个报价 → 按录入价统一」）。
    没有型号：按产品级价格算，行为与加型号之前完全一致。
    """
    if product.get("pricing_mode") == "lump_sum":
        kind = product.get("lump_type")
        amount = (product.get("lump_price_cents") if kind == "fixed" else
                  product.get("lump_min_cents") if kind == "range" else None)
        return final_cents(amount, None, rule_percent)
    variants = product.get("variants") or []
    if variants:
        priced = [x for x in (variant_final(v, rule_percent) for v in variants)
                  if x is not None]
        if priced:
            return min(priced)
        # 型号全没填价 → 用产品级录入价兜底。全都不填就是「一个价管所有型号」，
        # 这比在列表页显示「—」更贴近用户的实际意图。
        return final_cents(
            product.get("price_base_cents"),
            product.get("price_override_cents"),
            rule_percent,
        )
    return final_cents(
        product.get("price_base_cents"),
        product.get("price_override_cents"),
        rule_percent,
    )


# ------------------------------------------------------------------ 是否定价

def is_unpriced(product: dict) -> bool:
    """
    这个产品是否**真的没有价格可用**（即“询价”）。

    这里的判定基准是「有没有一个客户能看到的金额」，不是
    「每个型号是否都单独填了价」。这两种问法得出的结论差别很大：

      旧规则（按型号逐个卡）：H1 有价、H4 没填 → 整个产品算缺价。
          后果：用户为了能出包，被迫给 H4 随便填个价。而他的真实意思是
          「H4 和 H1 一个价」—— 于是库里多了一个假数字，
          客户对账时按 H4 的假价来谈，直接谈崩。

      新规则（按有没有价可用）：H1 有价、H4 没填 → 产品**有价**，
          H4 的对外价回落到产品级录入价（见 product_final / pack._variant_item）。
          只有当「所有型号都没填价，且产品级也没价」时，才算询价。

    无型号时：产品级成本价和覆盖价都为空 → 询价（与旧规则一致）。

    这条规则改动会同步影响列表页、打包产物、手机端三处口径，
    所以它必须在 pricing 里改一次，而不是各处打补丁。
    """
    if product.get("pricing_mode") == "lump_sum":
        kind = product.get("lump_type")
        if kind == "fixed":
            return product.get("lump_price_cents") is None
        if kind == "range":
            return product.get("lump_min_cents") is None or product.get("lump_max_cents") is None
        return kind != "negotiable"
    variants = product.get("variants") or []
    if variants:
        # 任一型号有价 → 已定价
        if any(
            v.get("price_base_cents") is not None
            or v.get("price_override_cents") is not None
            for v in variants
        ):
            return False
        # 型号全无价 → 看产品级还能不能兜底
        return (product.get("price_base_cents") is None
                and product.get("price_override_cents") is None)
    return (product.get("price_base_cents") is None
            and product.get("price_override_cents") is None)


#: 与 is_unpriced() 等价的 SQL 表达式，别名必须是 p（products）。
#: 改这里之前先看 test_pricing.py 里「SQL 与 Python 同口径」那条用例 ——
#: 两份实现不同步是本项目已经踩过一次的坑。
UNPRICED_SQL = (
    "((p.pricing_mode = 'lump_sum' AND ("
    "  (p.lump_type = 'fixed' AND p.lump_price_cents IS NULL)"
    "  OR (p.lump_type = 'range' AND (p.lump_min_cents IS NULL OR p.lump_max_cents IS NULL))"
    "  OR p.lump_type IS NULL"
    ")) OR (p.pricing_mode <> 'lump_sum' AND (("
    # 有型号但一个都没填价，且产品级也没价 → 询价
    "  EXISTS (SELECT 1 FROM product_variants v WHERE v.product_id = p.id)"
    "  AND NOT EXISTS ("
    "    SELECT 1 FROM product_variants v WHERE v.product_id = p.id"
    "      AND (v.price_base_cents IS NOT NULL"
    "           OR v.price_override_cents IS NOT NULL)"
    "  )"
    "  AND p.price_base_cents IS NULL AND p.price_override_cents IS NULL"
    ") OR ("
    # 完全没有型号，全靠产品级价格
    "  NOT EXISTS (SELECT 1 FROM product_variants v WHERE v.product_id = p.id)"
    "  AND p.price_base_cents IS NULL AND p.price_override_cents IS NULL"
    "))))"
)


# ------------------------------------------------------------------ 批量附加

def attach(products: list[dict], rule_percent: float = 0, currency: str = "CNY") -> list[dict]:
    """
    把派生字段挂到产品上，就地修改并返回。

    前端和打包都只消费这些字段，不再自己算：
        final_cents    客户看到的价（未定价为 None）
        unpriced       是否还缺价
        variant_count  型号数（列表页显示「N 个型号 · 」）
    """
    for p in products:
        p["final_cents"] = product_final(p, rule_percent)
        p["unpriced"] = is_unpriced(p)
        p["variant_count"] = len(p.get("variants") or [])
        p["price_text"] = format_price(p, rule_percent, currency)
    return products


def count_unpriced(products: list[dict]) -> int:
    """给已经带上型号的整册产品计数。聚合 SQL 不方便用时走这里。"""
    return sum(1 for p in products if is_unpriced(p))
