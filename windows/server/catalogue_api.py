"""Desktop-only offline transfer, preview/merge, and export routes."""
from __future__ import annotations

import json
import hashlib
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from . import catalogue_transfer as transfer, db
from .paths import data_root

router = APIRouter()


@router.get("/api/albums/{album_id}/model-tags")
def model_tag_list(album_id: int):
    """Reusable model-code chips for this album; assigned variants stay independent."""
    with database() as conn:
        db.get_album(conn, album_id)
        rows = conn.execute(
            "SELECT t.id,t.code,t.sort_order,t.created_at,COUNT(v.id) AS used_count "
            "FROM model_tag t "
            "LEFT JOIN products p ON p.album_id=t.album_id "
            "LEFT JOIN product_variants v ON v.product_id=p.id "
            " AND v.code=t.code COLLATE NOCASE "
            "WHERE t.album_id=? GROUP BY t.id "
            "ORDER BY t.sort_order,t.code COLLATE NOCASE,t.id", (album_id,)
        ).fetchall()
        return {"ok": True, "modelTags": [dict(row) for row in rows]}


@router.post("/api/albums/{album_id}/model-tags")
def model_tag_create(album_id: int, body: dict):
    code = str(body.get("code") or "").strip()
    if not code or len(code) > 60 or any(ord(ch) < 32 for ch in code):
        raise HTTPException(status_code=400, detail="型号标签必须为 1–60 个可见字符")
    with database() as conn:
        with db.transaction(conn):
            db.get_album(conn, album_id)
            row = conn.execute(
                "SELECT id,code,sort_order,created_at FROM model_tag "
                "WHERE album_id=? AND code=? COLLATE NOCASE", (album_id, code)
            ).fetchone()
            if row:
                return {"ok": True, "created": False, "modelTag": dict(row)}
            sort_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order),-1)+1 FROM model_tag WHERE album_id=?",
                (album_id,),
            ).fetchone()[0]
            ts = db._ts()
            cur = conn.execute(
                "INSERT INTO model_tag(album_id,code,sort_order,created_at) VALUES(?,?,?,?)",
                (album_id, code, int(sort_order), ts),
            )
            tag = conn.execute("SELECT id,code,sort_order,created_at FROM model_tag WHERE id=?",
                               (cur.lastrowid,)).fetchone()
            return {"ok": True, "created": True, "modelTag": dict(tag)}


@router.delete("/api/model-tags/{tag_id}")
def model_tag_delete(tag_id: int):
    with database() as conn:
        with db.transaction(conn):
            row = conn.execute("SELECT album_id,code FROM model_tag WHERE id=?", (tag_id,)).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="型号标签不存在")
            conn.execute("DELETE FROM model_tag WHERE id=?", (tag_id,))
        return {"ok": True, "albumId": int(row["album_id"]), "code": row["code"]}


@router.post("/api/desktop/product-comparison")
def compare_products(body: dict):
    from .comparison import product_comparison
    with database() as conn:
        return product_comparison(conn, body.get("productIds"), body.get("rankTagIds", []))


