"""同一张选购单，四处交付物的**金额必须逐项相等**。

四个出口
--------
  界面     —— 前端 JS（与 selection_money.py 逐行同构，由 check_money.py 对拍）
  长图     —— server/card.py，给微信里直接看
  HTML     —— server/quote.py，给有电脑的客户双击打开、打印
  PI 表格  —— server/sheet.py，给要改数字、要财务盖章的客户

它们各自格式化（元/分、千分位、货币符号），但**同一个口径必须同一个数**。
出过的真实问题：Excel 里 Subtotal 之后再减一次行折扣，纸面自己的加法
算不通（16802.08 vs 19466.09）。客户不会去比对四份单据，只会觉得
「你给的两个价不一样」。

这里不比文案，只比数字：把两种交付物里的金额抓成浮点，逐个对齐
selection_money 的 totals。文案对不上顶多难看，数字对不上会丢单。
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, images as images_mod, quote, sheet

openpyxl = pytest.importorskip("openpyxl")

MONEY_RE = re.compile(r"[-−]?[¥$€£]?\s?[\d,]+\.\d{2}")


@pytest.fixture
def env(tmp_path, monkeypatch):
    """一张「什么条款都有」的单子：行折扣 + 整单减免 + 运费 + 6% 税 + 三期。"""
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "d.db")
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(sheet, "_SHEET_DIR", tmp_path / "selections")

    conn = db.connect(tmp_path / "d.db")
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯画册", "USD", 10)
        p1 = db.create_product(conn, aid, "FL-200", name="LED Flood Light FL-200",
                               category="Flood Light", price_base_cents=18800)
        p2 = db.create_product(conn, aid, "Y220", name="LED Headlight Y220",
                               category="Headlight", price_base_cents=26000)
        db.create_profile(conn, name="潘俊杰", title="Sales Director",
                          company="SAMPLE LIGHTING CO., LTD.",
                          phone="+86 138 0000 0000",
                          whatsapp="+86 138 0000 0000", is_default=True)
        sid = db.create_selection(conn, aid, title="ACME 2027 首批",
                                  customer="ACME Trading")
        db.add_selection_item(conn, sid, p1, qty=12, unit="pcs")
        db.add_selection_item(conn, sid, p2, qty=40, unit="sets")
        rows = conn.execute(
            "SELECT id FROM selection_items ORDER BY id").fetchall()
        db.update_selection_item(conn, int(rows[0]["id"]), discount_percent=8)
        db.update_selection(conn, sid, discount_cents=80000, freight_cents=120000,
                            tax_percent=6, deposit_percent=30,
                            installments=[{"label": "Deposit", "percent": 30},
                                          {"label": "Before shipment", "percent": 40},
                                          {"label": "After arrival", "percent": 30}])
    conn.close()
    return {"sid": sid, "dir": tmp_path}


def _data(env):
    conn = db.connect(env["dir"] / "d.db")
    try:
        return db.selection_detail(conn, env["sid"])
    finally:
        conn.close()


def _yuan(cents: int) -> float:
    return round(int(cents) / 100, 2)


def _quote_amounts(env) -> list[float]:
    """HTML 报价单表尾里出现的所有金额（按出现顺序）。"""
    data = _data(env)
    html = quote._totals_rows(data, data.get("currency") or "USD")
    plain = re.sub(r"<[^>]+>", " ", html)
    out = []
    for m in MONEY_RE.findall(plain):
        s = m.replace("−", "-").replace(",", "")
        s = re.sub(r"[^\d.\-]", "", s)
        if s:
            out.append(round(float(s), 2))
    return out


def _sheet_numbers(env) -> list[float]:
    """PI 表格里所有数值单元格（金额是数字，不是字符串）。"""
    data = _data(env)
    res = sheet.build(data)
    ws = openpyxl.load_workbook(res["path"]).active
    out = []
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                out.append(round(float(c.value), 2))
    return out


def test_quote_and_sheet_agree_on_every_total(env):
    """同一份 totals，两种纸面上的数字必须逐个出现。

    注意「行折扣」不在比对项里：它作用在明细单价上，已经被摊进每一行，
    金额块从小计开始 —— 四个出口都按这个口径（见 test_sheet 的同名断言）。
    """
    t = _data(env)["totals"]
    expect = {
        "subtotal_cents": _yuan(t["subtotal_cents"]),
        # 减免在两个出口里都带负号（HTML 是「−¥800.00」，Excel 是 -800）
        "order_discount_cents": -_yuan(t["order_discount_cents"]),
        "freight_cents": _yuan(t["freight_cents"]),
        "tax_cents": _yuan(t["tax_cents"]),
        "total_cents": _yuan(t["total_cents"]),
    }

    qa = _quote_amounts(env)
    sn = _sheet_numbers(env)

    for key, val in expect.items():
        assert val in qa, f"HTML 报价单里找不到 {key}={val}（已有 {qa}）"
        assert val in sn, f"PI 表格里找不到 {key}={val}（已有 {sn}）"

    # 两个出口都不能再出现「行折扣」这个第二口径的减项
    assert _yuan(t["gross_cents"]) not in qa or \
        _yuan(t["gross_cents"]) == _yuan(t["subtotal_cents"]), \
        "HTML 里出现了折扣前的货款合计，会和小计列打起来"


def test_installments_sum_to_total_in_both(env):
    t = _data(env)["totals"]
    inst = [r["cents"] for r in t["installments"]]
    assert sum(inst) == t["total_cents"]

    qa = _quote_amounts(env)
    sn = _sheet_numbers(env)
    for c in inst:
        assert _yuan(c) in qa
        assert _yuan(c) in sn


def test_sheet_arithmetic_closes_vertically(env):
    """纸面上从上往下加，必须能一路加到合计。

    这条是那次真事故的复核：曾把 Subtotal 排在行折扣下面，客户按列加
    得到 16802.08，合计写 19466.09。现在的口径是块首即小计、折扣已摊进
    单价，所以：小计 − 整单减免 + 运费 + 税 = 合计，且块首小计等于明细列和。
    """
    data = _data(env)
    res = sheet.build(data)
    ws = openpyxl.load_workbook(res["path"]).active

    labels: list[str] = []
    amounts: list[float] = []
    for row in ws.iter_rows(min_col=1, max_col=ws.max_column):
        lab = row[0].value
        nums = [c.value for c in row
                if isinstance(c.value, (int, float)) and not isinstance(c.value, bool)]
        if isinstance(lab, str) and nums:
            labels.append(lab.strip())
            amounts.append(round(float(nums[-1]), 2))

    def idx(prefix: str) -> int:
        for i, s in enumerate(labels):
            if s.startswith(prefix):
                return i
        raise AssertionError(f"找不到行 {prefix}：{labels}")

    assert idx("Subtotal") < idx("TOTAL")
    assert not any(s.startswith(("Goods amount", "Line discount")) for s in labels), \
        f"金额块里不该再有第二个小计口径：{labels}"

    # 减免行在表里是负数（money_row(neg=True)），所以这里直接按列求和，
    # 不再按标签加或减 —— 那样会把负数再减一次，正好算成两笔减免。
    run = amounts[idx("Subtotal")]
    for i in range(idx("Subtotal") + 1, idx("TOTAL")):
        run += amounts[i]
    assert round(run, 2) == amounts[idx("TOTAL")], \
        f"逐行相加 {run} ≠ 合计 {amounts[idx('TOTAL')]}"
