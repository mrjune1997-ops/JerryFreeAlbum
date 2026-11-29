"""
选购单 → Excel（PI 表格）导出。

为什么单独一个模块
------------------
PIL 出长图（card.py）解决「手机上看一眼」，Excel 解决「客户要拿去改、
要并入他自己的采购系统、要财务盖章」。两者的排版规则完全不同：
长图是版式，Excel 是单元格，混在一个文件里会互相牵制。

为什么先做通用版
----------------
用户的标准 PI 模板还在路上（他后续会提供）。这里先按「行业内最通用」
的布局出：表头信息块 → 明细表 → 金额分解 → 签章区。
等模板到手，只需要改 `_HEAD_ROWS` / `_COLUMNS` 两个常量，
取数与记账逻辑不用动 —— 这也是把它们分开的原因。

依赖
----
openpyxl。**它是可选的**：没装时 build() 抛 QuoteError("NO_OPENPYXL")，
前端提示「装一下 openpyxl」而不是整个接口 500。桌面版打包时它被列进
hiddenimports，用户机器上不会缺。
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from . import contacts as _contacts
from . import db as _db
from . import selection_money as _money

class SheetError(Exception):
    """没装 openpyxl。由调用方转成 501，并给出可执行的提示。"""

    code = "NO_OPENPYXL"
    message = "缺少 openpyxl，无法导出 Excel"
    detail = "在程序所在环境执行：python -m pip install openpyxl"

#: 出表落到 data/selections 下，与分享 HTML 同一目录 ——
#: 用户「打开所在文件夹」时两种交付物在一起，不会找错地方。
_SHEET_DIR: Optional[Path] = None


def _dir() -> Path:
    """
    出表目录。测试与部署都可能把它 monkeypatch 成字符串
    （配置里读出来的就是字符串），所以这里强制转成 Path ——
    返回值类型必须是 Path，否则 `dest.mkdir()` 会在真正写盘时才炸。
    """
    if _SHEET_DIR is not None:
        return Path(_SHEET_DIR)
    from .paths import data_root
    return data_root() / "selections"


# ---------------------------------------------------------------- 版式常量
#
# 「通用 PI」的列。换成用户模板时只动这里 + _HEAD_ROWS。
# 宽度单位是 Excel 的字符宽度，不是像素。
_COLUMNS = (
    ("No.", 6),
    ("Description", 34),
    ("Model", 18),
    ("Unit Price", 14),
    ("Qty", 8),
    ("Unit", 9),
    ("Amount", 15),
)

#: 表头信息块：左侧是卖方，右侧是单据信息。键 → Excel 单元格标签。
_HEAD_LABEL_BUYER = "To"
_HEAD_LABEL_DATE = "Date"
_HEAD_LABEL_NO = "PI No."

_MONEY_FMT = "#,##0.00"
_QTY_FMT = "#,##0"

#: 系统内置的四个默认单位 → 英文。PI 是全英文单据，Unit 列印「套」客户看不懂。
#:
#: 只映射这四个**系统提供的**值。用户自己敲进去的单位（"CTN"、"pairs"、
#: 「40HQ」）原样保留 —— 那是他自己定的口径，翻译反而可能改错意思。
_UNIT_EN = {"套": "set", "个": "pc", "件": "pc", "箱": "ctn"}


def _cents_to_yuan(cents: Optional[int]) -> float:
    """
    分 → 元，且必须精确。

    /100 在二进制浮点里会产生 0.30000000000000004 这类尾巴，
    写进 Excel 后客户一求和就出现 0.01 的差。先转 Decimal 再 float 也有尾巴，
    所以这里用 round(…, 2)：金额只有两位小数，round 到两位是安全的。
    """
    if cents is None:
        return 0.0
    return round(int(cents) / 100, 2)


def _safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", (s or "")).strip(" .")[:60]


def _wrapped_lines(text: str, width: float) -> int:
    """
    估算一段文本在给定列宽（Excel 字符单位）下会折成几行。

    为什么需要估
    ------------
    条款栏的内容是用户自由输入的，中英文混排极常见。Excel 的列宽是
    「字符数」，而一个中文字符实际占两个字符宽 —— 直接按 `len()`
    算行数会低估一半，行高给小了，**中文条款的下半截会被裁掉**，
    而 PDF / 打印出来才看得见，用户根本不知道少了什么。

    每行至少算 1 行；显式换行按行拆开分别算。
    """
    def dwidth(s: str) -> float:
        # East Asian Wide / Fullwidth 占两格；其余按一格。
        return sum(2.0 if _east_asian(ch) else 1.0 for ch in s)

    limit = max(1.0, float(width))
    total = 0
    for para in (text or "").split("\n"):
        w = dwidth(para)
        total += max(1, int(-(-w // limit)))       # 向上取整
    return max(1, total)


def _east_asian(ch: str) -> bool:
    """这个字符是否占两格宽。"""
    import unicodedata
    return unicodedata.east_asian_width(ch) in ("W", "F")


def _unit_en(unit) -> str:
    """
    单位列的输出值。内置四单位译成英文，其余原样。

    空值不给「套」：一张英文 PI 上出现「套」，客户要么猜要么来问。
    空就空着，Qty 列本身已经说明了数量。
    """
    u = (unit or "").strip()
    return _UNIT_EN.get(u, u)


def build(data: dict, dest_dir=None, lang=None) -> dict:
    from .export_locale import scope
    with scope(lang or (data.get("order") or {}).get("language")):
        return _build(data, dest_dir)


def review(data: dict, *, lang=None, missing=None):
    """Use the identical workbook vocabulary without creating an output file."""
    from .export_locale import scope
    with scope(lang or (data.get("order") or {}).get("language"), missing=missing):
        return _build(data, write=False)


def _build(
    data: dict,
    dest_dir: Optional[Path] = None,
    *, write=True,
) -> dict:
    """
    把 selection_detail() 的返回写成一张 .xlsx。

    返回 {path, filename, size_bytes, rows}。rows 是明细行数 ——
    前端用它确认「导出的行数和我看到的一致」，比只看文件大小可靠。

    金额**全部**来自 data["totals"]（即 selection_money 算出来的那份），
    这里不做任何加减。出表最容易出的错就是「表里合计和界面差一分」，
    而根因往往是导出时又自己算了一遍。
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import (Alignment, Border, Font, PatternFill,
                                     Side)
        from openpyxl.utils import get_column_letter
    except ImportError:
        raise SheetError()

    from .export_locale import tr
    from .export_view import customer_rows, selection, translate_values
    data = translate_values(selection(data))
    order = data.get("order") or {}
    album = data.get("album") or {}
    profile = data.get("profile") or {}
    items = data.get("items") or []
    totals = data.get("totals") or {}
    cur = data.get("currency") or "CNY"

    wb = Workbook()
    ws = wb.active
    ws.title = "PI"

    # ---------- 样式
    thin = Side(style="thin", color="D0D0D5")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    f_title = Font(size=16, bold=True)
    f_lab = Font(size=10, color="6E6E73")
    f_bold = Font(size=10, bold=True)
    f_normal = Font(size=10)
    fill_head = PatternFill("solid", fgColor="F4F4F6")
    center = Alignment(horizontal="center", vertical="center")
    right = Alignment(horizontal="right", vertical="center")
    left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    ncol = len(_COLUMNS)
    last_col = get_column_letter(ncol)

    # 单价列带上币种。客户拿到 PI 第一个问题是「这是美元还是人民币」，
    # 只在合计行写一次不够 —— 他核对的是单价那一列。
    columns = [((tr("Unit Price") + " (%s)" % cur) if name == "Unit Price" else tr(name), w)
               for name, w in _COLUMNS]

    # ---------- 列宽
    for i, (_name, w) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    r = 1
    # ---------- 标题
    ws.merge_cells(f"A{r}:{last_col}{r}")
    ws[f"A{r}"] = "PROFORMA INVOICE"
    ws[f"A{r}"].font = f_title
    ws[f"A{r}"].alignment = center
    ws.row_dimensions[r].height = 28
    r += 1

    # 画册名做副标题：它说明「这份单子出自哪本目录」，
    # 是有用的信息，但不能顶替卖方公司名。
    if (album.get("name") or "").strip():
        ws.merge_cells(f"A{r}:{last_col}{r}")
        ws[f"A{r}"] = album["name"].strip()
        ws[f"A{r}"].font = f_lab
        ws[f"A{r}"].alignment = center
    r += 1

    # ---------- 卖方（身份）+ 单据信息
    # 左列放公司/联系人，右列放单据号与日期。客户拿到单子第一眼要确认
    # 「这是谁开的、哪天开的」，两者必须都在最上面。
    #
    # 卖方**只认个人身份里的公司**，不拿画册名兜底：
    # 画册名是产品线（「2027 户外照明」），印在卖方位置会被读成公司名，
    # 客户按这个名字去查公司是查不到的。画册名退到标题下面当副标题。
    co = (profile.get("company") or "").strip()
    nm = (profile.get("name") or "").strip()
    ti = (profile.get("title") or "").strip()
    # 电话与 WhatsApp 常常是同一串号。两个都印会变成
    # 「Tel: +86… / WA: +86…」，客户以为要打两个号。
    # 相同时只留一次并注明 —— 与长图、HTML 报价单三处口径一致。
    phone = (profile.get("phone") or "").strip()
    wa = (profile.get("whatsapp") or "").strip()
    same_tel = _contacts.same_number(phone, wa)
    contacts = " / ".join(x for x in (
        (f"{tr('Tel')}: {phone} (WhatsApp)") if same_tel else (
            (f"{tr('Tel')}: {phone}") if phone else ""),
        "" if same_tel else ((f"WA: {wa}") if wa else ""),
        (profile.get("email") or "").strip(),
    ) if x)

    r += 1
    head_start = r
    if co:
        ws[f"A{r}"] = co
        ws[f"A{r}"].font = f_bold
        r += 1
    if nm or ti:
        ws[f"A{r}"] = " · ".join(x for x in (nm, ti) if x)
        ws[f"A{r}"].font = f_normal
        r += 1
    if profile.get("address"):
        ws[f"A{r}"] = profile["address"]
        ws[f"A{r}"].alignment = left
        r += 1
    if contacts:
        ws[f"A{r}"] = contacts
        ws[f"A{r}"].font = f_lab
        r += 1

    # 右侧：单据号 / 日期 / 客户
    r2 = head_start
    info = (
        (_HEAD_LABEL_NO, (order.get("no") or "").strip()),
        (_HEAD_LABEL_DATE, order.get("order_date") or datetime.now().strftime("%Y-%m-%d")),
        (_HEAD_LABEL_BUYER, (order.get("customer") or "").strip()),
    )
    lab_col = get_column_letter(ncol - 3)
    val_col = get_column_letter(ncol - 2)
    for lab, val in info:
        if not val:
            continue
        ws[f"{lab_col}{r2}"] = lab
        ws[f"{lab_col}{r2}"].font = f_lab
        ws[f"{lab_col}{r2}"].alignment = right
        ws.merge_cells(f"{val_col}{r2}:{last_col}{r2}")
        ws[f"{val_col}{r2}"] = val
        ws[f"{val_col}{r2}"].font = f_normal
        ws[f"{val_col}{r2}"].alignment = left
        r2 += 1

    r = max(r, r2) + 1
    for label, value in customer_rows(order):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
        ws.cell(row=r, column=1, value=tr(label) + ": " + str(value)).alignment = left
        ws.row_dimensions[r].height = max(22, _wrapped_lines(str(value), 80) * 16)
        r += 1

    # ---------- 明细表头
    ws.row_dimensions[r].height = 22
    for i, (name, _w) in enumerate(columns, start=1):
        c = ws.cell(row=r, column=i, value=name)
        c.font = f_bold
        c.fill = fill_head
        c.alignment = center
        c.border = box
    header_row = r
    r += 1

    # ---------- 明细行
    first_data = r
    previous_group = None
    for idx, it in enumerate(items, start=1):
        group = it.get("binding_group_id")
        if group is not None and group != previous_group:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
            c = ws.cell(row=r, column=1, value=it["binding_group_label"])
            c.font = f_bold
            c.fill = fill_head
            c.border = box
            c.alignment = left
            ws.row_dimensions[r].height = 24
            r += 1
        previous_group = group
        desc = it.get("product_name") or ""
        sku = (it.get("product_sku") or "").strip()
        if sku and sku not in desc:
            desc = f"{desc}\n{sku}" if desc else sku
        labels = []
        if (it.get("source_album_id") != (data.get("album") or {}).get("id")
                and it.get("source_album_name")):
            labels.append(it["source_album_name"])
        if labels:
            desc = " · ".join(labels) + (f"\n{desc}" if desc else "")
        pct = float(it.get("discount_percent") or 0)
        eff = it.get("effective_unit_cents")
        if eff is None:
            eff = it.get("unit_price_cents") or 0

        # 行折扣标在**品名**后面，不标在「型号」列。
        # 型号列的产品未必有型号 —— 无型号时那里只剩一个「(-8%)」，
        # 客户会以为型号就叫这个。品名是最宽的一列，也最容易被读到。
        reduction = int(it.get("unit_reduction_cents") or 0)
        if pct or reduction:
            from .export_locale import tr
            note = (f"  ({tr('每件减免')} {reduction / 100:.2f})" if reduction else f"  (-{pct:g}%)")
            if "\n" in desc:
                head, tail = desc.split("\n", 1)
                desc = head + note + "\n" + tail
            else:
                desc = desc + note

        vals = (
            idx,
            desc,
            (it.get("variant_label") or "").strip(),
            _cents_to_yuan(eff),
            int(it.get("qty") or 0),
            _unit_en(it.get("unit")),
            _cents_to_yuan(it.get("subtotal_cents")),
        )
        for ci, v in enumerate(vals, start=1):
            c = ws.cell(row=r, column=ci, value=v)
            c.font = f_normal
            c.border = box
            if ci in (1, 5, 6):
                c.alignment = center
            elif ci in (4, 7):
                c.alignment = right
                c.number_format = _MONEY_FMT
            else:
                c.alignment = left
            if ci == 5:
                c.number_format = _QTY_FMT
        ws.row_dimensions[r].height = 30 if "\n" in desc else 22
        r += 1
        if it.get("spec_text"):
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)
            c = ws.cell(row=r, column=1, value=it["spec_text"])
            c.alignment = left
            c.font = f_lab
            ws.row_dimensions[r].height = max(24, _wrapped_lines(it["spec_text"], 110) * 17)
            r += 1
    last_data = r - 1

    # 空单也要有表头 + 金额区，否则导出的文件看起来像坏了
    if last_data < first_data:
        last_data = first_data - 1

    # ---------- 金额分解
    #
    # 标签写在第 1–6 列合并格里，金额写在第 7 列。
    # 与界面/HTML/长图用的是同一份 totals，不重新计算。
    def money_row(label: str, cents, *, bold=False, neg=False):
        nonlocal r
        ws.merge_cells(f"A{r}:{get_column_letter(ncol - 1)}{r}")
        lc = ws[f"A{r}"]
        lc.value = label
        lc.font = f_bold if bold else f_normal
        lc.alignment = right
        vc = ws.cell(row=r, column=ncol,
                     value=(-1 if neg else 1) * _cents_to_yuan(cents))
        vc.number_format = _MONEY_FMT
        vc.font = f_bold if bold else f_normal
        vc.alignment = right
        if bold:
            lc.fill = fill_head
            vc.fill = fill_head
        r += 1

    r += 1
    # 金额块从**小计**开始，不印「货款合计 / 行折扣」两行。
    #
    # 明细行的单价与小计都是**折后**的数（行折扣作用在单价上，
    # 客户在单价列能自己乘一遍验证）。所以客户把 小计 那一列加到底，
    # 得到的就是 subtotal_cents。
    #
    # 若在这里再印「货款合计 13921.60 / 行折扣 −198.48 / 小计 13723.12」，
    # 那三行自身能对上，却和上面那一列对不上：列的和是 13723.12，
    # 而块首写 13921.60，差出来的正好是行折扣。客户拿 SUM() 一验就发现
    # 这张纸有两个「小计」。行折扣的让利已经体现在每一行的单价上，
    # 多印一行只会制造第二个口径。
    #
    # 于是四个出口统一成一条链：
    #   小计 − 整单减免 + 运费 + 税 = 合计（− 定金 = 尾款；分期之和 = 合计）
    money_row("Subtotal", totals.get("subtotal_cents", 0))
    if totals.get("order_discount_cents"):
        money_row("Order discount", totals["order_discount_cents"], neg=True)
    if totals.get("freight_cents"):
        money_row("Freight", totals["freight_cents"])
    if totals.get("tax_cents"):
        lab = (tr("Tax (included)") if totals.get("tax_included")
               else f"{tr('Tax')} ({totals.get('tax_percent', 0):g}%)")
        money_row(lab, totals["tax_cents"])
    money_row(f"{tr('TOTAL')} ({cur})", totals.get("total_cents", 0), bold=True)

    inst = totals.get("installments") or []
    if inst:
        for row in inst:
            money_row(f"{row['label']} ({row['percent']:g}%)", row["cents"])
    else:
        if totals.get("deposit_cents") or totals.get("deposit_percent"):
            money_row(f"{tr('Deposit')} ({totals.get('deposit_percent', 0):g}%)",
                      totals["deposit_cents"])
            money_row("Balance", totals["balance_cents"])

    # ---------- 条款 + 收款信息
    #
    # 为什么在这两栏出现在「金额之后、签章之前」
    # ------------------------------------------
    # 客户读一张 PI 的顺序是「谁开的 → 什么货多少钱 → 怎么付 → 盖章」。
    # 条款与账户属于「怎么付」，必须紧跟在合计下面；放到表头会让金额块
    # 被推低，客户要滚屏才能看到合计。
    #
    # 为什么是两栏并列而不是上下堆叠
    # ------------------------------
    # 这两组信息在语义上互不相干（一边是商务条件，一边是汇款路径），
    # 上下堆叠会让 PI 多出一截空白，而客户真正会抄的就是右栏那几个账号。
    # 并列之后一屏之内一眼扫完。
    #
    # 数据来源是**个人身份**（profiles）。留空 = 不印该行：
    # 客户自提、货到付款的单子印一栏空账户只会让对方困惑。
    terms = [("Payment", (profile.get("pay_terms") or "").strip()),
             ("Lead time", (profile.get("lead_time") or "").strip()),
             ("Validity", (profile.get("validity") or "").strip())]
    bank = [("Bank", (profile.get("bank_name") or "").strip()),
            ("Account name", (profile.get("bank_account_name") or "").strip()),
            ("Account No.", (profile.get("bank_account") or "").strip()),
            ("SWIFT / BIC", (profile.get("bank_swift") or "").strip())]
    terms = [(tr(k), v) for k, v in terms if v]
    bank = [(tr(k), v) for k, v in bank if v]

    if terms or bank:
        r += 1
        # 栏宽按列切：左半 A–C，右半 D–末列。
        # 用 get_column_letter 而不是硬写 "C" / "D" —— 换模板改 _COLUMNS
        # 时这里不该跟着出错。
        mid = max(1, ncol // 2)
        left_end = get_column_letter(mid)
        right_start = get_column_letter(mid + 1)

        def clause_block(top: int, head: str, rows: list[tuple[str, str]],
                         c1: str, c2: str) -> None:
            """
            画一块「标题 + 多行条款」，占两行：一行标题、一行正文。

            正文虽然是多行文本，但 Excel 里「多行」是靠**一个**带
            wrap_text 的合并格撑高的，不是真的占多行。所以推进 r 时
            只能 +2；按条款条数推进会留下一大片空行 —— 那个空白还会
            把签章区推到第二页去。

            rows 为空时**什么都不画**：只填了账户、没填条款的单子，
            左栏印一个光秃秃的「Terms & payment」标题、下面什么都没有，
            客户会以为漏了一页。
            """
            if not rows:
                return
            ws.merge_cells(f"{c1}{top}:{c2}{top}")
            h = ws[f"{c1}{top}"]
            h.value = head
            h.font = f_bold
            h.fill = fill_head
            h.alignment = left

            # 整段写进一个合并格：列宽被明细表锁死，没有「标签列 + 值列」
            # 的余地，多行文本是最接近纸质 PI 的排法，
            # 也不会因为标签长短不一而错位。
            body_top = top + 1
            ws.merge_cells(f"{c1}{body_top}:{c2}{body_top}")
            b = ws[f"{c1}{body_top}"]
            b.value = "\n".join(f"{k}:  {v}" for k, v in rows)
            b.font = f_normal
            b.alignment = Alignment(horizontal="left", vertical="top",
                                    wrap_text=True)

        clause_block(r, "Terms & payment", terms, "A", left_end)
        clause_block(r, "Bank details", bank, right_start, last_col)

        # 行高按**实际折行数**给，不按条数。
        #
        # 条款由用户自由填写、中英混排，一条 80 字的付款说明在 56 字符宽的
        # 栏里会折成两行；按条数给 15pt/条只够一行，下半截就被裁掉了 ——
        # 而那要到打印或转 PDF 时才看得出来。这里用两个栏的合并宽度
        # 各算一遍，取较大者。
        left_w = sum(w for _n, w in columns[:mid])
        right_w = sum(w for _n, w in columns[mid:])
        lines_l = _wrapped_lines(
            "\n".join(f"{k}:  {v}" for k, v in terms), left_w) if terms else 0
        lines_r = _wrapped_lines(
            "\n".join(f"{k}:  {v}" for k, v in bank), right_w) if bank else 0
        ws.row_dimensions[r + 1].height = max(30, 15 * max(lines_l, lines_r))
        r += 2

    for clause in order.get("clauses", []):
        # Use separate rows so arbitrary entry counts paginate naturally.
        # Long values split before Excel's row-height/cell-text limits.
        for start in range(0, len(clause), 600):
            r += 1
            text = clause[start:start + 600]
            ws.merge_cells(f"A{r}:{last_col}{r}")
            cell = ws[f"A{r}"]
            cell.value = text
            cell.font = f_normal
            cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
            ws.row_dimensions[r].height = min(400, max(30, 15 * _wrapped_lines(text, sum(w for _, w in columns))))
    # ---------- 备注 + 签章
    note = (order.get("note") or "").strip()
    r += 1
    if note:
        ws.merge_cells(f"A{r}:{last_col}{r}")
        ws[f"A{r}"] = f"{tr('Note')}: {note}"
        ws[f"A{r}"].font = f_lab
        ws[f"A{r}"].alignment = left
        ws.row_dimensions[r].height = 36
        r += 2
    else:
        r += 1

    ws.merge_cells(f"A{r}:{last_col}{r}")
    ws[f"A{r}"] = "Amounts are subject to final confirmation.  " \
                  "Prices quoted on the date of issue."
    ws[f"A{r}"].font = f_lab
    ws[f"A{r}"].alignment = center

    # ---------- 签章区
    #
    # 一张 PI 要能盖章回传，所以卖方 / 买方各留一块。
    # 位置放在「金额声明」下面而不是表格紧邻的下方：
    # 客户签字前会先看合计，中间隔一行空行，视线才落得住。
    #
    # 用下边框当签字线而不是画一条 line 对象 ——
    # Excel 里插入行时边框会跟着走，图形对象不会。
    r += 2
    sign_row = r
    half = max(1, ncol // 2)
    for label, c_start in (("Seller (signature & stamp)", 1),
                           ("Buyer (signature & stamp)", half + 1)):
        c_end = c_start + half - 1
        ws.merge_cells(
            f"{get_column_letter(c_start)}{sign_row}:"
            f"{get_column_letter(c_end)}{sign_row}")
        cell = ws[f"{get_column_letter(c_start)}{sign_row}"]
        cell.value = label
        cell.font = f_lab
        cell.alignment = left
        for ci in range(c_start, min(c_end, ncol) + 1):
            cc = ws.cell(row=sign_row + 3, column=ci)
            cc.border = Border(bottom=Side(style="thin", color="9A9AA0"))
    ws.row_dimensions[sign_row].height = 18

    from .export_locale import require_ready
    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str) and cell.data_type != "f":
                cell.value = tr(cell.value)
    require_ready()
    if not write:
        return {"rows": len(items), "currency": cur, "total_cents": totals.get("total_cents", 0)}

    # ---------- 落盘
    # dest_dir 允许传 str（调用方多半是从配置里读出来的字符串），
    # 这里统一转 Path —— 否则 dest.mkdir 会报 str has no attribute mkdir。
    dest = Path(dest_dir) if dest_dir else _dir()
    dest.mkdir(parents=True, exist_ok=True)
    no = (order.get("no") or "").strip() or _db.selection_no(order.get("id"))
    cust = (order.get("customer") or "").strip()
    fname = f"PI_{_safe_name(no)}" + (f"_{_safe_name(cust)}" if cust else "") + ".xlsx"
    path = dest / fname

    buf = io.BytesIO()
    wb.save(buf)
    path.write_bytes(buf.getvalue())

    return {
        "path": str(path),
        "filename": path.name,
        "size_bytes": path.stat().st_size,
        "rows": len(items),
        "currency": cur,
        "total_cents": totals.get("total_cents", 0),
    }
