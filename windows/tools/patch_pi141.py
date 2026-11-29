from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def edit(name, pairs, encoding="utf-8"):
    p = ROOT / name
    text = p.read_text(encoding=encoding)
    for old, new in pairs:
        if old not in text:
            raise ValueError(f"Missing target in {name}: {old[:90]}")
        text = text.replace(old, new, 1)
    p.write_text(text, encoding=encoding)


edit("server/card.py", [
    ("from . import contacts as _contacts", "from .export_locale import Draw, localized, tr\nfrom .export_view import selection as selection_view, translate_values, customer_rows\nfrom . import contacts as _contacts"),
    ("def render_product_card(", "@localized\ndef render_product_card("),
    ("def render_multi_card(", "@localized\ndef render_multi_card("),
    ("def render_selection_card(", "@localized\ndef render_selection_card("),
    ("    data = _product_payload(conn, product_id)\n", "    data = _prepare_payload(conn, product_id, currency)\n"),
    ("    show_profile: bool = True,\n) -> Image.Image:", "    show_profile: bool = True,\n    currency: str | None = None,\n) -> Image.Image:"),
    ('    title: str = "",\n) -> Image.Image:', '    title: str = "",\n    currency: str | None = None,\n) -> Image.Image:'),
    ('    payloads = [_product_payload(conn, int(pid)) for pid in product_ids]', '    payloads = [_prepare_payload(conn, int(pid), currency) for pid in product_ids]\n    title = tr(title)'),
    ('    C = THEMES.get(theme) or THEMES["light"]\n    inner_w = W - PAD * 2\n\n    order = data.get("order") or {}', '    data = translate_values(selection_view(data))\n    C = THEMES.get(theme) or THEMES["light"]\n    inner_w = W - PAD * 2\n\n    order = data.get("order") or {}'),
    ('        if co and co != name:\n            lines.append((co, _font(20), C["text_2"]))', '        if co and co != name:\n            lines.append((co, _font(20), C["text_2"]))\n        if pr.get("address"):\n            lines.append((pr["address"], _font(18), C["text_2"]))'),
    ('        nm_lines = _wrap(tmp, nm, f_name, name_w)', '        nm_lines = _wrap(tmp, tr(nm), f_name, name_w)'),
    ('        need = 24 + len(nm_lines[:2]) * 32 + len(sub_lines[:1]) * 26 + 24', '        spec_lines = _wrap(tmp, it.get("spec_text", ""), _font(19), inner_w - 40) if it.get("spec_text") else []\n        spec_h = len(spec_lines) * 27 + 20 if spec_lines else 0\n        need = 24 + len(nm_lines) * 32 + len(sub_lines) * 26 + 24'),
    ('"nm_lines": nm_lines[:2],\n            "sub_lines": sub_lines[:1],\n            "h": max(ROW_H, need),', '"nm_lines": nm_lines,\n            "sub_lines": sub_lines,\n            "spec_lines": spec_lines,\n            "spec_h": spec_h,\n            "h": max(ROW_H, need) + spec_h,'),
    ('        h = r["h"]\n        # 隔行浅底', '        h = r["h"] - r.get("spec_h", 0)\n        # 隔行浅底'),
    ('        y += h\n\n    return y\n\n\ndef _sel_clause_rows', '        y += h\n        if r.get("spec_lines"):\n            draw.rectangle([PAD, y, PAD + inner_w, y + r["spec_h"]], fill=C["card_2"])\n            for ln in r["spec_lines"]:\n                draw.text((PAD + 20, y + 8), ln, font=f_sku, fill=C["text_2"])\n                y += 27\n            y += 20\n\n    return y\n\n\ndef _sel_clause_rows'),
    ('    h += _sel_table_height(rows)', '    h += _selection_meta_height(data, inner_w)\n    h += _sel_table_height(rows)'),
    ('    y += GAP\n    y = _paint_sel_table(canvas, draw, rows, C, y, inner_w)', '    y = _paint_selection_meta(draw, data, C, y, inner_w)\n    y += GAP\n    y = _paint_sel_table(canvas, draw, rows, C, y, inner_w)'),
])

