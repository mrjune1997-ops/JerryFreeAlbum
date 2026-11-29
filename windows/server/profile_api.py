"""
个人身份（名片）接口：/api/profiles。

为什么单独一个 router
--------------------
和 selection_api / desktop_api 同一个理由：这是一小块自成一体的业务
（维护几张名片、指定哪张是默认），逻辑边界清楚。塞进 fx_api 会再给那个
2000 行的文件加两百行，而且它和汇率、打包没有任何关系。

为什么是应用级而不是册级
-----------------------
同一个人拿不同画册谈不同客户，名片只有一张。按册存等于让用户在每本画册里
重复填一遍姓名电话，而那种重复最终一定会有几个册填得不一样 ——
客户收到两张表头不同的报价单，会以为是两家公司。

错误约定与其他 router 一致：{ok:false, error:{code, message, detail}}。
"""

from __future__ import annotations

from fastapi import APIRouter, UploadFile, File
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import db as _db

router = APIRouter()


@router.put("/api/profiles/{profile_id}/stamp")
async def profile_stamp_upload(profile_id: int, file: UploadFile = File(...)):
    import base64
    import io
    from PIL import Image, UnidentifiedImageError
    raw = await file.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        return JSONResponse(status_code=400, content={"ok": False, "error": {"message": "电子章 PNG 不能超过 4 MB"}})
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.format != "PNG" or source.width * source.height > 16_000_000:
                raise ValueError
            source.load()
            stamp = source.convert("RGBA")
            stamp.thumbnail((800, 800))
            out = io.BytesIO()
            stamp.save(out, "PNG")
    except (ValueError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
        return JSONResponse(status_code=400, content={"ok": False, "error": {"message": "请上传有效的 PNG 电子章"}})
    return _set_stamp(profile_id, "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii"))


@router.delete("/api/profiles/{profile_id}/stamp")
def profile_stamp_delete(profile_id: int):
    return _set_stamp(profile_id, "")


def _set_stamp(profile_id: int, value: str):
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                _db.get_profile(conn, profile_id)
                conn.execute("UPDATE profiles SET stamp_data=?,updated_at=? WHERE id=?", (value, _db._ts(), profile_id))
            return {"ok": True, "profile": _db.get_profile(conn, profile_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)

#: 指向不存在资源 → 404；业务上不合法 → 400。
_NOT_FOUND = {"NO_PROFILE"}


def _err(e: _db.MigrateError) -> JSONResponse:
    status = 404 if e.code in _NOT_FOUND else 400
    return JSONResponse(status_code=status, content={"ok": False, "error": {
        "code": e.code, "message": e.message, "detail": e.detail}})


class ProfileIn(BaseModel):
    """
    新建 / 修改共用一个模型。

    六个字段都可空：有人只填名字，有人只填 WhatsApp。
    不做「公司必填」这类校验 —— 逼着填一个假公司名比留空更糟。

    PI 字段（pay_terms / bank_* 等）同属「我方信息」，跟着名片走：
    换一套收款账户往往就是换主体或换人出面，两者是一件事。
    全部可空 —— 留空等于 PI 上不印那一栏。
    """
    name: str = Field("", max_length=60)
    title: str = Field("", max_length=60)
    company: str = Field("", max_length=120)
    address: str = Field("", max_length=500)
    phone: str = Field("", max_length=40)
    whatsapp: str = Field("", max_length=40)
    email: str = Field("", max_length=120)
    pay_terms: str = Field("", max_length=200)
    lead_time: str = Field("", max_length=60)
    validity: str = Field("", max_length=60)
    bank_name: str = Field("", max_length=120)
    bank_account: str = Field("", max_length=60)
    bank_account_name: str = Field("", max_length=120)
    bank_swift: str = Field("", max_length=40)


class ProfileCreateIn(ProfileIn):
    is_default: bool = False


class ProfilePatchIn(BaseModel):
    """
    修改。字段为 None = 不动，空串 = 清掉。

    「不动」和「清空」必须能分开：前端每次保存整张表单时，
    用户清空手机号是一个真实意图，不能因为「没传这个键」而保留旧值。
    """
    name: str | None = Field(None, max_length=60)
    title: str | None = Field(None, max_length=60)
    company: str | None = Field(None, max_length=120)
    address: str | None = Field(None, max_length=500)
    phone: str | None = Field(None, max_length=40)
    whatsapp: str | None = Field(None, max_length=40)
    email: str | None = Field(None, max_length=120)
    pay_terms: str | None = Field(None, max_length=200)
    lead_time: str | None = Field(None, max_length=60)
    validity: str | None = Field(None, max_length=60)
    bank_name: str | None = Field(None, max_length=120)
    bank_account: str | None = Field(None, max_length=60)
    bank_account_name: str | None = Field(None, max_length=120)
    bank_swift: str | None = Field(None, max_length=40)


#: PI 字段名。创建与修改都要原样透传给 db 层。
_PI_KEYS = ("address", "pay_terms", "lead_time", "validity", "bank_name",
            "bank_account", "bank_account_name", "bank_swift")


@router.get("/api/profiles")
def profile_list():
    """全部身份 + 当前默认。前端据此渲染下拉与「默认」标记。"""
    conn = _db.connect()
    try:
        rows = _db.list_profiles(conn)
        dft = _db.default_profile(conn)
        return {"ok": True, "count": len(rows), "profiles": rows,
                "default_id": dft["id"] if dft else None}
    finally:
        conn.close()


@router.post("/api/profiles")
def profile_create(body: ProfileCreateIn):
    conn = _db.connect()
    try:
        with _db.transaction(conn):
            p = _db.create_profile(
                conn, name=body.name, title=body.title, company=body.company,
                phone=body.phone, whatsapp=body.whatsapp, email=body.email,
                is_default=body.is_default,
                **{k: getattr(body, k) for k in _PI_KEYS})
        return {"ok": True, "profile": p}
    finally:
        conn.close()


@router.patch("/api/profiles/{profile_id}")
def profile_update(profile_id: int, body: ProfilePatchIn):
    if all(getattr(body, k) is None for k in
           ("name", "title", "company", "phone", "whatsapp", "email")
           + _PI_KEYS):
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOTHING_TO_UPDATE", "message": "没有任何要修改的字段",
            "detail": "至少给一个字段"}})
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                p = _db.update_profile(
                    conn, profile_id, name=body.name, title=body.title,
                    company=body.company, phone=body.phone,
                    whatsapp=body.whatsapp, email=body.email,
                    **{k: getattr(body, k) for k in _PI_KEYS})
            return {"ok": True, "profile": p}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.post("/api/profiles/{profile_id}/default")
def profile_set_default(profile_id: int):
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                p = _db.set_default_profile(conn, profile_id)
            return {"ok": True, "profile": p}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.delete("/api/profiles/{profile_id}")
def profile_delete(profile_id: int):
    """
    删身份。若删的是默认张，服务端自动把另一张提为默认并回传 promoted。

    前端需要知道「顶上来的是谁」——否则删完之后表头换了个名字，
    用户会以为删错了人。

    promoted 是 id（保持 db 层原样，测试和已有调用方都按整数断言），
    另给一个 promoted_profile 完整对象，前端直接用，不必自己回查列表。
    """
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.delete_profile(conn, profile_id)
            dft = _db.default_profile(conn)
            out = {"ok": True, **res, "default_id": dft["id"] if dft else None}
            pid = res.get("promoted") or 0
            if pid:
                try:
                    out["promoted_profile"] = _db.get_profile(conn, int(pid))
                except _db.MigrateError:
                    out["promoted_profile"] = None
            return out
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)
