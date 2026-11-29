"""Currency, PI metadata and customer-output language regressions (isolated data)."""
import json
from datetime import date
from pathlib import Path

import pytest

from server import card, db, quote, sheet
from server import export_api as E
from server import export_locale as L
from server import selection_fx as FX


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "pi.db")
    monkeypatch.setattr(FX, "data_root", lambda: tmp_path)
    monkeypatch.setattr(L, "data_root", lambda: tmp_path)
    monkeypatch.setattr(quote, "SELECTIONS_DIR", tmp_path / "out")
    conn = db.connect()
    with db.transaction(conn):
        aid = db.create_album(conn, "SAMPLE2027", "CNY", 0)
        pid = db.create_product(conn, aid, "Y220", name="汽车大灯 Y220", spec={"功率": "60W", "流明": "6000lm", "色温": "6000K"}, price_base_cents=4000)
        seller = db.create_profile(conn, company="SAMPLE LIGHTING", address="No. 20, Industrial Road, Guangzhou", phone="+86 123456", email="sales@example.test", bank_account="123456789", bank_name="ABC Bank")
        sid = db.create_selection(conn, aid, title="PI 2026", customer="Alice", profile_id=seller["id"])
        db.add_selection_item(conn, sid, pid, qty=250)
    yield {"conn": conn, "aid": aid, "pid": pid, "sid": sid, "tmp": tmp_path, "seller": seller}
    conn.close()


def change(env, **kw):
    with db.transaction(env["conn"]):
        db.update_selection(env["conn"], env["sid"], **kw)
    return db.selection_detail(env["conn"], env["sid"])


def test_real_conversion_all_totals_and_percentages(env):
    before = change(env, discount_cents=1600, freight_cents=800, tax_percent=10, deposit_percent=30)
    data = change(env, currency="USD", fx_rate=8)
    assert data["items"][0]["unit_price_cents"] == 500  # CNY 40 = USD 5, never USD 40
    assert data["items"][0]["subtotal_cents"] == 125000
    assert data["order"]["discount_cents"] == 200
    assert data["order"]["freight_cents"] == 100
    assert data["totals"]["tax_cents"] == 12490
    assert data["totals"]["total_cents"] == 137390
    assert data["totals"]["deposit_cents"] == 41217
    assert data["totals"]["deposit_cents"] + data["totals"]["balance_cents"] == data["total_cents"]
    assert data["order"]["tax_percent"] == before["order"]["tax_percent"] == 10
    assert data["order"]["deposit_percent"] == 30
    listed = db.list_selections(env["conn"], env["aid"])[0]
    assert listed["total_cents"] == data["total_cents"]
    assert listed["totals"] == data["totals"]


def test_repeated_switch_has_no_accumulating_rounding(env):
    original = change(env, discount_cents=1777, freight_cents=999, installments=[{"label": "Deposit", "percent": 30}, {"label": "Balance", "percent": 70}])
    for _ in range(20):
        usd = change(env, currency="USD", fx_rate=7.18)
        assert usd["items"][0]["unit_price_cents"] == 557
        assert sum(x["cents"] for x in usd["totals"]["installments"]) == usd["total_cents"]
        returned = change(env, currency="CNY")
        assert returned["totals"] == original["totals"]
        assert returned["items"][0]["unit_price_cents"] == 4000


def test_missing_rate_and_invalid_currency_do_not_change_money(env):
    for target, code in (("USD", "MISSING_FX_RATE"), ("XXX", "BAD_CURRENCY")):
        with pytest.raises(db.MigrateError) as exc:
            change(env, currency=target, note="must roll back")
        assert exc.value.code == code
        data = db.selection_detail(env["conn"], env["sid"])
        assert data["currency"] == "CNY" and data["total_cents"] == 1000000
        assert data["order"]["note"] == ""