p = ROOT / "server/card.py"
s = p.read_text(encoding="utf-8")
s = s.replace('ImageDraw.Draw(', '_draw(')
s = s.replace('    try:\n        return int(draw.textlength(s, font=font))', '    s = tr(s)\n    try:\n        return int(draw.textlength(s, font=font))')
# _wrap must translate the whole field before it is split into lines/characters.
s = s.replace('    if not s:\n', '    s = tr(s)\n    if not s:\n', 1)
s += '''

def _draw(*args, **kwargs):
    return Draw(ImageDraw.Draw(*args, **kwargs))


def _prepare_payload(conn, product_id, currency=None):
    from . import db
    from .selection_fx import snapshot, convert
    data = _product_payload(conn, product_id)
    data["album_name"] = tr(data["album"].name)
    source = data["currency"]
    if currency and currency != source:
        rates = snapshot({}, {source, currency})
        if data["final_cents"] is not None:
            data["final_cents"] = convert(data["final_cents"], source, currency, rates)
        for row in data["variants"]:
            if row["price_cents"] is not None:
                row["price_cents"] = convert(row["price_cents"], source, currency, rates)
        data["currency"] = currency
    return translate_values(data)


def _selection_meta_lines(data, inner_w):
    order = data.get("order") or {}
    entries = [("日期", order.get("order_date") or str(order.get("created_at") or "")[:10])]
    entries += customer_rows(order)
    if order.get("note"):
        entries.append(("备注", order["note"]))
    lines = []
    for label, value in entries:
        lines.extend(_wrap(_tmp_draw(), tr(label) + ": " + tr(value), _font(21), inner_w - 12))
    return lines


def _selection_meta_height(data, inner_w):
    return len(_selection_meta_lines(data, inner_w)) * 32 + 12


def _paint_selection_meta(draw, data, C, y, inner_w):
    for line in _selection_meta_lines(data, inner_w):
        draw.text((PAD, y), line, font=_font(21), fill=C["text_2"])
        y += 32
    return y + 12
'''
p.write_text(s, encoding="utf-8")

edit("server/sheet.py", [
    ('    order = data.get("order") or {}', '    from .export_view import selection, customer_rows, translate_values\n    from .export_locale import tr\n    data = translate_values(selection(data))\n    order = data.get("order") or {}'),
    ('    if contacts:\n', '    if profile.get("address"):\n        ws[f"A{r}"] = profile["address"]\n        ws[f"A{r}"].alignment = left\n        r += 1\n    if contacts:\n'),
    ('(_HEAD_LABEL_DATE, datetime.now().strftime("%Y-%m-%d"))', '(_HEAD_LABEL_DATE, order.get("order_date") or datetime.now().strftime("%Y-%m-%d"))'),
    ('    r = max(r, r2) + 1\n', '    r = max(r, r2) + 1\n    for label, value in customer_rows(order):\n        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)\n        ws.cell(row=r, column=1, value=tr(label) + ": " + str(value)).alignment = left\n        ws.row_dimensions[r].height = max(22, _wrapped_lines(str(value), 80) * 16)\n        r += 1\n'),
    ('        r += 1\n    last_data = r - 1', '        r += 1\n        if it.get("spec_text"):\n            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=ncol)\n            c = ws.cell(row=r, column=1, value=it["spec_text"])\n            c.alignment = left\n            c.font = f_lab\n            ws.row_dimensions[r].height = max(24, _wrapped_lines(it["spec_text"], 110) * 17)\n            r += 1\n    last_data = r - 1'),
    ('    wb.save(buf)', '    for row in ws.iter_rows():\n        for cell in row:\n            if isinstance(cell.value, str) and cell.data_type != "f":\n                cell.value = tr(cell.value)\n    wb.save(buf)'),
    ('"rows": max(0, last_data - first_data + 1)', '"rows": len(items)'),
])

edit("server/version.py", [('__version__ = "1.4.0"', '__version__ = "1.4.1"')])
print("PI 1.4.1 renderer patches applied")
