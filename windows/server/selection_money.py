"""
选购单金额的唯一实现。

为什么必须只有一份
------------------
改这一版之前，总价散在两处：`db.list_selections` 的 SQL 聚合（列表页要一次
算几十张单）和 `db.selection_detail` 的 Python 循环（详情页）。

加入「行折扣 / 整单减免 / 运费 / 税 / 定金」之后，这两处只要算错一个次序，
就会出现「列表页显示 ¥3,480、点进去变 ¥3,410」—— 客户拿着哪个数字来谈都
说不清。这个项目在定价那一层已经踩过一次同样的坑（见 pricing.py 开头），
所以这次先把规则收到一个模块里。

SQL 与 Python 仍是两份，但 SQL 那份只负责「估算」—— 列表页不需要精确到分，
它要的是能排序、能一眼看出量级。**精确金额一律走这里**，报价单、分享、
导出、前端回写全部经过 order_totals()。两者的一致性由 test_selection_money
里的对拍用例锁住。

金额口径（顺序即语义，改顺序就是改钱）
------------------------------------
    1. 行单价折后 = round(单价分 × (1 - 行折扣%))      ← 先落到「分」
    2. 行小计    = 折后单价 × 数量
    3. 小计合计  = Σ 行小计
    4. 整单减免  = min(减免额, 小计合计)              ← 不能减成负数
    5. 折后金额  = 小计合计 - 整单减免
    6. 税基      = 折后金额 + 运费                    ← 运费通常计税
    7. 税额      = round(税基 × 税率%)                ← 含税报价时仅用于展示拆分
    8. 合计      = 税基 + 税额（含税报价时不加）
    9. 定金      = round(合计 × 定金%)
   10. 尾款      = 合计 - 定金

为什么折扣作用在「单价」上而不是「行小计」上
--------------------------------------------
数学上两者相等，但取整位置不同。按单价折，客户在「单价」列看到的是一个
整数分，乘数量正好等于小计，对账时一眼能验；按小计折，单价列和小计/数量
对不上，客户第一反应是「你们算错了」。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Optional


def _d(v) -> Decimal:
    """把任意数字收成 Decimal。浮点直接喂 Decimal 会带出二进制尾巴。"""
    if v is None:
        return Decimal(0)
    return Decimal(str(v))


def _round(x: Decimal) -> int:
    """四舍五入到「分」。与 pricing.final_cents 同口径（half-up）。"""
    return int(x.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _clamp_pct(v) -> Decimal:
    """百分比夹到 0–100。负数折扣等于加价，超过 100 等于倒贴。"""
    p = _d(v)
    if p < 0:
        return Decimal(0)
    if p > 100:
        return Decimal(100)
    return p


# ------------------------------------------------------------------ 单行

def line_unit_cents(unit_price_cents: int, discount_percent: float = 0,
                    unit_reduction_cents: int = 0) -> int:
    """
    行折后单价（分）。这就是「单价」列上显示的金额。

    行折扣为 0 时**必须原样返回**原值，不能走一遍乘法 ——
    否则 5174 × (1 - 0) 经过 Decimal 仍可能因舍入差一分。
    """
    pct = _clamp_pct(discount_percent)
    if unit_reduction_cents:
        if pct or unit_reduction_cents < 0 or unit_reduction_cents > int(unit_price_cents or 0):
            raise ValueError("每件减免不能超过单价，且不能与百分比折扣同时使用")
        return int(unit_price_cents or 0) - int(unit_reduction_cents)
    if pct == 0:
        return int(unit_price_cents or 0)
    factor = (Decimal(100) - pct) / Decimal(100)
    return _round(_d(unit_price_cents) * factor)


def line_subtotal_cents(unit_price_cents: int, qty: int,
                        discount_percent: float = 0, unit_reduction_cents: int = 0) -> int:
    """行小计 = 折后单价 × 数量。"""
    return line_unit_cents(unit_price_cents, discount_percent, unit_reduction_cents) * int(qty or 0)


# ------------------------------------------------------------------ 整单

def sum_items(items: list[dict]) -> dict:
    """
    把明细压成三个整数：gross_cents / subtotal_cents / qty_total。

    单独拆出来是为了让列表页用得上：列表要一次算几十张单，不可能为每张单
    把明细全读出来再循环。SQL 那边用 LINE_SUBTOTAL_SQL 一次聚合出这三个数，
    然后**同一条** totals_from_sums() 往下算 —— 公式只有一份，
    列表页和详情页不可能算岔。
    """
    gross = 0                      # 折扣前小计合计（单价 × 数量，不打折）
    net = 0                        # 行折扣后小计合计
    qty_total = 0
    for it in items:
        qty = int(it.get("qty") or 0)
        price = int(it.get("unit_price_cents") or 0)
        pct = it.get("discount_percent") or 0
        gross += price * qty
        net += line_subtotal_cents(price, qty, pct, it.get("unit_reduction_cents") or 0)
        qty_total += qty
    return {"gross_cents": gross, "subtotal_cents": net, "qty_total": qty_total}


def totals_from_sums(
    gross_cents: int,
    subtotal_cents: int,
    qty_total: int,
    discount_cents: int = 0,
    freight_cents: int = 0,
    tax_percent: float = 0,
    tax_included: bool = False,
    deposit_percent: float = 0,
    installment_percents: Optional[list[float]] = None,
    installment_labels: Optional[list[str]] = None,
) -> dict:
    """
    从「已汇总的三项」算整单。整单减免/运费/税/定金都作用在汇总值上，
    与明细粒度无关，所以这一步不需要再看明细 —— 这正是它能被 SQL 复用的原因。

    分期（installment_percents）与定金/尾款是同一件事的两个粒度：
    只填定金比例时走老路径（deposit/balance 两行）；填了分期表就以分期为准，
    deposit_cents 仍等于第一期，保持老字段不空，但报价单只渲染分期表。
    """
    net = int(subtotal_cents or 0)
    gross = int(gross_cents or 0)
    qty_total = int(qty_total or 0)

    line_discount = gross - net    # 行折扣一共让掉了多少

    # 整单减免不能超过折后小计：减成负数会得到一张「你还欠我钱」的报价单。
    cut = max(0, int(discount_cents or 0))
    applied_cut = min(cut, net)

    after_cut = net - applied_cut

    freight = max(0, int(freight_cents or 0))
    taxable = after_cut + freight

    tax_pct = _clamp_pct(tax_percent)
    tax = _round(_d(taxable) * tax_pct / Decimal(100))

    # 含税报价：单价里已经含了税，合计不能再加一遍。
    # 税额仍然算出来，因为客户常要求「这单含多少税」单独列一行。
    total = taxable if tax_included else taxable + tax

    dep_pct = _clamp_pct(deposit_percent)
    deposit = _round(_d(total) * dep_pct / Decimal(100))
    balance = total - deposit

    out = {
        "qty_total": qty_total,
        "gross_cents": gross,                 # 折扣前小计合计
        "line_discount_cents": line_discount,  # 行折扣让利
        "subtotal_cents": net,                 # 行折扣后小计合计
        "order_discount_cents": applied_cut,   # 实际生效的整单减免
        # 减免额大于小计合计时，把差额回传：界面要提示「减免被截到小计」，
        # 否则用户以为自己输入了 5000、实际只减了 3400。
        "discount_capped": applied_cut < cut,
        "after_discount_cents": after_cut,
        "freight_cents": freight,
        "taxable_cents": taxable,
        "tax_percent": float(tax_pct),
        "tax_cents": tax,
        "tax_included": bool(tax_included),
        "total_cents": total,
        "deposit_percent": float(dep_pct),
        "deposit_cents": deposit,
        "balance_cents": balance,
    }

    # 分期表。没有分期时给空列表而不是让调用方去判 None ——
    # 前端每次都要遍历它渲染，少一个分支。
    inst = installments(total, installment_percents or [], installment_labels or [])
    out["installments"] = inst["rows"]
    out["installment_percents"] = [r["percent"] for r in inst["rows"]]
    out["installment_labels"] = [r["label"] for r in inst["rows"]]
    out["installment_capped"] = inst["capped"]
    out["installment_sum_percent"] = inst["sum_percent"]

    # 有分期时，定金口径跟着第一期走：界面上「已收定金」那个数字
    # 必须和分期表第一行是同一个数，否则用户会以为自己填错。
    if inst["rows"]:
        out["deposit_percent"] = inst["rows"][0]["percent"]
        out["deposit_cents"] = inst["rows"][0]["cents"]
        out["balance_cents"] = total - out["deposit_cents"]

    return out


def order_totals(
    items: list[dict],
    discount_cents: int = 0,
    freight_cents: int = 0,
    tax_percent: float = 0,
    tax_included: bool = False,
    deposit_percent: float = 0,
    installment_percents: Optional[list[float]] = None,
    installment_labels: Optional[list[str]] = None,
    installments: Optional[list[dict]] = None,
) -> dict:
    """
    整单金额（明细版）。items 里每项需有 unit_price_cents / qty，
    可选 discount_percent（缺省视为 0）。

    返回的每个键都是「分」整数，除 *_percent 之外。
    只需要汇总值的调用方（列表页）可以直接 totals_from_sums()，
    不必构造明细。

    分期有两种给法：`installment_percents` + `installment_labels` 两串，
    或 `installments` 一个 [{label, percent}] 列表。后者与前端、
    与 check_money 对拍时传的形状一致 —— 两头参数形状不同，对拍脚本就得
    各自转译一次，那就等于没在比同一件事。
    """
    sums = sum_items(items)
    if installments is not None:
        installment_percents = [x.get("percent") or 0 for x in installments]
        installment_labels = [x.get("label") or "" for x in installments]
    return totals_from_sums(
        sums["gross_cents"], sums["subtotal_cents"], sums["qty_total"],
        discount_cents=discount_cents, freight_cents=freight_cents,
        tax_percent=tax_percent, tax_included=tax_included,
        deposit_percent=deposit_percent,
        installment_percents=installment_percents,
        installment_labels=installment_labels,
    )


#: 列表页 SQL 用的行小计表达式。改这里必须同步 line_subtotal_cents 的
#: 取整方式（先折单价、再乘数量），并跑 test_selection_money 的对拍用例。
#: 别名：i = selection_items。
LINE_SUBTOTAL_SQL = (
    "(i.qty * CASE WHEN COALESCE(i.unit_reduction_cents, 0) > 0 THEN "
    "MAX(0, i.unit_price_cents - i.unit_reduction_cents) "
    "ELSE CAST(ROUND(i.unit_price_cents * (1.0 - i.discount_percent / 100.0)) AS INTEGER) END)"
)

#: 折扣前行小计。列表页要显示「已优惠 ¥340」就必须知道原价，
#: 只存折后小计是反推不出来的。
LINE_GROSS_SQL = "(i.qty * i.unit_price_cents)"


# ------------------------------------------------------------ 分期付款
#
# 需求原文是「增加计算百分比，比如订金多少，尾款多少，分几次给款，比例多少」。
# 定金/尾款只是「分两次」这一个特例，业务上真正在谈的是三到四段：
#
#   30% 定金 → 40% 发货前 → 30% 到港后
#
# 所以这里不把期数写死，而是接受一串百分比。三个不能妥协的点：
#
# 1. **各期之和必须严格等于合计**。逐期 round(合计 × pct) 在 33.3/33.3/33.4
#    这类常见比例上会多出或少掉一分，客户按计算器一加就发现对不上。
#    做法是「累积取整」：第 k 期 = round(合计 × 累计比例) - 前面已分配的，
#    误差被限制在每次取整里，总和恒等于合计。
#
# 2. **百分比之和不必等于 100**。业务里经常只谈前两期（定金 + 发货前），
#    剩下的「到货结清」不写比例。sum < 100 时末尾自动补一行「余额」，
#    而不是让单据看起来少了钱。
#
# 3. 比例之和超过 100 是输入错误，夹回 100 并标记，别静默吞掉 ——
#    否则用户以为写了 120%，单据上却只按 100% 分。

MAX_INSTALLMENTS = 6          # 超过 6 期在报价单上会压过商品行，业务上也没意义


def _trim_to_100(pcts: list[float]) -> list[float]:
    """把一串百分比夹到总和恰好 100，超出部分从后面几期扣。"""
    out: list[float] = []
    left = Decimal(100)
    for p in pcts:
        if left <= 0:
            break
        take = min(_d(p), left)
        if take > 0:
            out.append(float(take))
        left -= take
    return out


def installments(
    total_cents: int,
    percents: list[float],
    labels: Optional[list[str]] = None,
) -> dict:
    """
    把合计拆成若干期。返回 {"rows": [...], "sum_percent": float, "capped": bool}。

    rows 每项：{index, label, percent, cents}，index 从 1 开始。
    比例之和 < 100 时，末尾补一行 label="余额"。各期 cents 之和恒等于 total。
    """
    total = max(0, int(total_cents or 0))

    raw = list(percents or [])
    capped = sum((_d(p) for p in raw), Decimal(0)) > Decimal(100)

    # 夹取 + 丢弃 0% 的期：单子上写「第 3 期 0% ¥0.00」只是噪音。
    pcts: list[float] = []
    for p in raw:
        v = _clamp_pct(p)
        if v > 0:
            pcts.append(float(v))
        if len(pcts) >= MAX_INSTALLMENTS:
            break
    pcts = _trim_to_100(pcts)

    # 一期都没填 → 这张单不分期，返回空分期表。
    #
    # 这里必须早退，不能顺着往下补一行「余额 100%」：
    # 调用方（totals_from_sums）拿分期表第一行去覆盖 deposit_cents，
    # 补出来的那行会让「没设定金」的单显示「已收定金 = 全额、尾款 0」。
    # 而界面上「定金比例 0 = 不分期」是明确约定，两者不能打架。
    if not pcts:
        return {
            "rows": [],
            "sum_percent": 0.0,
            "capped": capped,
            "total_cents": total,
        }

    labels = list(labels or [])
    rows: list[dict] = []
    allocated = 0                       # 已经分配掉的「分」
    cum_pct = Decimal(0)

    for i, p in enumerate(pcts):
        cum_pct += _d(p)
        upto = _round(_d(total) * cum_pct / Decimal(100))
        label = (labels[i] if i < len(labels) else "").strip() or f"第 {i + 1} 期"
        rows.append({
            "index": i + 1,
            "label": label,
            "percent": round(float(p), 4),
            "cents": upto - allocated,
        })
        allocated = upto

    if cum_pct < Decimal(100):
        rows.append({
            "index": len(rows) + 1,
            "label": "余额",
            "percent": round(float(Decimal(100) - cum_pct), 4),
            "cents": total - allocated,   # 用减法而非再乘一次，天然守恒
        })

    return {
        "rows": rows,
        "sum_percent": round(float(min(cum_pct, Decimal(100))), 4),
        "capped": capped,
        "total_cents": total,
    }
