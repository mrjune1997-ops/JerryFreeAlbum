from pathlib import Path
p=Path(__file__).resolve().parent.parent / "server/card.py"
s=p.read_text(encoding="utf-8")
start=s.index('    name = _db_safe_album_name(data)\n', s.index('def _paint_header'))
end=s.index('    # 分隔线', start)
s=s[:start]+'''    left_width = max(140, int(inner_w * .47) - (x - PAD))
    name_lines = _wrap(draw, _db_safe_album_name(data), _font(30, True), left_width)
    sub_lines = _wrap(draw, subtitle or "产品分享", _font(22), left_width)
    yy = y + 2
    for text in name_lines:
        draw.text((x, yy), text, font=_font(30, True), fill=C["text"])
        yy += 40
    for text in sub_lines:
        draw.text((x, yy), text, font=_font(22), fill=C["text_2"])
        yy += 32
    right_y = y + 2
    for text, size, bold in _header_profile_lines(data, show_profile, inner_w):
        font = _font(size, bold)
        draw.text((W - PAD - _tw(draw, text, font), right_y), text, font=font, fill=C["text"] if bold else C["text_2"])
        right_y += int(size * 1.5)
    y += _header_height(data, show_profile, inner_w, subtitle)
'''+s[end:]
s=s.replace('    h = PAD + HEAD_H + 2 + GAP', '    h = PAD + _header_height(data, show_profile, inner_w) + 2 + GAP',1)
s=s.replace('    h = PAD + HEAD_H + 2 + GAP', '    h = PAD + _header_height(payloads[0], show_profile, inner_w, title or f"产品清单 · {len(payloads)} 款") + 2 + GAP',1)
s=s.replace('    h = PAD + HEAD_H + 2 + GAP', '    h = PAD + _header_height(data, show_profile, inner_w, _sel_subtitle(data)) + 2 + GAP',1)
# Selection head uses precisely the same album/profile metadata as measurement.
s=s.replace('        "profile": data.get("profile"),\n    }\n    y = _paint_header', '        "profile": data.get("profile"),\n    }\n    y = _paint_header',1)
s += '''

def _header_profile_lines(data, show_profile, inner_w):
    if not show_profile:
        return []
    profile = data.get("profile") or {}
    rows = [(profile.get("company", ""), 22, True),
            (" · ".join(str(profile.get(k) or "") for k in ("name", "title") if profile.get(k)), 20, False),
            (profile.get("address", ""), 18, False),
            (_contact_line(profile), 18, False)]
    result = []
    for text, size, bold in rows:
        for line in _wrap(_tmp_draw(), text, _font(size, bold), int(inner_w * .47)):
            result.append((line, size, bold))
    return result


def _header_height(data, show_profile, inner_w, subtitle=""):
    offset = 0
    for kind, height, width in (("logo_stored", LOGO_MAX_H, 240), ("custlogo_stored", CLOGO_MAX_H, 200)):
        logo = _load_logo(data.get("aid") or (data.get("album") or {}).get("id") if isinstance(data.get("album"), dict) else data.get("aid"), data.get(kind), height, max_w=width)
        if logo is not None:
            offset += logo.width + 18
    width = max(140, int(inner_w * .47) - offset)
    left = len(_wrap(_tmp_draw(), _db_safe_album_name(data), _font(30, True), width)) * 40
    left += len(_wrap(_tmp_draw(), subtitle or "产品分享", _font(22), width)) * 32
    right = sum(int(size * 1.5) for _, size, _ in _header_profile_lines(data, show_profile, inner_w))
    return max(HEAD_H, left + 16, right + 16)
'''
p.write_text(s,encoding="utf-8")
print("Header layouts updated")