def test_boc_per_100_and_latest_snapshot_on_next_currency_switch(env):
    path = env["tmp"] / "fx_latest.json"
    path.write_text(json.dumps({"fetched_at": "2026-11-26", "rows": [{"name": "美元", "cash_buy": 800}]}), encoding="utf-8")
    usd = change(env, currency="USD")
    assert usd["items"][0]["unit_price_cents"] == 500
    path.write_text(json.dumps({"rows": [{"name": "美元", "cash_buy": 600}]}), encoding="utf-8")
    change(env, currency="CNY")
    # Currency refreshes replace the rate used for the next conversion. The
    # original CNY amount is retained, so returning to USD is recalculated
    # directly and does not accumulate the earlier rounding.
    assert change(env, currency="USD")["items"][0]["unit_price_cents"] == 667


def test_new_items_and_manual_prices_use_correct_currency(env):
    change(env, currency="USD", fx_rate=7)
    with db.transaction(env["conn"]):
        p2 = db.create_product(env["conn"], env["aid"], "Y240", price_base_cents=4000)
        result = db.add_selection_item(env["conn"], env["sid"], p2)
    data = db.selection_detail(env["conn"], env["sid"])
    assert data["items"][1]["unit_price_cents"] == 571
    assert data["items"][1]["current_unit_price_cents"] == 571
    change(env, currency="CNY")
    assert db.selection_detail(env["conn"], env["sid"])["items"][1]["unit_price_cents"] == 4000
    change(env, currency="USD")
    with db.transaction(env["conn"]):
        db.update_selection_item(env["conn"], result["item_id"], unit_price_cents=600)
    cny = change(env, currency="CNY")
    assert cny["items"][1]["unit_price_cents"] == 4200
    assert change(env, currency="USD")["items"][1]["unit_price_cents"] == 600


def test_edit_amount_with_currency_change_and_zero(env):
    change(env, discount_cents=500, freight_cents=700)
    data = change(env, currency="USD", fx_rate=8, freight_cents=123, discount_cents=0)
    assert data["order"]["freight_cents"] == 123
    data = change(env, currency="CNY")
    assert data["order"]["freight_cents"] == 984
    assert data["order"]["discount_cents"] == 0


def test_company_customer_order_date_and_parameter_row(env):
    data = change(env, order_no="PI-2026/001", order_date="2026-11-26", customer_info={"company": "ACME", "address": "New York", "phone": "+1 555123", "email": "alice@example.test", "trade_terms": "FOB Guangzhou", "payment_terms": "T/T 30% deposit", "bank_info": "Beneficiary confirmed"})
    assert data["order"]["no"] == "PI-2026/001"
    source = quote.render_detail(data, {})
    for text in ("SAMPLE LIGHTING", "Industrial Road", "ACME", "New York", "+1 555123", "alice@example.test", "FOB Guangzhou", "T/T 30%", "PI-2026/001", "60W", "6000lm", "6000K", 'class="param-row"'):
        assert text in source
    image = card.render_selection_card(data)
    assert image.width == 1240 and image.height > 600
    workbook = sheet.build(data, env["tmp"])
    from openpyxl import load_workbook
    cells = "\n".join(str(c.value or "") for row in load_workbook(workbook["path"]).active for c in row)
    for value in ("Industrial Road", "New York", "60W", "6000lm", "PI-2026/001"):
        assert value in cells


def test_variant_specific_parameters(env):
    with db.transaction(env["conn"]):
        v = db.create_variant(env["conn"], env["pid"], "H7", spec={"功率": "80W"}, price_base_cents=5000)
        db.add_selection_item(env["conn"], env["sid"], env["pid"], variant_id=v)
    it = db.selection_detail(env["conn"], env["sid"])["items"][1]
    assert it["spec"] == {"功率": "80W"}