@contextmanager
def database():
    conn = db.connect()
    try:
        yield conn
    except (ValueError, TypeError, KeyError, db.MigrateError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        conn.close()


@router.get("/api/albums/{album_id}/catalogue")
def catalogue_export(album_id: int):
    with database() as conn:
        result = transfer.export_catalogue(conn, album_id, data_root() / "packs")
    return FileResponse(result["path"], filename=result["filename"], media_type="application/zip")


@router.get("/api/albums/{album_id}/full-archive/summary")
def full_archive_summary(album_id: int):
    from .album_archive import archive_summary
    with database() as conn:
        return archive_summary(conn, album_id)


@router.get("/api/albums/{album_id}/full-archive")
def full_archive_export(album_id: int):
    from .album_archive import export_archive
    with database() as conn:
        result = export_archive(conn, album_id, data_root() / "packs")
    return FileResponse(result["path"], filename=result["filename"], media_type="application/zip")


@router.post("/api/desktop/price-report/preview")
def report_preview(body: dict):
    with database() as conn:
        return transfer.preview_report(conn, body)


@router.post("/api/desktop/price-report/apply")
def report_apply(body: dict):
    with database() as conn:
        return transfer.apply_report(conn, body["report"], body.get("resolutions", {}), body["expectedFingerprint"])


@router.post("/api/desktop/price-report/undo")
def report_undo():
    with database() as conn:
        return transfer.undo_merge(conn)


@router.get("/api/selections/{selection_id}/pdf")
def selection_pdf(selection_id: int, lang: str | None = None):
    from . import quote, quote_pdf
    with database() as conn:
        try:
            result = quote_pdf.build(conn, selection_id, lang=lang)
        except quote.QuoteError as exc:
            raise HTTPException(status_code=503, detail=exc.message) from exc
    return FileResponse(result["path"], filename=result["filename"], media_type="application/pdf")


@router.get("/api/desktop/migration-report")
def migration_report():
    with database() as conn:
        path = db.Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent / "migration_report.json"
        return {"ok": True, "report": json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None}


@router.patch("/api/variants/{variant_id}/metadata")
def variant_metadata(variant_id: int, body: dict):
    with database() as conn:
        with db.transaction(conn):
            row = conn.execute("SELECT product_id FROM product_variants WHERE id=?", (variant_id,)).fetchone()
            if row is None:
                raise ValueError("型号不存在")
            for field in ("barcode", "min_qty", "sort_order"):
                if field not in body:
                    continue
                value = body[field]
                if field == "barcode":
                    value = str(value or "").strip()[:200]
                elif (value is None and field == "sort_order") or (value is not None and (type(value) is not int or value < 0)):
                    raise ValueError("排序和起订量必须为非负整数")
                conn.execute(f"UPDATE product_variants SET {field}=? WHERE id=?", (value, variant_id))
            album_id = db.get_product(conn, row[0])["album_id"]
            conn.execute("UPDATE product_variants SET updated_at=?,dirty=1 WHERE id=?", (db._ts(), variant_id))
            conn.execute("UPDATE products SET updated_at=?,dirty=1 WHERE id=?", (db._ts(), row[0]))
            db.bump_revision(conn, album_id)
        return {"ok": True, "variants": db.list_variants(conn, row[0])}


def _variant_price_state(conn, product_id):
    product = db.get_product(conn, product_id)
    state = {key: product.get(key) for key in ("pricing_mode", "price_base_cents", "price_override_cents")}
    state["variants"] = [{key: v.get(key) for key in ("id", "price_base_cents", "price_override_cents")}
                         for v in product["variants"]]
    fingerprint = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    return product, fingerprint


@router.get("/api/products/{product_id}/variant-pricing")
def variant_pricing_preview(product_id: int):
    with database() as conn:
        product, fingerprint = _variant_price_state(conn, product_id)
        return {"ok": True, "expectedFingerprint": fingerprint,
                "variantCount": len(product["variants"]),
                "pricedCount": sum(v.get("price_base_cents") is not None or v.get("price_override_cents") is not None
                                   for v in product["variants"])}


@router.post("/api/products/{product_id}/variant-pricing")
def variant_pricing_apply(product_id: int, body: dict):
    mode = body.get("mode")
    value = body.get("price_cents")
    if mode not in ("uniform", "individual"):
        raise HTTPException(status_code=400, detail="请选择统一报价或型号单独报价")
    if mode == "uniform" and (type(value) is not int or not 0 <= value <= 9_007_199_254_740_991):
        raise HTTPException(status_code=400, detail="统一单价必须为非负整数分")
    if mode == "individual":
        value = None
    with database() as conn:
        with db.transaction(conn):
            product, fingerprint = _variant_price_state(conn, product_id)
            db.require_product_price_edit(conn, product_id)
            if body.get("expectedFingerprint") != fingerprint:
                raise ValueError("价格或型号已变化，请重新打开报价设置")
            ts = db._ts()
            # Clear overrides as well, otherwise they mask the freshly entered common price.
            conn.execute("UPDATE product_variants SET price_base_cents=?,price_override_cents=NULL,dirty=1,updated_at=? WHERE product_id=?",
                         (value, ts, product_id))
            # A cleared product fallback must not turn all-unpriced variants back into a priced product.
            fallback = value if not product["variants"] else None
            conn.execute("UPDATE products SET pricing_mode='per_variant',price_base_cents=?,price_override_cents=NULL,dirty=1,updated_at=? WHERE id=?",
                         (fallback, ts, product_id))
            currency = db.get_album(conn, product["album_id"]).base_currency
            for variant in product["variants"]:
                db.set_price_anchor(conn, "variant", variant["id"], "price_base_cents", value, currency)
                db.set_price_anchor(conn, "variant", variant["id"], "price_override_cents", None, currency)
            db.set_price_anchor(conn, "product", product_id, "price_base_cents", fallback, currency)
            db.set_price_anchor(conn, "product", product_id, "price_override_cents", None, currency)
            db.bump_revision(conn, product["album_id"], now=ts)
        return {"ok": True, "product": db.get_product(conn, product_id),
                "album": db.album_summary(conn, product["album_id"]), "affected": len(product["variants"])}
