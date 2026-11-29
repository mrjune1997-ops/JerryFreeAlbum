"""联系方式的跨交付物一致性。

同一个个人身份会印在四个地方：长图表头（PNG）、HTML 报价单、
PI 表格（Excel）、身份列表那一行摘要（前端）。
它们各自排版，但**「电话与 WhatsApp 是不是同一个号」必须是同一个答案**。

历史问题：四个地方各写一遍判断，其中一处忘了丢横杠，就会在同一份
生意里出现「这张纸印两个号、那张纸印一个号」的情况。用户不会去比对
两张单据，只会觉得其中一张是错的。

这里锁三件事：
  1. 归一规则本身（+86 138… 与 861380… 是同一个号）
  2. 三个渲染器在「同号」时都只印**一次**，且都标注 WhatsApp
  3. 不是同一个号时三个渲染器都保留两个号（合并才是错）
"""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import card, contacts, db, images as images_mod, quote, sheet

openpyxl = pytest.importorskip("openpyxl")

PHONE = "+86 138 0000 0000"
WA_SAME = "8613800000000"          # 同一个号，换了写法
WA_OTHER = "+86 139 1111 2222"     # 真的另一个号


def _profile(phone=PHONE, wa=WA_SAME):
    return {"name": "潘俊杰", "title": "Sales Director",
            "company": "SAMPLE", "phone": phone, "whatsapp": wa,
            "email": "sales@sample.example"}


# ---------------------------------------------------------------- 归一规则

def test_digits_strips_formatting():
    assert contacts.digits(PHONE) == "8613800000000"
    assert contacts.digits("86-138-0000-0000") == "8613800000000"
    assert contacts.digits("") == ""
    assert contacts.digits(None) == ""


def test_same_number_ignores_punctuation():
    assert contacts.same_number(PHONE, WA_SAME)
    assert contacts.same_number("13800138000", "138 0013 8000")
    # 只有一边带国家码时**不算**同一个号：+86 138… 与 138… 拨出去是不同的线路
    assert not contacts.same_number("13800138000", "+86 138 0013 8000")
    assert not contacts.same_number(PHONE, WA_OTHER)


def test_empty_numbers_are_never_the_same():
    """两边都空不能算「同一个号」—— 否则调用方会把两个空行合成一个。"""
    assert not contacts.same_number("", "")
    assert not contacts.same_number(None, None)
    assert not contacts.same_number("", WA_SAME)


# ---------------------------------------------------------------- 三个渲染器

def test_card_line_prints_number_once_when_same():
    line = card._contact_line(_profile())
    assert line == "+86 138 0000 0000 (WhatsApp)"
    # 号码本身只出现一次：出现两次就是「两个号」的错觉
    assert line.count("138 0000 0000") == 1


def test_card_line_keeps_both_when_different():
    line = card._contact_line(_profile(wa=WA_OTHER))
    assert PHONE in line and WA_OTHER in line
    assert "(WhatsApp)" not in line


def test_card_line_empty_profile():
    assert card._contact_line({}) == ""


def test_quote_prints_number_once_when_same():
    html = quote._profile_lines(_profile())
    plain = re.sub(r"<[^>]+>", " ", html)
    assert plain.count("138 0000 0000") == 1
    assert "WhatsApp" in plain


def test_quote_keeps_both_when_different():
    html = quote._profile_lines(_profile(wa=WA_OTHER))
    plain = re.sub(r"<[^>]+>", " ", html)
    assert plain.count("138 0000 0000") == 1
    assert "139 1111 2222" in plain


# ---------------------------------------------------------------- PI 表格

@pytest.fixture
def sheet_env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "p.db")
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")
    monkeypatch.setattr(sheet, "_SHEET_DIR", tmp_path / "selections")

    conn = db.connect(tmp_path / "p.db")
    with db.transaction(conn):
        aid = db.create_album(conn, "车灯画册", "CNY", 0)
        pid = db.create_product(conn, aid, "H4-6000K", name="LED 前照灯 H4",
                                price_base_cents=12800)
        db.create_profile(conn, name="潘俊杰", title="Sales Director",
                          company="SAMPLE", phone=PHONE, whatsapp=WA_SAME,
                          is_default=True)
        sid = db.create_selection(conn, aid, title="ACME 首发", customer="ACME")
        db.add_selection_item(conn, sid, pid, qty=5)
    conn.close()
    return {"sid": sid, "dir": tmp_path}


def _sheet_text(env):
    conn = db.connect(env["dir"] / "p.db")
    try:
        data = db.selection_detail(conn, env["sid"])
    finally:
        conn.close()
    res = sheet.build(data)
    ws = openpyxl.load_workbook(res["path"]).active
    return " ".join(str(c.value) for row in ws.iter_rows() for c in row
                    if c.value is not None)


def test_sheet_prints_number_once_when_same(sheet_env):
    txt = _sheet_text(sheet_env)
    assert txt.count("138 0000 0000") == 1
    assert "(WhatsApp)" in txt


def test_sheet_keeps_both_when_different(sheet_env):
    conn = db.connect(sheet_env["dir"] / "p.db")
    with db.transaction(conn):
        conn.execute("UPDATE profiles SET whatsapp = ?", (WA_OTHER,))
    conn.close()

    txt = _sheet_text(sheet_env)
    assert "138 0000 0000" in txt and "139 1111 2222" in txt
    assert "(WhatsApp)" not in txt