def test_foreign_outputs_no_chinese_and_no_network(env, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("Export must be offline")
    monkeypatch.setattr("requests.get", no_network)
    data = change(env, language="en", currency="USD", fx_rate=8, order_no="PI-141", customer_info={"company": "ACME", "address": "New York"})
    # Fixed footer/labels and real product fields are collected for review.
    j = E.review(E.ReviewIn(selection_id=env["sid"], language="en"))
    # Some older built-in notices have no dictionary entry yet; reviews must expose them.
    if j["missing"]:
        pytest.fail("Built-in export vocabulary incomplete: " + json.dumps(j["missing"], ensure_ascii=False))
    source = quote.render_detail(data, {})
    from html.parser import HTMLParser
    class Text(HTMLParser):
        def __init__(self): super().__init__(); self.text = ""
        def handle_data(self, text): self.text += text
    parsed = Text(); parsed.feed(source)
    assert not L.CJK.search(parsed.text)
    assert 'lang="en"' in source and "PROFORMA INVOICE" in source
    assert "Power" in source and "6000lm" in source
    assert "$5.00" in source
    card.render_selection_card(data)
    assert not L.CJK.search(E.table(env["sid"], lang="en")["text"])


def test_missing_translation_blocks_output_without_changing_source(env):
    data = change(env, note="这里是尚未翻译的独特客户备注", language="en")
    with pytest.raises(db.MigrateError) as exc:
        quote.build(env["conn"], env["sid"])
    assert exc.value.code == "TRANSLATION_REQUIRED"
    assert not (env["tmp"] / "out").exists()
    assert db.selection_detail(env["conn"], env["sid"])["order"]["note"] == data["order"]["note"]
    L.save_translations("en", [{"source": data["order"]["note"], "translation": "Special customer note"}])
    result = quote.build(env["conn"], env["sid"])
    assert "Special customer note" in Path(result["path"]).read_text(encoding="utf-8")


def test_translation_never_changes_model_or_numeric_values(env):
    with pytest.raises(ValueError):
        L.save_translations("en", [{"source": "车灯 Y220 60W", "translation": "Headlight Y240 80W"}])
    with pytest.raises(ValueError):
        L.save_translations("en", [{"source": "新词汇", "translation": "still 中文"}])


def test_online_translation_drafts_require_explicit_save(env, monkeypatch):
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"responseStatus": 200, "responseData": {"translatedText": "Special note Y220"}}
    calls = []
    monkeypatch.setattr("requests.get", lambda *a, **kw: (calls.append(kw) or Response()))
    result = E.online(E.OnlineIn(language="en", texts=["专用备注 Y220"]))
    assert result["entries"][0]["translation"] == "Special note Y220"
    assert calls[0]["params"]["langpair"] == "zh-CN|en"
    assert not L.overrides()


def test_defaults_migration_backup_and_api(env):
    data = db.selection_detail(env["conn"], env["sid"])
    assert data["order"]["order_date"] == date.today().isoformat()
    from server import profile_api, selection_api
    r = profile_api.profile_update(env["seller"]["id"], profile_api.ProfilePatchIn(address="New seller address"))
    assert r["profile"]["address"] == "New seller address"
    r = selection_api.selection_update(env["sid"], selection_api.SelectionUpdateIn(order_no="MANUAL-001", customer_info={"address": "Customer address"}))
    assert r["order"]["no"] == "MANUAL-001"
    assert E.preview(env["sid"]).status_code == 200
    path = env["tmp"] / "old12.db"
    old = db.connect(path)
    old.execute("PRAGMA user_version=12"); old.commit(); old.close()
    migrated = db.connect(path); migrated.close()
    assert list(env["tmp"].glob("old12.db.bak-*"))
    assert json.loads((env["tmp"] / "migration_report.json").read_text(encoding="utf-8"))["to_schema"] == db.SCHEMA_VERSION


def test_missing_translation_does_not_write_or_replace_excel(env):
    data = change(env, language="en", note="需要客户确认的独特要求")
    dest = env["tmp"] / "excel"
    with pytest.raises(db.MigrateError) as exc:
        sheet.build(data, dest)
    assert exc.value.code == "TRANSLATION_REQUIRED"
    assert not dest.exists()
    dest.mkdir()
    existing = dest / "PI_existing.xlsx"
    existing.write_bytes(b"previous customer document")
    with pytest.raises(db.MigrateError):
        sheet.build(data, dest)
    assert list(dest.iterdir()) == [existing]
    assert existing.read_bytes() == b"previous customer document"


