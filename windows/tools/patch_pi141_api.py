from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent


def edit(name, pairs, encoding="utf-8"):
    p = ROOT / name
    s = p.read_text(encoding=encoding)
    for old, new in pairs:
        if old not in s:
            raise ValueError(f"Missing target in {name}: {old[:100]}")
        s = s.replace(old, new, 1)
    p.write_text(s, encoding=encoding)


edit("server/card_api.py", [
    ('    theme: str = Field("light",', '    lang: str | None = None\n    currency: str | None = None\n    theme: str = Field("light",'),
    ('show_profile=body.show_profile)', 'show_profile=body.show_profile, lang=body.lang, currency=body.currency)'),
    ('data, theme=_norm_theme(body.theme), show_profile=body.show_profile)', 'data, theme=_norm_theme(body.theme), show_profile=body.show_profile, lang=body.lang)'),
    ('show_profile=body.show_profile, title=body.title)', 'show_profile=body.show_profile, title=body.title, lang=body.lang, currency=body.currency)'),
    ('def selection_card_file(selection_id: int, theme: str = "light"):', 'def selection_card_file(selection_id: int, theme: str = "light", lang: str | None = None, show_profile: bool = True):'),
    ('_card.render_selection_card(data, theme=_norm_theme(theme))', '_card.render_selection_card(data, theme=_norm_theme(theme), lang=lang, show_profile=show_profile)'),
    ('def selection_sheet(selection_id: int):', 'def selection_sheet(selection_id: int, lang: str | None = None):'),
    ('        res = _sheet.build(data)', '        from .export_locale import scope\n        with scope(lang or data["order"].get("language")):\n            res = _sheet.build(data)'),
    ('def product_card_file(product_id: int, theme: str = "light"):', 'def product_card_file(product_id: int, theme: str = "light", lang: str | None = None, currency: str | None = None, show_profile: bool = True):'),
    ('theme=_norm_theme(theme))\n        finally:', 'theme=_norm_theme(theme), lang=lang, currency=currency, show_profile=show_profile)\n        finally:'),
    ('theme: str = "light", title: str = ""):', 'theme: str = "light", title: str = "", lang: str | None = None, currency: str | None = None, show_profile: bool = True):'),
    ('                                          title=title)', '                                          title=title, lang=lang, currency=currency, show_profile=show_profile)'),
])
p = ROOT / "server/card_api.py"
s = p.read_text(encoding="utf-8")
for route in ('/api/products/{product_id}/card/file', '/api/selections/{selection_id}/card/file', '/api/albums/{album_id}/cards/file'):
    needle = '"download_url": f"' + route + '",'
    replacement = '"download_url": f"' + route + '?theme={_norm_theme(body.theme)}&show_profile={str(body.show_profile).lower()}" + ("&lang=" + body.lang if body.lang else "") + ("&currency=" + body.currency if body.currency else ""),'
    if needle not in s:
        raise ValueError(needle)
    s = s.replace(needle, replacement, 1)
p.write_text(s, encoding="utf-8")

# The export vocabulary is included under assets; these extra modules are dynamic.
edit("desktop/JerryFreeAlbum.spec", [
    ('    "server.quote_pdf",', '    "server.quote_pdf",\n    "server.selection_fx",\n    "server.export_locale",\n    "server.export_view",\n    "server.export_api",'),
])
print("PI API patches applied")
