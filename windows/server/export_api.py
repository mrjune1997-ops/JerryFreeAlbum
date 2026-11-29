"""Customer-document language review and explicit online dictionary enrichment."""
from __future__ import annotations

import html
import re

from fastapi import APIRouter
from pydantic import BaseModel, Field

from . import db
from . import export_locale as L

router = APIRouter()


@router.get("/api/selections/{selection_id}/preview")
def preview(selection_id: int, lang: str | None = None):
    from pathlib import Path

    from fastapi.responses import HTMLResponse

    from . import quote
    conn = db.connect()
    try:
        result = quote.build(conn, selection_id, lang=lang)
        return HTMLResponse(Path(result["path"]).read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})
    finally:
        conn.close()


@router.get("/api/selections/{selection_id}/table")
def table(selection_id: int, lang: str | None = None):
    from .export_view import customer_rows, selection, translate_values
    conn = db.connect()
    try:
        raw = db.selection_detail(conn, selection_id)
    finally:
        conn.close()
    with L.scope(lang or raw["order"].get("language")):
        data = translate_values(selection(raw))
        order, cur, totals = data["order"], data["currency"], data["totals"]
        rows = [[L.tr("单号"), order["no"], L.tr("日期"), order["order_date"], cur],
                [L.tr("客户"), order.get("customer", "")]]
        profile = data.get("profile") or {}
        rows.append([L.tr("卖方"), profile.get("company", ""), profile.get("address", ""), profile.get("phone", ""), profile.get("email", "")])
        rows += [[L.tr(k), v] for k, v in customer_rows(order)]
        rows.append([L.tr(s) for s in ("产品名称", "型号", "单价", "数量", "单位", "小计")])
        previous_group = None
        for it in data["items"]:
            if it.get("binding_group_id") is not None and it["binding_group_id"] != previous_group:
                rows.append([it["binding_group_label"]])
            previous_group = it.get("binding_group_id")
            rows.append([it["product_name"], it["variant_label"], f'{it["effective_unit_cents"]/100:.2f}', it["qty"], it["unit"], f'{it["subtotal_cents"]/100:.2f}'])
            if it.get("spec_text"):
                rows.append([it["spec_text"]])
        for label, key in (("小计", "subtotal_cents"), ("整单减免", "order_discount_cents"), ("运费", "freight_cents"), ("税额", "tax_cents"), ("合计", "total_cents")):
            rows.append([L.tr(label), f'{totals[key]/100:.2f}', cur])
        for row in totals.get("installments") or []:
            rows.append([L.tr(row["label"]), f'{row["percent"]:g}%', f'{row["cents"]/100:.2f}', cur])
        if not totals.get("installments") and totals.get("deposit_percent"):
            rows += [[L.tr("定金"), f'{totals["deposit_percent"]:g}%', f'{totals["deposit_cents"]/100:.2f}', cur],
                     [L.tr("尾款"), f'{totals["balance_cents"]/100:.2f}', cur]]
        if order.get("note"):
            rows.append([L.tr("备注"), order["note"]])
        rows += [[L.tr("补充条款"), value] for value in order.get("clauses", [])]
        # Tabs/newlines in customer-entered fields must not alter the table shape.
        text = "\n".join("\t".join(str(v).replace("\t", " ").replace("\r", " ").replace("\n", " / ") for v in row) for row in rows)
        return {"ok": True, "text": text, "currency": cur, "total_cents": totals["total_cents"]}


class ReviewIn(BaseModel):
    selection_id: int | None = None
    product_ids: list[int] = Field(default_factory=list, max_length=200)
    language: str = "en"
    currency: str | None = None


@router.post("/api/exports/review")
def review(body: ReviewIn):
    from . import card, quote, sheet
    missing = set()
    lang = L.normalize(body.language)
    conn = db.connect()
    try:
        if body.selection_id:
            data = db.selection_detail(conn, body.selection_id)
            quote.render_detail(data, {}, lang=lang, missing=missing)
            card.render_selection_card(data, lang=lang, missing=missing)
            sheet.review(data, lang=lang, missing=missing)
        elif body.product_ids:
            for pid in body.product_ids:
                card.render_product_card(conn, pid, lang=lang, currency=body.currency, missing=missing)
            card.render_multi_card(conn, body.product_ids, lang=lang, currency=body.currency, missing=missing)
        else:
            raise db.MigrateError("NO_EXPORT_TARGET", "先选择清单或产品")
    finally:
        conn.close()
    # Rendering may encounter wrapped fragments of the same missing source.
    return {"ok": True, "language": lang, "ready": not missing,
            "missing": [{"source": s, "translation": ""} for s in sorted(missing)],
            "provider": "MyMemory", "network_on_export": False}


class TranslationIn(BaseModel):
    language: str
    entries: list[dict[str, str]] = Field(default_factory=list, max_length=200)


@router.post("/api/exports/translations")
def save(body: TranslationIn):
    try:
        count = L.save_translations(body.language, body.entries)
    except ValueError as exc:
        raise db.MigrateError("BAD_TRANSLATION", str(exc)) from exc
    return {"ok": True, "saved": count}


class OnlineIn(BaseModel):
    language: str
    texts: list[str] = Field(default_factory=list, max_length=40)


@router.post("/api/exports/translate")
def online(body: OnlineIn):
    """User-triggered public MyMemory API; draft only, never auto-save."""
    import requests
    lang = L.normalize(body.language)
    if lang == "zh-Hans" or any(not s.strip() or len(s.encode("utf-8")) > 500 for s in body.texts):
        raise db.MigrateError("BAD_TRANSLATION", "每条原文最多 500 字节，请选择非中文目标语种")
    entries, errors = [], []
    # Bound latency; partial successes remain reviewable after quota/network errors.
    for source in dict.fromkeys(body.texts):
        try:
            response = requests.get("https://api.mymemory.translated.net/get",
                                    params={"q": source, "langpair": "zh-CN|" + lang}, timeout=(4, 12))
            response.raise_for_status()
            payload = response.json()
            if str(payload.get("responseStatus")) != "200":
                raise ValueError(str(payload.get("responseDetails") or "Translation service unavailable"))
            translated = html.unescape(str(payload["responseData"]["translatedText"])).strip()
            if not translated or L.CJK.search(translated):
                raise ValueError("返回的译文仍含中文，请手动填写")
            tokens = re.findall(r"[A-Za-z]+[0-9][A-Za-z0-9._/-]*|\d+(?:\.\d+)?", source)
            if any(token not in translated for token in tokens):
                raise ValueError("译文改变了型号或数值，请手动校对")
            entries.append({"source": source, "translation": translated})
        except (requests.RequestException, ValueError, KeyError) as exc:
            errors.append({"source": source, "message": str(exc)[:240]})
            if isinstance(exc, requests.RequestException) or "LIMIT" in str(exc).upper():
                break
    return {"ok": True, "entries": entries, "errors": errors, "saved": False, "provider": "MyMemory"}