def test_explicit_excel_language_overrides_order_language(env, monkeypatch):
    from openpyxl import load_workbook

    from server import card_api
    monkeypatch.setattr(sheet, "_SHEET_DIR", env["tmp"] / "excel")
    change(env, language="zh-Hans")
    result = card_api.selection_sheet(env["sid"], lang="en")
    text = " ".join(str(c.value or "") for row in load_workbook(result["path"]).active for c in row)
    assert "Power: 60W" in text and not L.CJK.search(text)
    assert db.selection_detail(env["conn"], env["sid"])["order"]["language"] == "zh-Hans"


@pytest.mark.parametrize("language", ["en", "ru", "es", "pt", "ar"])
def test_export_vocabulary_includes_excel_and_parameter_rows(env, language):
    from openpyxl import load_workbook
    data = change(env, language=language, tax_percent=10, deposit_percent=30)
    reviewed = E.review(E.ReviewIn(selection_id=env["sid"], language=language))
    assert reviewed["ready"], reviewed["missing"]
    result = sheet.build(data, env["tmp"], lang=language)
    cells = [str(c.value or "") for row in load_workbook(result["path"]).active for c in row]
    assert not L.CJK.search(" ".join(cells))
    if language != "en":
        assert "PROFORMA INVOICE" not in cells
        assert "Description" not in cells and "Bank details" not in cells
        assert f"{L.dictionaries()[language]['合计']} (CNY)" in cells


def test_customer_outputs_exclude_app_author_but_keep_seller(env, monkeypatch):
    from server.catalogue_transfer import AUTHOR
    data = change(env, language="en")
    source = quote.render_detail(data, {})
    drawn = []
    original = card.Draw.text
    def record(draw, xy, text, *args, **kwargs):
        drawn.append(L.tr(text))
        return original(draw, xy, text, *args, **kwargs)
    monkeypatch.setattr(card.Draw, "text", record)
    card.render_selection_card(data)
    assert any("ABC Bank" in text for text in drawn)
    assert "SAMPLE LIGHTING" in source and any("SAMPLE LIGHTING" in s for s in drawn)
    from openpyxl import load_workbook
    xlsx = sheet.build(data, env["tmp"])
    text = source + " ".join(drawn) + " ".join(str(c.value or "") for row in load_workbook(xlsx["path"]).active for c in row)
    assert AUTHOR["name"] not in text and AUTHOR["contact"] not in text and "Pan Junjie" not in text
    from server import desktop_api
    assert desktop_api.info()["author"] == AUTHOR


def test_complete_archive_preserves_pi_and_currency_sources(env):
    from server import album_archive as archive
    before = change(env, currency="USD", fx_rate=8, discount_cents=75, freight_cents=100,
                    order_no="PI-141", order_date="2026-11-26", language="en",
                    customer_info={"company": "ACME", "address": "New York", "payment_terms": "T/T"})
    path = archive.export_archive(env["conn"], env["aid"], env["tmp"] / "archives")["path"]
    target = db.connect(env["tmp"] / "other.db")
    try:
        restored = archive.restore_archive(target, path)
        sid = restored["idMap"]["selection_orders"][env["sid"]]
        after = db.selection_detail(target, sid)
        for key in ("order_no", "order_date", "language", "customer_info", "fx_snapshot_json", "source_discount_currency", "source_discount_cents", "source_freight_cents"):
            assert after["order"][key] == before["order"][key], key
        assert after["totals"] == before["totals"]
        assert after["items"][0]["spec"] == before["items"][0]["spec"]
        assert after["profile"]["address"] == before["profile"]["address"]
        with db.transaction(target):
            db.update_selection(target, sid, currency="CNY")
        assert db.selection_detail(target, sid)["items"][0]["unit_price_cents"] == 4000
    finally:
        target.close()
