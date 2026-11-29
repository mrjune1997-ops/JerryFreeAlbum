"""Authenticated mobile adapters to the existing desktop catalogue and PI logic."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, Header
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from . import mobile_api as mobile
from . import db, selection_api, catalogue_transfer, quote, quote_pdf
from .version import __version__

router = APIRouter(prefix="/api/mobile")


def denied(authorization):
    if not mobile._auth(mobile._bearer(authorization)):
        return mobile._err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    return None


@router.get("/capabilities")
def capabilities(authorization: str | None = Header(None)):
    error = denied(authorization)
    if error is not None:
        return error
    return {"ok": True, "version": __version__, "protocol": 1,
            "catalogue_v2": True, "album_branding": True,
            "selection_pdf": True, "selection_edit_v2": True,
            "selection_amount_discount": True,
            "selection_cross_album": True, "device_rename": True}


@router.get("/albums/{album_id}/catalogue")
def catalogue(album_id: int, authorization: str | None = Header(None)):
    error = denied(authorization)
    if error is not None:
        return error
    folder = Path(tempfile.mkdtemp(prefix="jfa-mobile-"))
    conn = db.connect()
    try:
        result = catalogue_transfer.export_catalogue(conn, album_id, folder)
        return FileResponse(result["path"], filename=result["filename"],
                            media_type="application/zip",
                            background=BackgroundTask(shutil.rmtree, folder, ignore_errors=True))
    except db.MigrateError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        return mobile._sel_err(exc)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        conn.close()


@router.get("/selections/{selection_id}/pdf")
def selection_pdf(selection_id: int, authorization: str | None = Header(None)):
    error = denied(authorization)
    if error is not None:
        return error
    conn = db.connect()
    try:
        result = quote_pdf.build(conn, selection_id)
        return FileResponse(result["path"], filename=result["filename"], media_type="application/pdf")
    except db.MigrateError as exc:
        return mobile._sel_err(exc)
    except quote.QuoteError as exc:
        return mobile._err(503, exc.code, exc.message)
    finally:
        conn.close()


@router.patch("/v2/selections/{selection_id}")
def selection_update(selection_id: int, body: selection_api.SelectionUpdateIn,
                     authorization: str | None = Header(None)):
    error = denied(authorization)
    return error if error is not None else selection_api.selection_update(selection_id, body)


@router.post("/v2/selections/{selection_id}/items")
def item_add(selection_id: int, body: selection_api.SelectionItemIn,
             authorization: str | None = Header(None)):
    error = denied(authorization)
    return error if error is not None else selection_api.selection_item_add(selection_id, body)


@router.patch("/v2/selection-items/{item_id}")
def item_update(item_id: int, body: selection_api.SelectionItemPatchIn,
                authorization: str | None = Header(None)):
    error = denied(authorization)
    return error if error is not None else selection_api.selection_item_update(item_id, body)


@router.post("/v2/selections/{selection_id}/bind")
def bind(selection_id: int, body: selection_api.SelectionBindIn,
         authorization: str | None = Header(None)):
    error = denied(authorization)
    return error if error is not None else selection_api.selection_bind(selection_id, body)


@router.patch("/device")
def rename_device(body: dict, authorization: str | None = Header(None)):
    error = denied(authorization)
    if error is not None:
        return error
    name = body.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
        return mobile._err(400, "BAD_NAME", "设备备注须为 1–40 个字符")
    conn = db.connect()
    try:
        with db.transaction(conn):
            conn.execute("UPDATE mobile_devices SET name=? WHERE token=?",
                         (name.strip(), mobile._bearer(authorization)))
        return {"ok": True, "name": name.strip()}
    finally:
        conn.close()
