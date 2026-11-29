"""
产品分享卡片接口：/api/products/{id}/card 与 /api/albums/{aid}/cards。

为什么单独一个 router
--------------------
同 selection_api / profile_api：这块是自成一体的业务（选产品 → 选主题 →
出图 → 落盘 → 告诉前端文件在哪），逻辑边界清楚，塞进 2000 行的 fx_api
只会让它更难读。

为什么返回「路径 + 尺寸」而不是直接回图片字节
------------------------------------------
桌面端要的是「生成后直接弹出图片存储位置」（需求原文）。那条路上
用户下一步的动作是「打开文件」「拖进微信」「发到手机」，都不是「在浏览器里看图」。
给路径 + 一个 /file 接口兜底，与 selection_api 的分享文件同一个思路。

Android 端要走 /file（拿字节存相册），所以两个都给。
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import card as _card
from . import db as _db

router = APIRouter()

#: 这些错误码是「这个 id 不存在」，对应 404；其余（未定价、跨册）是
#: 「参数在业务上不合法」，对应 400。前端据此区分「刷新一下」还是「换个操作」。
_NOT_FOUND = {"NO_ALBUM", "NO_PRODUCT", "NO_VARIANT", "NO_SELECTION"}


def _err(e: _db.MigrateError) -> JSONResponse:
    status = 404 if e.code in _NOT_FOUND else 400
    return JSONResponse(status_code=status, content={"ok": False, "error": {
        "code": e.code, "message": e.message, "detail": e.detail}})


class CardIn(BaseModel):
    """
    生成长图的参数。

    theme 是「客户最终看到的底色」，不是界面主题的镜像：
    浅色界面可以生成暗色卡片（给深色背景的客户群），反之亦然。
    所以它必须能单独指定，不能由服务端去猜。
    """
    lang: str | None = None
    currency: str | None = None
    theme: str = Field("light", description="light | dark")
    show_profile: bool = Field(True, description="是否在表头印个人身份")


class MultiCardIn(CardIn):
    product_ids: list[int] = Field(..., min_length=1, max_length=200)
    title: str = Field("", max_length=60)


def _norm_theme(t: str) -> str:
    return "dark" if (t or "").lower() == "dark" else "light"


@router.post("/api/products/{product_id}/card")
def product_card(product_id: int, body: CardIn):
    """单个产品的分享长图。"""
    try:
        conn = _db.connect()
        try:
            p = _db.get_product(conn, product_id)
            img = _card.render_product_card(
                conn, product_id, theme=_norm_theme(body.theme),
                show_profile=body.show_profile, lang=body.lang, currency=body.currency)
            # 署名到底印上了没有，必须回给前端。
            # 用户勾了「带个人署名」但一条身份都没填时，图会静静地不长署名 ——
            # 界面上勾选框还打着勾，等于骗人。回一个 signed=false 才讲得清。
            signed = bool(body.show_profile and _db.default_profile(conn))
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)

    name = f"{p.get('sku') or p.get('name') or 'product'}_{_norm_theme(body.theme)}"
    path = _card.save_png(img, name)
    return {
        "ok": True,
        "product_id": product_id,
        "path": str(path),
        "filename": path.name,
        "width": img.width,
        "height": img.height,
        "size_bytes": path.stat().st_size,
        "theme": _norm_theme(body.theme),
        "signed": signed,
        "download_url": f"/api/products/{product_id}/card/file?theme={_norm_theme(body.theme)}&show_profile={str(body.show_profile).lower()}" + ("&lang=" + body.lang if body.lang else "") + ("&currency=" + body.currency if body.currency else ""),
    }


@router.post("/api/selections/{selection_id}/card")
def selection_card(selection_id: int, body: CardIn):
    """
    选购单（报价清单）的长图。

    与产品卡片走同一个出图管线（同一套主题、字体、落盘目录），
    所以客户在微信里收到「产品图」和「报价单」时，两张图的观感是一致的 ——
    这正是需求里「出表」和「分享」要的连续感。

    不做金额计算：金额全部来自 db.selection_detail()，那个函数已经
    走 selection_money 算过一遍。这里再算一次就是第二个实现。
    """
    try:
        conn = _db.connect()
        try:
            data = _db.selection_detail(conn, selection_id)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)

    img = _card.render_selection_card(
        data, theme=_norm_theme(body.theme), show_profile=body.show_profile, lang=body.lang)

    order = data.get("order") or {}
    no = (order.get("no") or "").strip() or _db.selection_no(selection_id)
    cust = (order.get("customer") or "").strip()
    name = f"报价单_{no}" + (f"_{cust}" if cust else "")
    path = _card.save_png(img, f"{name}_{_norm_theme(body.theme)}")
    return {
        "ok": True,
        "selection_id": selection_id,
        "path": str(path),
        "filename": path.name,
        "width": img.width,
        "height": img.height,
        "size_bytes": path.stat().st_size,
        "theme": _norm_theme(body.theme),
        "signed": bool(body.show_profile and data.get("profile")),
        "total_cents": (data.get("totals") or {}).get("total_cents"),
        "currency": data.get("currency"),
        "download_url": f"/api/selections/{selection_id}/card/file?theme={_norm_theme(body.theme)}&show_profile={str(body.show_profile).lower()}" + ("&lang=" + body.lang if body.lang else "") + ("&currency=" + body.currency if body.currency else ""),
    }


@router.get("/api/selections/{selection_id}/card/file")
def selection_card_file(selection_id: int, theme: str = "light", lang: str | None = None, show_profile: bool = True):
    """选购单长图的字节版（Android 存相册走这条）。"""
    try:
        conn = _db.connect()
        try:
            data = _db.selection_detail(conn, selection_id)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)

    img = _card.render_selection_card(data, theme=_norm_theme(theme), lang=lang, show_profile=show_profile)
    import io
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    buf.seek(0)
    order = data.get("order") or {}
    no = (order.get("no") or "").strip() or _db.selection_no(selection_id)
    return _png_response(buf, f"报价单_{no}_{_norm_theme(theme)}.png")


@router.post("/api/selections/{selection_id}/sheet")
def selection_sheet(selection_id: int, lang: str | None = None):
    """
    导出 Excel（PI 表格）。

    与长图/分享 HTML 是三个不同的交付物，各有各的场合：
      - 长图  → 微信里直接看，不用点开；
      - HTML  → 对方有电脑、能双击打开、能打印；
      - Excel → 对方要改、要并入采购系统、要财务盖章。

    金额同样全部来自 selection_detail()，不在这里重算。
    """
    try:
        conn = _db.connect()
        try:
            data = _db.selection_detail(conn, selection_id)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)

    from . import sheet as _sheet
    try:
        res = _sheet.build(data, lang=lang)
    except _sheet.SheetError as e:
        # 501 而不是 500：这是「环境缺依赖」，用户装一下就好，
        # 不是程序 bug。前端按 error.detail 原样显示提示。
        return JSONResponse(status_code=501, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})
    except OSError as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": {
            "code": "WRITE_FAILED", "message": "无法写入 Excel 文件",
            "detail": str(e)}})

    return {"ok": True, "selection_id": selection_id, **res}


@router.post("/api/albums/{album_id}/cards")
def album_multi_card(album_id: int, body: MultiCardIn):
    """
    多选产品生成长图。

    只接受本册的产品：跨册生图会让「这份清单属于哪本画册」失去意义，
    而卡片页脚写的就是这本册子的名字。逐个校验而不是信前端。
    """
    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            ids: list[int] = []
            for pid in body.product_ids:
                p = _db.get_product(conn, int(pid))
                if int(p["album_id"]) != album_id:
                    return JSONResponse(status_code=400, content={
                        "ok": False, "error": {
                            "code": "CROSS_ALBUM",
                            "message": "选中的产品里有不属于这本画册的",
                            "detail": f"产品 {pid} 属于画册 {p['album_id']}"}})
                if int(pid) not in ids:
                    ids.append(int(pid))
            img = _card.render_multi_card(
                conn, ids, theme=_norm_theme(body.theme),
                show_profile=body.show_profile, title=body.title, lang=body.lang, currency=body.currency)
            signed = bool(body.show_profile and _db.default_profile(conn))
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)

    name = f"清单_{len(ids)}款_{_norm_theme(body.theme)}"
    path = _card.save_png(img, name)
    return {
        "ok": True,
        "album_id": album_id,
        "count": len(ids),
        "product_ids": ids,
        "path": str(path),
        "filename": path.name,
        "width": img.width,
        "height": img.height,
        "size_bytes": path.stat().st_size,
        "theme": _norm_theme(body.theme),
        "signed": signed,
        "download_url": f"/api/albums/{album_id}/cards/file?theme={_norm_theme(body.theme)}&show_profile={str(body.show_profile).lower()}" + ("&lang=" + body.lang if body.lang else "") + ("&currency=" + body.currency if body.currency else ""),
    }


@router.get("/api/products/{product_id}/card/file")
def product_card_file(product_id: int, theme: str = "light", lang: str | None = None, currency: str | None = None, show_profile: bool = True):
    """
    重新生成并作为附件返回。

    给两种情况兜底：数据目录被改到只读位置（写不进去）、
    Android 端要拿字节存相册。前者是桌面端的「打开所在文件夹」失效，
    后者根本不需要文件路径。
    """
    try:
        conn = _db.connect()
        try:
            p = _db.get_product(conn, product_id)
            img = _card.render_product_card(conn, product_id,
                                            theme=_norm_theme(theme), lang=lang, currency=currency, show_profile=show_profile)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)
    import io
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    buf.seek(0)
    fname = f"{p.get('sku') or p.get('name') or 'product'}_{_norm_theme(theme)}.png"
    return _png_response(buf, fname)


@router.get("/api/albums/{album_id}/cards/file")
def album_multi_card_file(album_id: int, product_ids: str = "",
                          theme: str = "light", title: str = "", lang: str | None = None, currency: str | None = None, show_profile: bool = True):
    """
    多选长图的字节版。product_ids 用逗号分隔 ——
    GET 带 JSON body 在各客户端上支持不一，逗号串最稳。
    """
    raw = [x for x in (product_ids or "").split(",") if x.strip()]
    ids: list[int] = []
    for x in raw:
        try:
            ids.append(int(x.strip()))
        except ValueError:
            return JSONResponse(status_code=400, content={"ok": False, "error": {
                "code": "BAD_IDS", "message": "product_ids 里含非数字",
                "detail": x}})
    if not ids:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NO_PRODUCTS", "message": "没有指定产品",
            "detail": "product_ids 至少给一个"}})
    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            for pid in ids:
                p = _db.get_product(conn, pid)
                if int(p["album_id"]) != album_id:
                    return JSONResponse(status_code=400, content={
                        "ok": False, "error": {
                            "code": "CROSS_ALBUM",
                            "message": "选中的产品里有不属于这本画册的",
                            "detail": f"产品 {pid}"}})
            img = _card.render_multi_card(conn, ids, theme=_norm_theme(theme),
                                          title=title, lang=lang, currency=currency, show_profile=show_profile)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)
    import io
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    buf.seek(0)
    return _png_response(buf, f"清单_{len(ids)}款_{_norm_theme(theme)}.png")


def _png_response(buf, filename: str) -> FileResponse:
    """
    用 FileResponse 需要落盘；这里已经拿到内存字节。
    直接回 Response 更省一次磁盘往返 —— 图片可能 2 MB，写一次读一次不划算。
    """
    from urllib.parse import quote
    from fastapi import Response
    return Response(
        content=buf.getvalue(),
        media_type="image/png",
        headers={
            # 文件名含中文，必须走 RFC 5987 的 filename*；只写 filename
            # 会让部分客户端存成 "???.png"
            "Content-Disposition":
                f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
        })
