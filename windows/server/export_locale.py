"""Shared customer-output vocabulary, reviewed overrides, and opt-in translation.

Rendering is offline. Networking is only performed by the explicit translation
endpoint, and never during preview, printing, HTML/PDF or image generation.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import html
import json
import re
import threading
from functools import lru_cache
from html.parser import HTMLParser

from .paths import data_root, resource_root

LANGUAGES = ("zh-Hans", "en", "ru", "es", "pt", "ar")
CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_state = contextvars.ContextVar("export_locale", default=None)
_lock = threading.RLock()


def normalize(lang):
    if lang in (None, "", "zh", "zh-CN"):
        return "zh-Hans"
    if lang not in LANGUAGES:
        from .db import MigrateError
        raise MigrateError("BAD_LANGUAGE", "不支持的导出语言")
    return lang


@lru_cache(maxsize=1)
def dictionaries():
    return json.loads((resource_root() / "server/assets/export_i18n.json").read_text(encoding="utf-8"))


def overrides():
    try:
        return json.loads((data_root() / "export_translations.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_translations(lang, entries):
    lang = normalize(lang)
    if lang == "zh-Hans" or not isinstance(entries, list) or len(entries) > 200:
        raise ValueError("请选择目标语种，每次最多保存 200 条")
    clean = {}
    for entry in entries:
        source, target = entry.get("source"), entry.get("translation")
        if not isinstance(source, str) or not isinstance(target, str) or not source.strip() or not target.strip():
            raise ValueError("原文和译文不能为空")
        if max(len(source), len(target)) > 4000 or CJK.search(target):
            raise ValueError("译文过长或仍含中文，请先校对")
        # Do not silently change SKU, numeric specifications or account numbers.
        tokens = re.findall(r"[A-Za-z]+[0-9][A-Za-z0-9._/-]*|\d+(?:\.\d+)?", source)
        if any(token not in target for token in tokens):
            raise ValueError("译文需要保留原文中的型号、编号和数值")
        clean[source.strip()] = target.strip()
    with _lock:
        stored = overrides()
        stored.setdefault(lang, {}).update(clean)
        path = data_root() / "export_translations.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
    return len(clean)


@contextlib.contextmanager
def scope(lang, *, missing=None):
    lang = normalize(lang)
    state = {"lang": lang, "missing": missing if missing is not None else set(), "strict": missing is None,
             "dict": {**dictionaries().get(lang, {}), **overrides().get(lang, {})}}
    state["replacements"] = sorted((s for s in state["dict"] if CJK.search(s)), key=len, reverse=True)
    token = _state.set(state)
    try:
        yield state
        require_ready()
    finally:
        _state.reset(token)


def require_ready():
    """Validate before writing any customer artifact; reviews only collect."""
    state = _state.get()
    if state and state["strict"] and state["missing"]:
        from .db import MigrateError
        raise MigrateError("TRANSLATION_REQUIRED", "有内容尚未翻译，请先打开“翻译校对”", json.dumps(sorted(state["missing"]), ensure_ascii=False))


def tr(text):
    text = str(text or "")
    state = _state.get()
    if not state or state["lang"] == "zh-Hans":
        return text
    stripped = text.strip()
    mapping = state["dict"]
    if stripped in mapping:
        return text.replace(stripped, mapping[stripped])
    if not CJK.search(text):
        return text
    result = text
    for source in state["replacements"]:
        result = result.replace(source, mapping[source])
    if CJK.search(result):
        # A wrapped line should not create extra dictionary entries for parts
        # of a field already reported in full.
        if not any(stripped != s and stripped in s for s in state["missing"]):
            state["missing"].add(stripped)
        return text
    return result.replace("（", " (").replace("）", ")").replace("：", ": ").replace("｜", " | ")


class _HTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.skip += 1
        attrs = [(k, tr(v) if k in ("title", "alt", "aria-label") else v) for k, v in attrs]
        self.out.append("<" + tag + "".join(" " + k + (f'="{html.escape(v, quote=True)}"' if v is not None else "") for k, v in attrs) + ">")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.skip -= 1
        self.out.append("</" + tag + ">")

    def handle_decl(self, decl):
        self.out.append("<!" + decl + ">")

    def handle_data(self, data):
        self.out.append(re.sub(r"/\*.*?\*/", "", data, flags=re.DOTALL) if self.skip else html.escape(tr(data), quote=False))


def translate_html(source):
    state = _state.get()
    if not state or state["lang"] == "zh-Hans":
        return source
    parser = _HTML()
    parser.feed(source)
    result = "".join(parser.out)
    lang = state["lang"]
    return result.replace('lang="zh-CN"', f'lang="{lang}" dir="{"rtl" if lang == "ar" else "ltr"}"')


def localized(fn):
    """Apply the locale for a complete image render, including measurements."""
    @functools.wraps(fn)
    def wrapped(*args, lang=None, missing=None, **kwargs):
        if lang is None and args and isinstance(args[0], dict):
            lang = (args[0].get("order") or {}).get("language")
        with scope(lang, missing=missing):
            return fn(*args, **kwargs)
    return wrapped


class Draw:
    def __init__(self, draw):
        self.draw = draw

    def __getattr__(self, key):
        return getattr(self.draw, key)

    def text(self, xy, text, *args, **kwargs):
        return self.draw.text(xy, tr(text), *args, **kwargs)

    def textlength(self, text, *args, **kwargs):
        return self.draw.textlength(tr(text), *args, **kwargs)

    def textbbox(self, xy, text, *args, **kwargs):
        return self.draw.textbbox(xy, tr(text), *args, **kwargs)
