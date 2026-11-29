"""
汇率牌价服务 —— FastAPI 独立进程，PC 端与手机 App 共用。

启动：
    python -m uvicorn server.fx_api:app --host 127.0.0.1 --port 8710

接口：
    GET  /api/fx/rates       实时抓取（默认每次都是新请求）
    GET  /api/fx/rates?cache=1  允许返回 60 秒内的缓存（前端轮询用）
    GET  /api/fx/health      健康检查
    POST /api/fx/refresh     强制刷新并写入 latest.json

设计原则
--------
- 严格区分「抓取失败」与「数据缺失」。前者返回 4xx/5xx，后者 200 但带 warnings。
- 前端拿到的永远是同一份结构，字段不会因为某个币种缺价而变化。
- 每次请求都真实向外网发起，不使用任何跨请求缓存（除显式 cache=1）。
"""

from __future__ import annotations

import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query, File, Form, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse

from .fx_parser import FxError, fetch_boc_rates, SOURCE_URL
from .paths import data_root as _data_root
from .version import __version__ as APP_VERSION
from .price_engine import (
    PriceInput, compute_price, compute_many, fmt_cny,
    resolve_rate, RATE_FIELD_LABELS, RATE_FIELDS, CODE_TO_CN,
)
from pydantic import BaseModel, Field

# 汇率快照必须落在可写的数据目录，不能落在程序目录。
# 冻结成 EXE 后 __file__ 在 _internal 里：装到 Program Files 时那里只读，
# 「刷新牌价」会直接 500；装到用户目录时虽然能写，但升级会连同快照一起被替换，
# 用户手上的离线快照凭空消失。
DATA_DIR = _data_root()
DATA_DIR.mkdir(parents=True, exist_ok=True)
LATEST_JSON = DATA_DIR / "fx_latest.json"
# 仅在 cache=1 时使用的短缓存，默认路径完全不缓存
_short_cache: dict = {"at": 0.0, "payload": None}
SHORT_TTL = 60.0


def _save_latest_snapshot(payload: dict) -> None:
    """Atomically publish one validated live snapshot for every pricing path."""
    LATEST_JSON.parent.mkdir(parents=True, exist_ok=True)
    temporary = LATEST_JSON.with_name(LATEST_JSON.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(LATEST_JSON)
    finally:
        temporary.unlink(missing_ok=True)

# 分享包里「刷新牌价」按钮要打回来的地址。
# 默认指本机：客户在自己电脑上打开包时当然连不上，那时用包内快照，
# 状态栏会明确写「快照」。以后若把服务部署到公网，改这一处即可。
FX_SELF_URL = "http://127.0.0.1:8710"

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """
    启动时确保数据表存在。

    不能依赖「之前手动跑过 init_db」—— 换台机器、删了 data 目录、
    或者从别的分支拉下来，都会导致 no such table 的 500。

    用 lifespan 而不是 @app.on_event("startup")：后者在 FastAPI 0.110+
    已标记弃用，未来版本会直接移除，届时这段建表逻辑会静默失效 ——
    服务照常启动，只是第一次查询就 500，排查起来很费时间。
    """
    from . import db as _db
    _db.init_db()
    conn = _db.connect()
    try:
        yield
    finally:
        conn.close()


app = FastAPI(title="Jerry Free Album · FX Service", version=APP_VERSION,
              lifespan=_lifespan)

# 桌面端专用路由（/app 界面、健康检查、打开目录、退出）。
# 与业务路由分开文件维护：搬到公网部署时直接不 include 即可。
from .desktop_api import router as _desktop_router  # noqa: E402
app.include_router(_desktop_router)

# Normalized product parameter tags and editing helpers.
from .param_api import router as _param_router  # noqa: E402
app.include_router(_param_router)
from .catalogue_api import router as _catalogue_router  # noqa: E402
app.include_router(_catalogue_router)
from .export_api import router as _export_router
app.include_router(_export_router)
from .customer_api import router as _customer_router
app.include_router(_customer_router)


from .db import MigrateError as _ExportValidationError


@app.exception_handler(_ExportValidationError)
async def _export_validation_error(request, exc):
    return JSONResponse(status_code=400, content={"ok": False, "error": {
        "code": exc.code, "message": exc.message, "detail": exc.detail}})

# 手机端同步路由（/api/mobile/*）。只读为主 + 设备配对，
# 是否对局域网开放取决于监听地址，由桌面端"启动同步服务"控制。
from .mobile_api import router as _mobile_router  # noqa: E402
app.include_router(_mobile_router)

# 选购单路由（/api/albums/{id}/selections、/api/selections/*）。
# 单独成文件见 selection_api 顶部的说明。
from .selection_api import router as _selection_router  # noqa: E402
app.include_router(_selection_router)

# 个人身份（名片）路由 /api/profiles。应用级而非册级，理由见 profile_api 顶部。
from .profile_api import router as _profile_router  # noqa: E402
app.include_router(_profile_router)

# 产品分享卡片（长图）路由 /api/products/{id}/card、/api/albums/{id}/cards。
# 出图在服务端做（PIL），理由见 card.py 顶部：两端口径一致、高度不受
# canvas 上限约束、主题可参数化。
from .card_api import router as _card_router  # noqa: E402
app.include_router(_card_router)

# 手机 App / Streamlit / 本地 HTML 跨端口调用需要放开；生产只监听 127.0.0.1 或局域网
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def route_paths() -> list[str]:
    """
    列出全部已注册路径。

    FastAPI 0.110 之后 `include_router` 不一定把子路由摊平进 app.routes，
    而是留一个惰性包装对象，直接遍历 `.path` 会 AttributeError。
    这里把两种形态都兼容掉，供自检脚本与测试使用。
    """
    out: list[str] = []

    def _walk(routes):
        for r in routes:
            p = getattr(r, "path", None)
            if isinstance(p, str):
                out.append(p)
            inner = getattr(r, "original_router", None) or getattr(r, "router", None)
            if inner is not None and getattr(inner, "routes", None):
                _walk(inner.routes)
            elif getattr(r, "routes", None):
                _walk(r.routes)

    _walk(app.routes)
    return out


def _error_response(err: FxError, status: int = 502) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "ok": False,
            "error": {
                "code": err.code,
                "message": err.message,
                "detail": err.detail,
            },
            "source": SOURCE_URL,
            "server_time": _now_iso(),
        },
    )


@app.get("/api/fx/rates")
def get_rates(cache: int = Query(0, ge=0, le=1)):
    """
    实时获取外汇牌价。
    cache=0（默认）：每次调用都向 boc.cn 发起新请求，符合「必须实时」的要求。
    cache=1：允许返回 60 秒内结果，供前端自动轮询时避免频繁打中行。
    """
    if cache == 1 and _short_cache["payload"] and (time.time() - _short_cache["at"]) < SHORT_TTL:
        payload = dict(_short_cache["payload"])
        payload["cached"] = True
        payload["cache_age_sec"] = round(time.time() - _short_cache["at"], 1)
        return JSONResponse(content=payload)

    try:
        snap = fetch_boc_rates()
    except FxError as e:
        return _error_response(e)

    payload = {"ok": True, "cached": False, "server_time": _now_iso(), **snap.to_dict()}

    _short_cache["at"] = time.time()
    _short_cache["payload"] = payload

    return JSONResponse(content=payload)


@app.post("/api/fx/refresh")
def refresh():
    """强制刷新并落盘到 data/fx_latest.json，供离线打包时引用。"""
    try:
        snap = fetch_boc_rates()
    except FxError as e:
        return _error_response(e)

    payload = {
        "ok": True,
        "cached": False,
        "server_time": _now_iso(),
        "written_to": str(LATEST_JSON),
        **snap.to_dict(),
    }
    try:
        _save_latest_snapshot(payload)
    except OSError as e:
        return JSONResponse(status_code=500, content={
            "ok": False,
            "error": {"code": "SNAPSHOT_WRITE_FAILED",
                      "message": "已连接并读取牌价，但无法保存本地汇率快照；换算数据未更新。",
                      "detail": str(e)},
            "source": SOURCE_URL,
            "server_time": _now_iso(),
        })
    _short_cache["at"] = time.time()
    _short_cache["payload"] = payload
    return JSONResponse(content=payload)


@app.get("/api/fx/latest")
def latest():
    """读取上次成功落盘的快照，离线时使用。不发起网络请求。"""
    if not LATEST_JSON.exists():
        return JSONResponse(
            status_code=404,
            content={"ok": False, "error": {"code": "NO_SNAPSHOT", "message": "还没有任何成功同步过的快照", "detail": ""}},
        )
    data = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
    data["from_disk"] = True
    return JSONResponse(content=data)


@app.get("/api/fx/health")
def health():
    return {
        "ok": True,
        "service": "fx",
        "version": APP_VERSION,
        "source": SOURCE_URL,
        "snapshot_exists": LATEST_JSON.exists(),
        "server_time": _now_iso(),
    }


# ==================== 价格计算 ====================

class PriceItemIn(BaseModel):
    id: str = Field("", description="产品标识，原样回传")
    price_base_cents: int = Field(0, description="人民币基本价，单位分")
    price_foreign: float | None = Field(None, description="外币报价，如 128.00")
    currency: str = Field("CNY", description="币种代码，如 USD")
    price_override_cents: int | None = Field(None, description="单品覆盖价，单位分")
    price_visible: bool = Field(True, description="对外是否可见")


class PriceCalcIn(BaseModel):
    rule_percent: float = Field(0, description="册级统一调整百分比，+15 表示上浮 15%")
    items: list[PriceItemIn]
    rate_field: str = Field(
        "cash_buy",
        description="外币换算使用哪个字段，默认 cash_buy（现汇买入价）。"
                    "缺失时自动按 cash_buy -> note_buy -> mid 回退。",
    )




def _load_rate_rows() -> tuple[dict[str, dict], dict[str, dict], str]:
    """
    读落盘快照，返回 (按中文名的行, 按币种代码的行, 快照时间)。
    不触发网络请求。
    """
    by_cn: dict[str, dict] = {}
    by_code: dict[str, dict] = {}
    ts = ""
    if not LATEST_JSON.exists():
        return by_cn, by_code, ts

    snap = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
    ts = snap.get("fetched_at", "")
    for r in snap.get("rows", []):
        name = r.get("name", "")
        by_cn[name] = r
        for code, cn in CODE_TO_CN.items():
            if cn == name:
                by_code[code] = r
                break
    return by_cn, by_code, ts


@app.post("/api/price/calc")
def price_calc(body: PriceCalcIn):
    """
    批量计算产品最终展示价。汇率取自最近一次成功落盘的快照，
    不触发新的网络请求（价格计算是高频操作，不该每次都打中行）。

    rate_field 默认 cash_buy（现汇买入价）。11 个币种中行不公布现汇买入价，
    会自动回退并返回 note 说明，前端应把 note 显示给用户。
    """
    if body.rate_field not in RATE_FIELDS:
        return JSONResponse(
            status_code=400,
            content={"ok": False, "error": {
                "code": "BAD_FIELD",
                "message": f"rate_field 必须是 {list(RATE_FIELDS)} 之一",
                "detail": "",
            }},
        )

    by_cn, by_code, rate_ts = _load_rate_rows()

    results = []
    fallback_count = 0
    unpriced = 0

    for it in body.items:
        code = it.currency.upper()
        row = None
        if code != "CNY":
            row = by_code.get(code)
            if row is None:
                cn = CODE_TO_CN.get(code)
                row = by_cn.get(cn) if cn else None

        res = compute_price(
            PriceInput(
                price_base_cents=it.price_base_cents,
                price_foreign=it.price_foreign,
                currency=it.currency,
                price_override_cents=it.price_override_cents,
                price_visible=it.price_visible,
            ),
            rule_percent=body.rule_percent,
            rate_row=row,
            rate_field=body.rate_field,
        )
        d = res.to_dict()
        d["id"] = it.id
        if d["note"]:
            fallback_count += 1
        if not d["ok"]:
            unpriced += 1
        results.append(d)

    return {
        "ok": True,
        "rate_snapshot_at": rate_ts,
        "rate_field": body.rate_field,
        "rate_field_label": RATE_FIELD_LABELS.get(body.rate_field, ""),
        "rule_percent": body.rule_percent,
        "summary": {
            "total": len(results),
            "fallback": fallback_count,
            "unpriced": unpriced,
        },
        "results": results,
    }


@app.get("/api/price/rate-table")
def rate_table():
    """返回「币种代码 -> 汇率」的换算表，供前端直接用于预览。"""
    if not LATEST_JSON.exists():
        return JSONResponse(
            status_code=404,
            content={"ok": False, "error": {"code": "NO_SNAPSHOT", "message": "还没有汇率快照，请先同步", "detail": ""}},
        )
    snap = json.loads(LATEST_JSON.read_text(encoding="utf-8"))
    return {
        "ok": True,
        "fetched_at": snap.get("fetched_at", ""),
        "rows": [
            {
                "name": r["name"],
                "mid": r.get("mid"),
                "cash_sell": r.get("cash_sell"),
                "note_sell": r.get("note_sell"),
                "missing": r.get("missing", []),
            }
            for r in snap.get("rows", [])
        ],
    }


# ==================== 打包前检查 ====================

class PackCheckIn(BaseModel):
    album_id: int | None = Field(
        None,
        description="传了就以库里的真实数据为准，忽略下面的 currencies/unpriced_count。"
                    "不传则沿用调用方上报的值（仅用于没有画册的临时试算）。",
    )
    currencies: list[str] = Field(
        default_factory=list,
        description="本册用到的外币币种代码，如 ['USD','EUR']。CNY 不用传。",
    )
    unpriced_count: int = Field(0, description="未设价格且册级规则无法覆盖的产品数")
    broken_images: int = Field(0, description="损坏图片数")


def _run_precheck(currencies: list[str], unpriced_count: int,
                  broken_images: int) -> dict:
    """
    打包前的硬校验。抽成独立函数是为了让 /api/pack/precheck（前端按钮用）
    与 /api/albums/{id}/pack（真正落盘用）走同一套判定。

    两处各写一份是典型的定时炸弹：前端按钮放行了、后端却拦住，
    或者反过来后端放行而按钮是灰的，用户会觉得软件坏了。
    """
    by_cn, by_code, rate_ts = _load_rate_rows()

    blockers = []
    warnings = []

    # ---- 1. 汇率可用性（阻塞项）----
    missing_rates = []
    fallback_rates = []
    for code in currencies:
        c = code.upper()
        if c == "CNY":
            continue
        row = by_code.get(c)
        if row is None:
            cn = CODE_TO_CN.get(c)
            row = by_cn.get(cn) if cn else None
        if row is None:
            missing_rates.append({"code": c, "reason": "牌价表里没有该币种"})
            continue
        rate, field, note = resolve_rate(row, preferred="cash_buy")
        if rate is None:
            missing_rates.append({"code": c, "reason": note or "所有买入价为空"})
        elif note:
            fallback_rates.append({"code": c, "used": field, "note": note})

    # 只有真正需要外币换算时才检查汇率。
    # 纯人民币画册不需要任何牌价 —— 早期版本在这里无条件要求快照，
    # 导致从来没同步过汇率的纯人民币画册永远打不了包，
    # 而这恰恰是最常见的情形（默认币种就是 CNY）。
    if currencies and missing_rates:
        detail = "、".join(f"{m['code']}({m['reason']})" for m in missing_rates)
        blockers.append({
            "type": "MISSING_RATE",
            "message": f"{len(missing_rates)} 个币种缺可用汇率：{detail}",
            "fix": "同步汇率，或把这些产品改为人民币定价",
            "currencies": missing_rates,
        })

    # ---- 2. 价格完整性（仅警告，不阻塞）----
    #
    # 这条原来是**阻塞项**：任何产品缺价就拒绝出包。对「整册对外零售目录」
    # 这是对的 —— 缺价目录发出去，客户会以为那款是赠品。
    #
    # 但实际业务里最常见的是 B2B 询盘：几十款灯，只有客户圈中的那几款
    # 已经谈定价，其余本来就该「询价」。旧规则逼着用户先给没谈的款
    # 随便填个价才能出包 —— 于是他填了一堆假价发出去，问题反而更大。
    #
    # 现在改成：缺价照常进包，标记为「询价」，在查看器与单据上渲染成
    # 「Price on request / 询价」。界面上仍然提示有多少项在询价，
    # 因为「发出去才发现整册一半是询价」也是真实会发生的尴尬。
    if unpriced_count > 0:
        warnings.append({
            "type": "UNPRICED_AS_INQUIRY",
            "message": f"{unpriced_count} 个产品没有报价，出包后将显示为「询价」",
            "detail": "这些产品不会阻塞打包。若希望显示具体价格，请先在产品管理页补齐。",
        })

    # ---- 3. 图片完整性（阻塞项，图片是画册的主体）----
    if broken_images > 0:
        blockers.append({
            "type": "BROKEN_IMAGE",
            "message": f"{broken_images} 张图片损坏或缺失",
            "fix": "重新上传这些图片",
        })

    # ---- 4. 回退汇率（仅警告，不阻塞）----
    if fallback_rates:
        codes = "、".join(f["code"] for f in fallback_rates)
        warnings.append({
            "type": "RATE_FALLBACK",
            "message": f"{codes} 使用了回退价（中行未公布现汇买入价），报价口径与标准牌价不同",
            "detail": fallback_rates,
        })

    return {
        "can_pack": len(blockers) == 0,
        "rate_snapshot_at": rate_ts,
        "blockers": blockers,
        "warnings": warnings,
        "checked_currencies": currencies,
    }


@app.post("/api/pack/precheck")
def pack_precheck(body: PackCheckIn):
    """
    打包前硬校验。任一阻塞项不为空，前端必须禁用打包按钮。

    这是服务端的最后一道闸门 —— 前端按钮可能被绕过（改 DOM、直接调接口），
    但价格算错或缺失的包一旦发出去就收不回来，所以必须双保险。
    """
    currencies = body.currencies
    unpriced = body.unpriced_count
    broken = body.broken_images

    # 给了 album_id 就完全以库为准。前端手里的 unpriced_count 是上一次
    # 请求的快照，改完价没刷新时会过期 —— 过期的那份会让按钮显示可用，
    # 点下去却被真正的打包接口拦下，用户只会觉得「按钮骗人」。
    #
    # broken_images 同理必须自己数：前端传 0 是常态，它压根不知道磁盘上
    # 少了文件。信它等于把「包里有空图位」这件事放过。
    if body.album_id is not None:
        from . import db as _db
        from . import gaps as _gaps
        try:
            conn = _db.connect()
            try:
                album = _db.album_summary(conn, body.album_id)
                broken = len(_gaps.broken_images(conn, body.album_id))
            finally:
                conn.close()
        except _db.MigrateError as e:
            return JSONResponse(status_code=404, content={"ok": False, "error": {
                "code": e.code, "message": e.message, "detail": e.detail}})
        unpriced = album["unpriced_count"]
        currencies = [] if album["base_currency"] == "CNY" else [album["base_currency"]]

    res = _run_precheck(currencies, unpriced, broken)
    return {"ok": True, "source": "db" if body.album_id is not None else "client", **res}


@app.get("/api/albums/{album_id}/gaps")
def album_gaps(album_id: int):
    """
    这本画册还缺什么：缺价 / 缺图 / 缺参数 / 图文件丢失 / 待认领。

    打包页的「打包前检查」与产品页的缺口清单共用这一份数据，
    避免出现「清单说齐了、打包被拦」这种没法自证的分歧。
    """
    from . import db as _db
    from . import gaps as _gaps

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            return {"ok": True, **_gaps.album_gaps(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


# ==================== 画册与录入币种 ====================
# 改币种是唯一「一次操作改动几百条金额」的动作，必须服务端事务化：
#   前端弹窗只是预览，真实改价在这里落地，失败整体回滚。

class AlbumCreateIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    base_currency: str = Field("CNY", min_length=3, max_length=3,
                               description="录入币种，整册统一，选定后不变")
    rule_percent: float = Field(0.0, ge=-90.0, le=1000.0,
                                description="册级调价百分比，作用于录入价")
    folder_path: str = Field(
        "", max_length=1024,
        description="绑定的项目文件夹（绝对路径）。空串表示不绑定")


class AlbumUpdateIn(BaseModel):
    """
    改画册基本信息。None 表示这一项不动。

    folder_path 用 str|None 而不是 str：空串是「解绑」这个合法动作，
    与「这次不涉及文件夹」必须能区分，否则绑错的目录永远摘不掉。
    """
    name: str | None = Field(None, min_length=1, max_length=120)
    rule_percent: float | None = Field(None, ge=-90.0, le=1000.0)
    folder_path: str | None = Field(None, max_length=1024)


class CurrencyChangeIn(BaseModel):
    to_currency: str = Field(..., min_length=3, max_length=3)
    mode: str = Field(..., description="keep | convert | clear")
    confirm: bool = Field(False, description="必须显式确认，防止误调用")
    rate_field: str = Field("cash_buy", description="用哪一档牌价换算")


@app.post("/api/albums")
def album_create(body: AlbumCreateIn):
    """新建画册。币种在这里定一次，之后整册统一。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                aid = _db.create_album(
                    conn, body.name, body.base_currency, body.rule_percent,
                    folder_path=body.folder_path,
                )
            return {"ok": True, "album": _db.album_summary(conn, aid)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.patch("/api/albums/{album_id}")
def album_update(album_id: int, body: AlbumUpdateIn):
    """
    改画册名 / 册级规则 / 绑定文件夹。

    三个字段全是 None 时直接报错，而不是静默回一个 200：
    前端若是拼错了字段名，静默成功会让用户以为改好了，
    直到打包出来才发现名字还是旧的。
    """
    from . import db as _db

    if (body.name is None and body.rule_percent is None
            and body.folder_path is None):
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOTHING_TO_UPDATE",
            "message": "没有任何要修改的字段",
            "detail": "name / rule_percent / folder_path 至少要给一个"}})

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                album = _db.update_album(
                    conn, album_id,
                    name=body.name,
                    rule_percent=body.rule_percent,
                    folder_path=body.folder_path,
                )
            return {"ok": True, "album": album}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_ALBUM" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums")
def album_list():
    """
    画册列表页。每本带打包状态与未打包变更数，
    前端据此决定显示「已打包 / 有 3 项未打包变更 / 从未打包」。
    """
    from . import db as _db

    conn = _db.connect()
    try:
        rows = _db.list_albums(conn)
        totals = {
            "albums": len(rows),
            "products": sum(r["product_count"] for r in rows),
            "unpriced": sum(r["unpriced_count"] for r in rows),
            "dirty": sum(r["dirty_count"] for r in rows),
        }
        return {"ok": True, "totals": totals, "albums": rows}
    finally:
        conn.close()


@app.get("/api/albums/{album_id}")
def album_get(album_id: int):
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            return {"ok": True, "album": _db.album_summary(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums/{album_id}/delete-preview")
def album_delete_preview(album_id: int):
    """
    删除前的盘点：这本画册会带走多少产品、图片、分享包。

    为什么单独一个接口而不是让前端自己数
    ----------------------------------
    确认框里的数字必须是**服务端此刻的真实值**。前端手里的 ALBUMS/IMAGES
    可能是几秒前的快照，用户看到「3 张图」点确认，实际删掉 300 张 ——
    这种偏差在不可逆操作上不可接受。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            return {"ok": True, **_db.album_assets(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.delete("/api/albums/{album_id}")
def album_delete(album_id: int, confirm: int = Query(0, ge=0, le=1)):
    """
    删除一本画册，连带产品、型号、图片记录、审计与打包记录。

    三个约束：
      1. 必须显式 confirm=1 —— 这是不可逆操作，且代价是整册图片；
      2. 先落库、提交成功后再删磁盘文件。反过来会出现「文件没了但事务回滚」，
         库里指着一张不存在的图，表现为整册白框；
      3. 图片按画册目录整体清理（images/<album_id>/），而不是逐个 stored 删 ——
         目录里可能还有没进库的残留（早期导入中断留下的），一并带走。

    不删除用户绑定的项目文件夹：那是他自己电脑上的素材目录，
    程序只借用路径，没有任何权限去动它。
    """
    import shutil

    from . import db as _db
    from . import images as _images
    from . import branding as _branding

    if confirm != 1:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOT_CONFIRMED",
            "message": "删除画册是不可逆操作，请求必须带 confirm=1",
            "detail": ""}})

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.delete_album(conn, album_id)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    # 库已经提交，下面都是「清理」，失败也不该让用户以为没删掉。
    removed_files = 0
    album_dir = _images.album_dir(album_id)
    if album_dir.is_dir():
        removed_files = sum(1 for f in album_dir.rglob("*") if f.is_file())
        shutil.rmtree(album_dir, ignore_errors=True)
    # 册级封面 / LOGO 与产品图分目录存放，删册时一并带走，
    # 否则数据目录里会留下永远没人认领的品牌图。
    brand_dir = _branding.album_dir(album_id)
    if brand_dir.is_dir():
        removed_files += sum(1 for f in brand_dir.rglob("*") if f.is_file())
        shutil.rmtree(brand_dir, ignore_errors=True)
    for p in res["pack_paths"]:
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:
            pass

    return {
        "ok": True,
        "album_id": album_id,
        "name": res["name"],
        "deleted_products": res["products"],
        "deleted_images": res["images"],
        "deleted_packs": res["packs"],
        "removed_files": removed_files,
    }


@app.post("/api/albums/{album_id}/currency")
def album_change_currency(album_id: int, body: CurrencyChangeIn):
    """
    修改画册的录入币种，并按 mode 处理存量价格。

    这是不可逆操作，因此：
      1. 服务端重新取自己的汇率快照，不信任前端传来的数字；
      2. 整个过程在一个事务里，任何一步失败整体回滚；
      3. 必须显式传 confirm=true。
    """
    from . import db as _db

    if not body.confirm:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOT_CONFIRMED",
            "message": "这是不可逆操作，请求必须带 confirm=true",
            "detail": ""}})

    if body.rate_field not in RATE_FIELDS:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "BAD_FIELD",
            "message": f"rate_field 必须是 {list(RATE_FIELDS)} 之一",
            "detail": ""}})

    by_cn, by_code, _ts = _load_rate_rows()

    def _rate_of(code: str):
        """取某币种对人民币的牌价，带逐级回退。CNY 不需要牌价。"""
        if code == "CNY":
            return None, "", ""
        row = by_code.get(code)
        if row is None:
            cn = CODE_TO_CN.get(code)
            row = by_cn.get(cn) if cn else None
        if row is None:
            return None, "", f"汇率表里没有 {code}"
        return resolve_rate(row, preferred=body.rate_field)

    try:
        conn = _db.connect()
        try:
            album = _db.get_album(conn, album_id)
            rate_from, field_from, note_from = _rate_of(album.base_currency)
            rate_to, field_to, note_to = _rate_of(body.to_currency.upper())

            with _db.transaction(conn):
                summary = _db.change_currency(
                    conn, album_id, body.to_currency, body.mode,
                    rate_from=rate_from, rate_to=rate_to,
                    rate_field=field_to or field_from or "",
                )

            warnings = [n for n in (note_from, note_to) if n]
            return {
                "ok": True,
                "summary": summary,
                "rate_snapshot_at": _ts,
                "warnings": warnings,
                "unpriced_count": summary["unpriced_after"],
            }
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=409, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums/{album_id}/currency/history")
def album_currency_history(album_id: int):
    """改币种审计记录。金额操作必须可追溯。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            return {"ok": True, "changes": _db.list_currency_changes(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums/{album_id}/products")
def album_products(album_id: int):
    """
    产品页一次拿齐：产品列表 + 画册汇总（币种、册级规则、未定价数、打包状态）
    + 每个产品已有的图片 id。

    为什么和画册汇总一起返回
    ------------------------
    产品页左栏要算每个产品的显示价（真价 × 册级规则），右栏要显示币种，
    底部要显示「未定价 N 项」。分两次请求会让这三个数字在途中有不一致的窗口，
    用户会看到「左栏算了 15% 的价，右栏却还是旧规则」。

    图片一起带回同理：先画出 12 个占位图标、过 200ms 再换成真图，
    整栏会明显地「跳」一下。图片只回 id 和文件名，字节走单独的图片接口。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)   # 不存在就抛 NO_ALBUM，返回 404
            album = _db.album_summary(conn, album_id)
            rows = _db.list_prices(conn, album_id)
            imap = _db.image_map(conn, album_id)
            images = {
                str(pid): [{"id": i["id"], "filename": i["filename"],
                            "width": i["width"], "height": i["height"],
                            "bytes": i["bytes"]}
                           for i in imgs]
                for pid, imgs in imap.items()
            }
            # 型号图也带上。没有这个字段时，一个「图片全挂在型号上」的产品
            # 在产品页与选购单的挑货列表里只有一张占位图标 —— 而它其实有图。
            # 顺手也让型号展开时不必再单独请求一次。
            vimap = _db.variant_image_map(conn, album_id)
            variant_images = {
                str(vid): [{"id": i["id"], "filename": i["filename"],
                            "thumb_url": f"/api/images/{i['id']}/thumb"}
                           for i in imgs]
                for vid, imgs in vimap.items()
            }
            return {"ok": True, "album": album,
                    "count": len(rows), "products": rows,
                    "images": images,
                    "variant_images": variant_images,
                    "image_stats": _db.image_stats(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


# ---------------------------------------------------------- 册级品牌资源
#
# 封面与 LOGO 用的是**独立的一套落盘规则**（server/branding.py），
# 不是产品图那套：LOGO 必须保留透明通道，否则贴到单据表头是一块白砖。
# 这两样都是「可选板块」——不上传时画册照常打包、照常出单，
# 界面只是显示「未上传」并给出格式要求。绝不能因为缺 logo 就拦下打包。

@app.post("/api/albums/{album_id}/cover")
async def album_cover_upload(album_id: int, file: UploadFile = File(...)):
    """上传/替换画册封面。仅 JPG / PNG。"""
    return await _brand_upload(album_id, file, "cover")


@app.post("/api/albums/{album_id}/logo")
async def album_logo_upload(album_id: int, file: UploadFile = File(...)):
    """上传/替换画册品牌 LOGO。优先 PNG 透明底。"""
    return await _brand_upload(album_id, file, "logo")


@app.post("/api/albums/{album_id}/custlogo")
async def album_custlogo_upload(album_id: int, file: UploadFile = File(...)):
    """上传/替换客户 LOGO。它会并排出现在单据表头右侧（主 logo 在左）。"""
    return await _brand_upload(album_id, file, "custlogo")


@app.get("/api/albums/{album_id}/branding")
def album_branding(album_id: int):
    """封面 / LOGO 的当前状态 + 格式要求。界面据此渲染提示，不写死数字。"""
    from . import db as _db
    from . import branding as _branding

    try:
        conn = _db.connect()
        try:
            assets = _db.get_album_assets(conn, album_id)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    hint = _branding.FORMAT_HINT
    return {
        "ok": True,
        "album_id": album_id,
        "cover": {
            "uploaded": bool(assets["cover"]["stored"]),
            "filename": assets["cover"]["filename"],
            "url": (f"/api/albums/{album_id}/cover/view"
                    if assets["cover"]["stored"] else ""),
        },
        "logo": {
            "uploaded": bool(assets["logo"]["stored"]),
            "filename": assets["logo"]["filename"],
            "url": (f"/api/albums/{album_id}/logo/view"
                    if assets["logo"]["stored"] else ""),
        },
        # 客户 LOGO：可选，缺省时单据表头只有主 logo。
        "custlogo": {
            "uploaded": bool(assets["custlogo"]["stored"]),
            "filename": assets["custlogo"]["filename"],
            "url": (f"/api/albums/{album_id}/custlogo/view"
                    if assets["custlogo"]["stored"] else ""),
        },
        "hint": hint,
    }


# ------------------------------------------------ 画册类型 / 跨册引用（1.3.0）
#
# 需求原文：「增加产品包装盒模块，包装盒会另外做一个画册，所以应该增加
# 可以在其他画册调用产品的功能。（仅增加板块为可选，非出表必要）」
#
# 实现只做**引用**，不复制产品：复制会让同一款灯在两本册里各有一份价格，
# 改了这边那边不动，客户拿到两张纸对不上账。见 db.album_refs 的注释。
#
# 引用不影响打包产物，也不递增 revision —— 它不是「这本册里有什么货」，
# 而是「这本册在说盒子的同时顺便提一下哪些灯」。分享包里不含被引用产品的
# 图与价（那是灯画册的责任），所以引用增删没有理由让用户重打一个包。


class AlbumKindIn(BaseModel):
    kind: str = Field(..., description="normal | packaging")


@app.patch("/api/albums/{album_id}/kind")
def album_set_kind(album_id: int, body: AlbumKindIn):
    """
    切换画册类型。包装盒画册（packaging）才会在产品页出现「调用其他画册产品」。

    不递增 revision：类型只决定界面入口，不改变打包内容。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                album = _db.set_album_kind(conn, album_id, body.kind)
            return {"ok": True, "album": album}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_ALBUM" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums/{album_id}/refs/candidates")
def album_ref_candidates(album_id: int, q: str = Query("", max_length=80),
                         limit: int = Query(200, ge=1, le=500)):
    """
    可作为引用源的产品（**别的**画册里的）。给「调用其他画册产品」面板用。

    必须声明在 /refs 之前：FastAPI 按注册顺序匹配，反过来会把
    /refs/candidates 当成 album_id="refs" 的 /refs 路由。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            rows = _db.ref_candidates(conn, album_id, q=q, limit=limit)
            return {"ok": True, "album_id": album_id,
                    "count": len(rows), "products": rows}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums/{album_id}/refs")
def album_refs_list(album_id: int):
    """这本画册当前引用了哪些外册产品。金额按**源画册**的规则算。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            rows = _db.list_refs(conn, album_id)
            return {"ok": True, "album_id": album_id,
                    "count": len(rows), "refs": rows,
                    "kind": _db.album_kind(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


class RefsIn(BaseModel):
    product_ids: list[int] = Field(..., min_length=1, max_length=500)


@app.post("/api/albums/{album_id}/refs")
def album_refs_add(album_id: int, body: RefsIn):
    """引用若干外册产品。已存在的跳过，幂等。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.add_refs(conn, album_id, body.product_ids)
            return {"ok": True, "album_id": album_id, **res,
                    "count": len(_db.list_refs(conn, album_id))}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code in ("NO_ALBUM", "NO_PRODUCT") else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.delete("/api/albums/{album_id}/refs/{product_id}")
def album_refs_remove(album_id: int, product_id: int):
    """取消一条引用。不存在也算成功 —— 连点两下删除不该弹红字。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                _db.get_album(conn, album_id)
                res = _db.remove_ref(conn, album_id, product_id)
            return {"ok": True, "album_id": album_id, **res,
                    "count": len(_db.list_refs(conn, album_id))}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.delete("/api/albums/{album_id}/refs")
def album_refs_clear(album_id: int):
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                _db.get_album(conn, album_id)
                res = _db.clear_refs(conn, album_id)
            return {"ok": True, "album_id": album_id, **res, "count": 0}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums/{album_id}/cover/view")
def album_cover_view(album_id: int):
    from . import db as _db
    return _brand_serve(album_id, "cover", _db)


@app.get("/api/albums/{album_id}/logo/view")
def album_logo_view(album_id: int):
    from . import db as _db
    return _brand_serve(album_id, "logo", _db)


@app.get("/api/albums/{album_id}/custlogo/view")
def album_custlogo_view(album_id: int):
    from . import db as _db
    return _brand_serve(album_id, "custlogo", _db)


@app.delete("/api/albums/{album_id}/cover")
def album_cover_delete(album_id: int):
    return _brand_delete(album_id, "cover")


@app.delete("/api/albums/{album_id}/logo")
def album_logo_delete(album_id: int):
    return _brand_delete(album_id, "logo")


@app.delete("/api/albums/{album_id}/custlogo")
def album_custlogo_delete(album_id: int):
    return _brand_delete(album_id, "custlogo")


async def _brand_upload(album_id: int, file: UploadFile, kind: str):
    from starlette.concurrency import run_in_threadpool

    from . import db as _db
    from . import branding as _branding

    data = await file.read()
    fname = file.filename or kind

    def _run():
        c = _db.connect()
        try:
            with _db.transaction(c):
                _db.get_album(c, album_id)          # 404 先于任何磁盘写入
                try:
                    info = _branding.save(album_id, fname, data, kind)
                except _branding.BrandingError as e:
                    raise _db.MigrateError(e.code, e.message)
                res = _db.set_album_asset(
                    c, album_id, kind, info["stored"], info["filename"])
                return {**res, **info}
        finally:
            c.close()

    try:
        res = await run_in_threadpool(_run)
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_ALBUM" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    # 事务已提交，旧图才删。反过来的话，事务回滚会留下
    # 「库指向旧图、旧图已被删」的白框。
    if res.get("replaced") and res["replaced"] != res["stored"]:
        _branding.remove(album_id, res["replaced"])

    return {"ok": True, **res,
            "url": f"/api/albums/{album_id}/{kind}/view"}


def _brand_serve(album_id: int, kind: str, dbmod):
    from . import branding as _branding

    try:
        conn = dbmod.connect()
        try:
            assets = dbmod.get_album_assets(conn, album_id)
        finally:
            conn.close()
    except dbmod.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    stored = assets[kind]["stored"]
    if not stored:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": "NO_ASSET", "message": "这本画册还没有上传" + kind, "detail": ""}})
    p = _branding.path_of(album_id, stored)
    if not p.is_file():
        # 库里有记录但文件没了（用户手动清了 data / 从残缺备份还原）。
        # 明确报出来，别让界面显示一张破图。
        return JSONResponse(status_code=410, content={"ok": False, "error": {
            "code": "ASSET_MISSING", "message": "封面对应的文件已丢失，请重新上传",
            "detail": str(p)}})
    media = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    return FileResponse(str(p), media_type=media,
                        headers={"Cache-Control": "no-cache"})


def _brand_delete(album_id: int, kind: str):
    from . import db as _db
    from . import branding as _branding

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.clear_album_asset(conn, album_id, kind)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    if res["replaced"]:
        _branding.remove(album_id, res["replaced"])
    return {"ok": True, "album_id": album_id, "kind": kind, "cleared": bool(res["replaced"])}


class ProductCreateIn(BaseModel):
    """
    手工新增一个产品。与批量导入是两条独立的路：

    - 批量导入：只认文件夹名/文件名，先建产品再归图片，型号必须有来源；
    - 手工新增：用户心里有型号就填，没填就自动生成 NEW001，
      连名字都可以空着先占位，回头在列表里改。

    一次只建一个。用户点十下就该建十个，前端点一下发一次请求，
    比「先攒成批量再提交」更符合「所见即所得」，也省掉一个待提交队列。
    """
    sku: str = Field("", max_length=120, description="型号；留空自动生成 NEW001")
    name: str = Field("", max_length=200, description="产品名；留空时用型号")
    category: str = Field("", max_length=120)
    spec: dict | None = Field(None, description="规格参数键值对")
    price_base_cents: int | None = Field(None, ge=0, description="录入价，单位分")


@app.post("/api/albums/{album_id}/products")
def product_create(album_id: int, body: ProductCreateIn):
    """新增单个产品。写完置脏并递增画册版本号。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                _db.get_album(conn, album_id)
                sku = (body.sku or "").strip() or _db.auto_sku(conn, album_id)
                pid = _db.create_product(
                    conn, album_id, sku,
                    name=(body.name or "").strip(),
                    category=body.category,
                    spec=body.spec or {},
                    price_base_cents=body.price_base_cents,
                )
                _db.bump_revision(conn, album_id)
            return {"ok": True,
                    "product": _db.get_product(conn, pid),
                    "album": _db.album_summary(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_ALBUM" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


class AlbumPriceVisibilityIn(BaseModel):
    enabled: bool


@app.patch("/api/albums/{album_id}/price-visibility")
def album_price_visibility(album_id: int, body: AlbumPriceVisibilityIn):
    from . import db as _db
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                album = _db.set_album_show_price(conn, album_id, body.enabled)
            return {"ok": True, "album": album}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404 if e.code == "NO_ALBUM" else 400,
                            content={"ok": False, "error": {"code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/products/{product_id}")
def product_get(product_id: int):
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            return {"ok": True, "product": _db.get_product(conn, product_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.patch("/api/products/{product_id}/pricing")
def product_update_pricing(product_id: int, body: dict):
    from . import db as _db
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                result = _db.update_product_pricing(conn, product_id, body)
            return {"ok": True, **result,
                    "album": _db.album_summary(conn, result["album_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404 if e.code == "NO_PRODUCT" else 400,
                            content={"ok": False, "error": {
                                "code": e.code, "message": e.message, "detail": e.detail}})


class ProductInfoIn(BaseModel):
    """
    改产品文字信息。None 表示这一项不动。

    spec 传 {} 是「清空参数表」这个合法动作（导入时套错了模板），
    与「这次不改参数」靠 None 区分。
    """
    sku: str | None = Field(None, max_length=120)
    name: str | None = Field(None, max_length=200)
    category: str | None = Field(None, max_length=120)
    spec: dict | None = None


@app.patch("/api/products/{product_id}/info")
def product_update_info(product_id: int, body: ProductInfoIn):
    """改型号 / 名称 / 品类 / 参数。价格仍走 /api/products/{id}。"""
    from . import db as _db

    if (body.sku is None and body.name is None
            and body.category is None and body.spec is None):
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOTHING_TO_UPDATE",
            "message": "没有任何要修改的字段",
            "detail": "sku / name / category / spec 至少要给一个"}})

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.update_product_info(
                    conn, product_id,
                    sku=body.sku, name=body.name,
                    category=body.category, spec=body.spec,
                )
            return {"ok": True, **res,
                    "album": _db.album_summary(conn, res["album_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_PRODUCT" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.delete("/api/products/{product_id}")
def product_delete(product_id: int):
    """
    删一个产品。连带它的型号与图片归属一起删（外键级联）。

    不做「软删除」：这本工具的画册是给人看的产物，不是业务系统，
    留一堆隐藏产品只会让「共 N 个产品」永远对不上。
    真要反悔，重新导入一次文件夹比维护一个回收站更省事。
    """
    from . import db as _db
    from . import images as _images

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.delete_product(conn, product_id)
            # 库删成功后才清文件。同一张图可能还挂在别的产品上（物理文件只有一份），
            # 所以逐个确认引用数归零才删，否则会把别人的图删成白框。
            for stored in res.pop("freed_stored", []):
                if _db.image_refs(conn, res["album_id"], stored) == 0:
                    _images.remove(res["album_id"], stored)
            return {"ok": True, **res,
                    "album": _db.album_summary(conn, res["album_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_PRODUCT" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


# ==================== 型号（产品下的变体） ====================

class VariantCreateIn(BaseModel):
    """
    给产品加一个型号。型号名同一产品下必须唯一（不同产品可以都有 H4）。

    价格可以不填：先把型号建出来、报价回头再补，是实际工作里的常态。
    空价会在打包前被拦下，不会漏进分享包。

    name 是给人看的名称（「LED 远光 H4 · 6000K」），可留空 ——
    留空时界面与报价单都回落成 code，不会出现一行空白型号。
    """
    code: str = Field(..., min_length=1, max_length=60,
                      description="型号，如 H1 / H4 / 9005")
    name: str = Field("", max_length=120, description="型号显示名称，可留空")
    price_base_cents: int | None = Field(None, ge=0, description="单位分")
    price_override_cents: int | None = Field(None, ge=0)
    spec: dict | None = Field(
        None, description="型号自己的参数表；不传 = 跟随产品级参数")
    price_tiers: list[dict] | None = Field(None, description="隐藏阶梯价")


class VariantUpdateIn(BaseModel):
    """
    改型号。None = 这一项不动。

    clear_price 是必需的开关：JSON 里「不传」和「传 null」都是 None，
    而「这个型号还没定价」是必须能表达的状态（打包要拦它）。

    spec 与 clear_spec 同理：
      spec={"Volt":"12V"}  写入型号自己的参数
      spec={}              型号明确没有参数
      clear_spec=True      退回「跟随产品级」
    """
    code: str | None = Field(None, max_length=60)
    name: str | None = Field(None, max_length=120)
    price_base_cents: int | None = Field(None, ge=0)
    price_override_cents: int | None = Field(None, ge=0)
    clear_price: bool = False
    clear_override: bool = False
    price_visible: bool | None = None
    spec: dict | None = None
    clear_spec: bool = False
    price_tiers: list[dict] | None = Field(None, description="隐藏阶梯价；传空数组清空")


@app.get("/api/products/{product_id}/variants")
def product_variants(product_id: int):
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_product(conn, product_id)      # 不存在 → 404
            return {"ok": True, "variants": _db.list_variants(conn, product_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.post("/api/products/{product_id}/variants")
def variant_create(product_id: int, body: VariantCreateIn):
    """新增型号。返回新型号与刷新后的产品（前端要就地更新「起价/型号数」）。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                vid = _db.create_variant(
                    conn, product_id, body.code,
                    price_base_cents=body.price_base_cents,
                    price_override_cents=body.price_override_cents,
                    spec=body.spec,
                    name=body.name,
                    price_tiers=body.price_tiers,
                )
            prod = _db.get_product(conn, product_id)
            variants = _db.list_variants(conn, product_id)
            made = [v for v in variants if v["id"] == vid]
            return {"ok": True,
                    "variant": made[0] if made else None,
                    "variants": variants,
                    "product": prod,
                    "album": _db.album_summary(conn, prod["album_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_PRODUCT" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.patch("/api/variants/{variant_id}")
def variant_update(variant_id: int, body: VariantUpdateIn):
    from . import db as _db

    if (body.code is None and body.name is None
            and body.price_base_cents is None
            and body.price_override_cents is None and body.price_visible is None
            and body.spec is None
            and body.price_tiers is None
            and not body.clear_price and not body.clear_override
            and not body.clear_spec):
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOTHING_TO_UPDATE",
            "message": "没有任何要修改的字段",
            "detail": "code / name / price_base_cents / price_override_cents / "
                      "price_visible / spec / clear_price / clear_override / "
                      "clear_spec 至少给一个"}})

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.update_variant(
                    conn, variant_id,
                    code=body.code,
                    name=body.name,
                    price_base_cents=body.price_base_cents,
                    price_override_cents=body.price_override_cents,
                    clear_price=body.clear_price,
                    clear_override=body.clear_override,
                    price_visible=body.price_visible,
                    spec=body.spec,
                    clear_spec=body.clear_spec,
                    price_tiers=body.price_tiers,
                )
            return {"ok": True, **res,
                    "variants": _db.list_variants(conn, res["product_id"]),
                    "album": _db.album_summary(conn, res["album_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code in ("NO_VARIANT", "NO_PRODUCT") else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.delete("/api/variants/{variant_id}")
def variant_delete(variant_id: int):
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.delete_variant(conn, variant_id)
            return {"ok": True, **res,
                    "variants": _db.list_variants(conn, res["product_id"]),
                    "album": _db.album_summary(conn, res["album_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums/{album_id}/prices")
def album_prices(album_id: int):
    """画册内全部产品的录入价（单位：分）。供前端做迁移预览与校验。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            a = _db.get_album(conn, album_id)
            rows = _db.list_prices(conn, album_id)
            return {"ok": True, "base_currency": a.base_currency,
                    "count": len(rows), "products": rows}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


# ==================== 产品价格写入 ====================

class ProductUpdateIn(BaseModel):
    """
    改一个产品的价格。用 None 表示「这一项不动」。

    为什么需要 clear_override 这种别扭的开关
    ----------------------------------------
    JSON 里「字段不传」和「传 null」在 pydantic 的 Optional 下都会变成 None，
    无法区分。而「清空覆盖价」是一个必须支持的动作，所以单独用一个布尔开关，
    让调用方显式表达意图，而不是靠 null 猜。

    clear_base 是同一个道理：前端把价格框清空 = 这个产品还没定价，
    库里得写 NULL。若误写成 0，打包校验会当成「有价格」放行一个零元报价。
    """
    price_base_cents: int | None = Field(
        None, ge=0, description="录入价，单位分。传 null 或省略表示不修改")
    price_override_cents: int | None = Field(
        None, ge=0, description="单品覆盖价，单位分")
    price_visible: bool | None = Field(None, description="对外是否可见")
    clear_override: bool = Field(False, description="置 true 才会真的把覆盖价清空")
    clear_base: bool = Field(False, description="置 true 才会真的把录入价清空（未定价）")


@app.patch("/api/products/{product_id}")
def product_update(product_id: int, body: ProductUpdateIn):
    """
    更新单品价格。写完自动置脏 + 画册版本号 +1，
    这样列表页立刻能显示「有 N 项未打包变更」。
    """
    from . import db as _db

    # 一项都没改就报错，而不是静默把 dirty 标记翻上来。
    # 否则前端一个空 PATCH 就会让整册变成「未打包」，用户莫名其妙。
    if (body.price_base_cents is None and body.price_override_cents is None
            and body.price_visible is None and not body.clear_override
            and not body.clear_base):
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOTHING_TO_UPDATE",
            "message": "没有任何要修改的字段",
            "detail": "price_base_cents / price_override_cents / price_visible / clear_override / clear_base 至少要给一个"}})

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.update_product_prices(
                    conn, product_id,
                    price_base_cents=body.price_base_cents,
                    price_override_cents=body.price_override_cents,
                    price_visible=body.price_visible,
                    clear_override=body.clear_override,
                    clear_base=body.clear_base,
                )
            album = _db.album_summary(conn, res["album_id"])
            return {"ok": True, "product_id": product_id,
                    "album": album, "updated": res}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_PRODUCT" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


# ==================== 品类批量调价 ====================

class CategoryRaiseIn(BaseModel):
    """
    按品类整体调价。percent 是「上调百分比」，10 表示 +10%。

    没有「只调未定价」开关：未定价恒等于 None，乘以任何比例还是 None，
    那种参数翻来覆去都不会产生一个改动。
    """
    percent: float = Field(..., description="上调百分比，10 = +10%")
    confirm: bool = Field(False, description="真正写库时必须为 true")


class BackfillIn(BaseModel):
    """回填品类。目前没有参数 —— 留着是为了以后能加「包含已分类产品」。"""
    pass


@app.get("/api/albums/{album_id}/categories")
def album_categories(album_id: int):
    """
    品类清单，带产品数与未定价数。产品页的筛选芯片直接用这个画。

    空品类会作为一个 category="" 的条目返回（前端显示成「未分类」），
    不会凭空丢掉 —— 老产品迁移过来 category 就是空串。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            return {"ok": True, "categories": _db.category_index(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.post("/api/albums/{album_id}/categories/{category}/raise/preview")
def album_category_raise_preview(album_id: int, category: str,
                                body: CategoryRaiseIn):
    """
    预览按品类调价：只算不改，一个字节都不写库。

    和 /images/plan 同一个思路 —— 让用户在「按下确认」之前就看见
    「这 12 个产品会从 ¥199 变成 ¥219」，而不是事后去审计日志里对账。
    """
    from . import db as _db

    cat = "" if category == "__none__" else category

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            res = _db.preview_category_raise(
                conn, album_id, cat, body.percent)
            return {"ok": True, **res}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_ALBUM" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.post("/api/albums/{album_id}/categories/{category}/raise")
def album_category_raise(album_id: int, category: str, body: CategoryRaiseIn):
    """
    执行按品类调价。不可逆，所以必须 confirm=true。

    为什么 category 走路径而不是 body
    --------------------------------
    品类是这次操作的「主语」，放在 URL 里语义更直白，也顺带解决了一个
    真实问题：body 里传空串表示「未分类」时，pydantic 和「字段没传」分不清，
    而路径里的空串（/categories//raise）是明确不存在的 —— 未分类那一组
    前端统一用 __none__ 占位，到这里再翻译成空串。
    """
    from . import db as _db

    if not body.confirm:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOT_CONFIRMED",
            "message": "这是不可逆操作，请求必须带 confirm=true",
            "detail": "先用 .../raise/preview 看一遍结果"}})

    cat = "" if category == "__none__" else category

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            with _db.transaction(conn):
                res = _db.apply_category_raise(
                    conn, album_id, cat, body.percent)
            return {"ok": True, **res}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code in ("NO_ALBUM", "NO_PRODUCT") else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.post("/api/albums/{album_id}/categories/backfill/preview")
def album_category_backfill_preview(album_id: int):
    """
    预览「从产品名拆品类、回填空白品类」：只算不改。

    用户点一次就能看见「12 个产品会归到 12 个品类、0 个拆不出」，
    再决定要不要真的写进去。拆错品类比留空更烦人 —— 留空最多是没分类，
    拆错会让它在芯片上冒充一个真实品类，还会被批量调价改到。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            return {"ok": True, **_db.preview_category_backfill(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.post("/api/albums/{album_id}/categories/backfill")
def album_category_backfill(album_id: int, body: BackfillIn | None = None):
    """
    执行回填。只写空白品类，不覆盖已有值。

    为什么不需要 confirm
    --------------------
    回填只补空白，不动任何已有品类、不改金额、不置脏、不加版本号 ——
    它不是一个会让人后悔的操作，再来一次也是同样的结果（幂等）。
    所以不学改币种那样必须带 confirm。

    body 允许为空：这个接口目前没有参数，强制前端发一个 {} 只是噪音。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            with _db.transaction(conn):
                res = _db.apply_category_backfill(conn, album_id)
            return {"ok": True, **res}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


# ==================== 图片 ====================

MAX_FILES_PER_POST = 200


class ImportPlanIn(BaseModel):
    """
    paths: 相对路径列表，要带目录（'产品图/FL-200/01.jpg'）。
           只发路径不发字节，所以几百个文件也是几 KB 的请求。
    allow_new: 是否允许按文件夹名新建产品。
    """
    paths: list[str] = Field(default_factory=list, description="相对路径，带目录")
    allow_new: bool = Field(True, description="按文件夹名新建产品")


@app.post("/api/albums/{album_id}/images/plan")
def album_images_plan(album_id: int, body: ImportPlanIn):
    """
    导入前预览：只读文件名与库，不解码、不落盘、不写库。

    为什么单独一个接口
    ------------------
    用户拖进来 500 张、3 GB 的图，先上传再告诉他「会新建 12 个产品」，
    等于为了给一个预览把磁盘写满一半。路径信息几 KB，问一句的成本可以忽略。

    这也是唯一能让用户在上传前改主意的位置：看到「待认领 180 张」就知道
    文件夹命名不对劲，回去改完再拖，比传完再一张张指认省事得多。
    """
    from . import db as _db
    from .image_import import plan as build_plan

    if len(body.paths) > MAX_FILES_PER_POST * 10:
        return JSONResponse(status_code=413, content={"ok": False, "error": {
            "code": "TOO_MANY_PATHS",
            "message": f"一次最多预览 {MAX_FILES_PER_POST * 10} 个路径",
            "detail": "请分批拖入"}})

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            res = build_plan(conn, album_id, body.paths, allow_new=body.allow_new)
            res["album"] = _db.album_summary(conn, album_id)
            return {"ok": True, **res}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.post("/api/albums/{album_id}/images")
async def album_images_upload(
    album_id: int,
    files: list[UploadFile] = File(...),
    paths: str = "",
    allow_new: bool = True,
):
    """
    批量上传。文件夹名优先、文件名兜底地归位，认不出来的先收进「待认领」。

    为什么不上传就拒绝认不出的图
    ----------------------------
    用户拖进来一个文件夹，里面混着「封面.jpg」「包装盒.jpg」。直接丢掉等于
    让他回去重新挑一遍；收下来放在待认领里，他点一下就能指给某个产品。

    paths 为什么走 query 而不是表单字段
    ----------------------------------
    multipart 里每个 part 的 filename 会被浏览器剥掉目录，只剩 '01.jpg'，
    文件夹优先规则就失效了。路径单独用一个 JSON 字段传，按顺序对齐。
    """
    import json as _json
    from starlette.concurrency import run_in_threadpool
    from . import db as _db
    from . import images as _images
    from .image_import import import_files

    if not files:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NO_FILES", "message": "没有收到文件", "detail": ""}})
    if len(files) > MAX_FILES_PER_POST:
        return JSONResponse(status_code=413, content={"ok": False, "error": {
            "code": "TOO_MANY_FILES",
            "message": f"一次最多 {MAX_FILES_PER_POST} 个文件",
            "detail": "请分批上传，界面会自动分批"}})

    # 存在性检查放在读文件之前：画册不存在时不该先把几十 MB 读进内存
    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    rel: list[str] = []
    if paths:
        try:
            parsed = _json.loads(paths)
            if isinstance(parsed, list):
                rel = [str(x) for x in parsed]
        except ValueError:
            return JSONResponse(status_code=400, content={"ok": False, "error": {
                "code": "BAD_PATHS", "message": "paths 不是合法的 JSON 数组",
                "detail": paths[:120]}})

    items: list[tuple[str, bytes]] = []
    for i, f in enumerate(files):
        # 路径比文件名权威；没给路径时退回浏览器给的 filename
        name = rel[i] if i < len(rel) and rel[i] else (f.filename or "")
        size = getattr(f, "size", None)
        if size is not None and size > _images.MAX_BYTES:
            # 超大文件不进内存，直接记一条拒绝。前端会看到原因。
            items.append((name, b""))
            continue
        items.append((name, await f.read()))

    def _run():
        c = _db.connect()
        try:
            return import_files(c, album_id, items, allow_new=bool(allow_new))
        finally:
            c.close()

    try:
        res = await run_in_threadpool(_run)
    except _db.MigrateError as e:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    return {"ok": True, **res}


@app.post("/api/albums/{album_id}/images/single")
async def album_image_upload_single(
    album_id: int,
    file: UploadFile = File(...),
    product_id: int | None = Form(None),
    # 用 Annotated 承载 Form 标记，默认值才是真正的 None。
    # 写成 `= Form(None)` 时，测试直接调用函数会把这个 Form 对象
    # 当成实参绑进 SQL，报 "type 'Form' is not supported"。
    variant_id: Annotated[int | None, Form()] = None,
):
    """
    单张上传。与批量导入是两条独立的路，别混用：

    批量导入（POST /images）按文件夹名/文件名猜归属，认不出的进「待认领」，
    走的是 image_import.plan 那套规则；
    单张上传是用户在某个产品卡片上点了「＋」，归属由他明确指定，
    猜错就是错，所以这里不做任何猜测——给了 product_id 就挂上去，
    没给就落在待认领区。文件名只是展示用，不参与归位。

    variant_id 有值时挂到型号下，product_id 可省略（由型号反查）。
    两者同时给且不一致直接报错：型号归属已经蕴含了产品归属，
    静默改写会得到「图挂在 A 的 B 型号下，product_id 却写着 C」的坏数据。

    为什么不在批量接口上加个 product_id 参数
    ----------------------------------------
    那个接口的 paths 是按顺序对齐多文件的，混进一个「全部挂到某产品」的
    语义后，前端只要漏传一次路径就会把整批图挂错产品。两条语义合在一个
    接口里，出错的代价是整册数据错位，不值得省这一个路由。
    """
    from starlette.concurrency import run_in_threadpool
    from . import db as _db
    from . import images as _images

    data = await file.read()
    if not data:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "EMPTY_FILE", "message": "文件是空的", "detail": ""}})
    if len(data) > _images.MAX_BYTES:
        return JSONResponse(status_code=413, content={"ok": False, "error": {
            "code": "TOO_LARGE",
            "message": f"单张图不能超过 {_images.MAX_BYTES // (1024 * 1024)} MB",
            "detail": f"收到 {len(data)} 字节"}})

    fname = file.filename or "image"

    def _run():
        c = _db.connect()
        try:
            with _db.transaction(c):
                _db.get_album(c, album_id)
                owner = product_id
                if variant_id is not None:
                    vrow = c.execute(
                        "SELECT product_id FROM product_variants WHERE id = ?",
                        (variant_id,),
                    ).fetchone()
                    if vrow is None:
                        raise _db.MigrateError(
                            "NO_VARIANT", f"型号 {variant_id} 不存在")
                    owner = int(vrow["product_id"])
                    if product_id is not None and int(product_id) != owner:
                        raise _db.MigrateError(
                            "CROSS_PRODUCT", "型号不属于该产品",
                            f"型号 {variant_id} 属于产品 {owner}")
                if owner is not None:
                    row = c.execute(
                        "SELECT album_id FROM products WHERE id = ?", (owner,)
                    ).fetchone()
                    if row is None or int(row["album_id"]) != album_id:
                        raise _db.MigrateError(
                            "NO_PRODUCT",
                            f"产品 {owner} 不属于画册 {album_id}")
                try:
                    info = _images.save(album_id, fname, data)
                except _images.ImageError as e:
                    raise _db.MigrateError(e.code, str(e))
                iid = _db.add_image(
                    c, album_id, owner, info["filename"], info["stored"],
                    info["ext"], info["width"], info["height"], info["bytes"],
                    variant_id=variant_id)
                _db.bump_revision(c, album_id)
                return {
                    "image_id": iid,
                    "album_id": album_id,
                    "product_id": owner,
                    "variant_id": variant_id,
                    "filename": info["filename"],
                    "width": info["width"],
                    "height": info["height"],
                    "bytes": info["bytes"],
                    # iid 为 None = 这个归属下已经有同一张图，物理文件只有一份
                    "duplicate": iid is None,
                }
        finally:
            c.close()

    try:
        res = await run_in_threadpool(_run)
    except _db.MigrateError as e:
        status = 404 if e.code in ("NO_ALBUM", "NO_PRODUCT", "NO_VARIANT") else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    return {"ok": True, **res}


@app.get("/api/albums/{album_id}/images")
def album_images(
    album_id: int,
    unclaimed: int = Query(0, ge=0, le=1),
    product_id: int | None = Query(None, description="只看某个产品的图"),
    variant_id: int | None = Query(None, description="只看某个型号的图"),
    variant_only: int = Query(0, ge=0, le=1,
                              description="只返回型号图（配合 product_id 用）"),
):
    """
    图片清单。unclaimed=1 只返回待认领的那一堆。

    给 product_id 默认只回产品级图（不含型号图），因为产品卡片与封面
    用的是这一组；要型号图就显式给 variant_id，或用 variant_only=1。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            rows = _db.list_images(
                conn, album_id,
                product_id=product_id,
                unclaimed=bool(unclaimed),
                variant_id=variant_id,
                variant_only=bool(variant_only),
            )
            for r in rows:
                r["view_url"] = f"/api/images/{r['id']}/view"
                r["thumb_url"] = f"/api/images/{r['id']}/thumb"
            return {"ok": True, "count": len(rows), "images": rows,
                    "stats": _db.image_stats(conn, album_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


def _serve_image(image_id: int, kind: str):
    from . import db as _db
    from . import images as _images

    try:
        conn = _db.connect()
        try:
            img = _db.image_by_id(conn, image_id)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    if img is None:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": "NO_IMAGE", "message": f"图片 {image_id} 不存在", "detail": ""}})

    stored = img["stored"]
    # 落盘名只会是 sha1 十六进制；这里再挡一道，防止脏数据拼出 ../../
    if not stored or not all(c in "0123456789abcdef" for c in stored):
        return JSONResponse(status_code=500, content={"ok": False, "error": {
            "code": "BAD_STORED_NAME", "message": "图片存储名异常", "detail": stored}})

    p = _images.path_of(int(img["album_id"]), stored, kind)
    if not p.is_file():
        return JSONResponse(status_code=410, content={"ok": False, "error": {
            "code": "IMAGE_FILE_MISSING",
            "message": "记录还在，但图片文件已丢失",
            "detail": str(p)}})

    # 图片内容由 sha1 定名，永不变化，可以放心让浏览器长期缓存
    return FileResponse(str(p), media_type="image/jpeg",
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/api/images/{image_id}/view")
def image_view(image_id: int):
    return _serve_image(image_id, "v")


@app.get("/api/images/{image_id}/thumb")
def image_thumb(image_id: int):
    return _serve_image(image_id, "t")


class ImageClaimIn(BaseModel):
    """
    product_id 传 null 表示「退回待认领」。

    这里不需要 clear 之类的开关：只有一个字段，null 的语义没有歧义。

    variant_id 有值 = 挂到该型号下；product_id 可以省略，服务端按型号
    反查所属产品（两者不一致会报 CROSS_PRODUCT，不静默改写）。
    两者都传 null = 退回待认领，同时清掉型号归属。
    """
    product_id: int | None = Field(None, description="改挂到哪个产品；null=退回待认领")
    variant_id: int | None = Field(None, description="改挂到哪个型号；null=产品级")


@app.patch("/api/images/{image_id}")
def image_claim(image_id: int, body: ImageClaimIn):
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.claim_image(
                    conn, image_id, body.product_id, body.variant_id)
                # 图片换了主人，两张产品卡片的缩略图都变了
                _db.touch_images(
                    conn, res["album_id"],
                    [res["from_product_id"], res["to_product_id"]],
                )
            return {"ok": True, **res,
                    "album": _db.album_summary(conn, res["album_id"]),
                    "stats": _db.image_stats(conn, res["album_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code in ("NO_IMAGE", "NO_PRODUCT") else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.delete("/api/images/{image_id}")
def image_delete(image_id: int):
    from . import db as _db
    from . import images as _images

    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.delete_image(conn, image_id)
                _db.touch_images(conn, res["album_id"], [res["product_id"]])
            # 库删成功才删文件：反过来会出现「文件没了但记录还在」的白框图。
            # 但同一张图可能同时挂在别的产品上（去重按产品粒度，物理文件只有一份），
            # 还有引用时必须留着 —— 否则删一张图会把另一张图一起弄坏，
            # 打包时直接被判「图片文件已丢失」而卡住整册。
            if _db.image_refs(conn, res["album_id"], res["stored"]) == 0:
                _images.remove(res["album_id"], res["stored"])
            return {"ok": True, **res,
                    "album": _db.album_summary(conn, res["album_id"]),
                    "stats": _db.image_stats(conn, res["album_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


# ==================== 打包 ====================

class PackIn(BaseModel):
    """
    注意这里没有 size_bytes。
    包的实际体积由服务端生成完后自己 stat 出来 —— 让前端上报体积，
    等于让被测者自己填体检报告，之前那条 91 MB 就是这么来的。
    """
    product_count: int | None = Field(None, ge=0)
    broken_images: int = Field(0, ge=0, description="前端检测到的损坏图片数")
    rate_field: str = Field("cash_buy", description="折算口径，默认现汇买入价")


@app.get("/api/fx/convert-table")
def convert_table_api(field: str = Query("cash_buy")):
    """
    给分享包用的「可直接换算」牌价表。

    为什么不直接让包去读 /api/fx/rates：
    那里是中行的原始行，按中文名索引、还带五个字段的原始数值。
    如果让每个分享包自己在 JS 里再实现一遍「现汇买入 → 现钞买入 → 中间价」
    的回退链，那么主程序和包就会各有一份规则，早晚会分叉成两个价。
    投影只在这里做一次。
    """
    from .pack import convert_table

    if field not in RATE_FIELDS:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "BAD_FIELD", "message": f"field 必须是 {list(RATE_FIELDS)} 之一",
            "detail": ""}})

    by_cn, _by_code, ts = _load_rate_rows()
    if not by_cn:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": "NO_SNAPSHOT", "message": "还没有任何牌价快照", "detail": ""}})

    t = convert_table(by_cn, field)
    return JSONResponse(content={
        "ok": True,
        "field": field,
        "fetched_at": ts,
        "count": len(t["rows"]),
        "rows": t["rows"],
        "notes": t["notes"],
    })


@app.post("/api/albums/{album_id}/pack")
def album_pack(album_id: int, body: PackIn | None = None):
    """
    打包。这是整套流程的出口，因此校验必须是服务端自己算的：
    产品数、未定价数都从库里查，不信前端传的数字。

    顺序刻意是「先出包，再标记」：
      包生成失败  -> 什么都不标记，下次还能重来
      标记失败    -> 磁盘上多一个没人引用的 zip（无害），
                     但绝不会出现「库里说已打包、磁盘上什么都没有」——
                     后者用户会以为发出去了，实际发不出去。
    """
    from . import db as _db
    from .pack import PackError, build as build_pack

    body = body or PackIn()

    try:
        conn = _db.connect()
        try:
            album = _db.album_summary(conn, album_id)
            # 录入币种是本册唯一需要汇率的币种；
            # 外币折算只是投影，不进包，因此不参与打包校验。
            currencies = [] if album["base_currency"] == "CNY" else [album["base_currency"]]

            # 缺图文件由服务端自己数。前端根本不知道磁盘上少了什么，
            # 它传上来的 broken_images 永远是 0 —— 那样打包会静默少图。
            from . import gaps as _gaps
            broken = len(_gaps.broken_images(conn, album_id))

            check = _run_precheck(
                currencies, album["unpriced_count"], broken
            )
            product_count = body.product_count if body.product_count is not None \
                else album["product_count"]

            if not check["can_pack"]:
                with _db.transaction(conn):
                    _db.record_blocked_pack(
                        conn, album_id, check["blockers"], product_count
                    )
                return JSONResponse(status_code=409, content={
                    "ok": False,
                    "error": {
                        "code": "PACK_BLOCKED",
                        "message": f"{len(check['blockers'])} 项问题必须先解决才能打包",
                        "detail": "",
                    },
                    "precheck": check,
                })

            by_cn, _by_code, rate_ts = _load_rate_rows()
            try:
                built = build_pack(
                    conn, album_id,
                    rate_field=body.rate_field,
                    rates_payload={"by_cn": by_cn, "fetched_at": rate_ts},
                    refresh_url=FX_SELF_URL,
                )
            except PackError as e:
                return JSONResponse(status_code=500, content={"ok": False, "error": {
                    "code": e.code, "message": e.message, "detail": ""}})

            try:
                with _db.transaction(conn):
                    res = _db.mark_packed(
                        conn, album_id, built["product_count"],
                        size_bytes=built["size_bytes"],
                        pack_path=built["zip"],
                    )
            except Exception:
                # 标记失败就把刚生成的包删掉，避免磁盘上越积越多孤儿文件
                try:
                    Path(built["zip"]).unlink(missing_ok=True)
                except OSError:
                    pass
                raise

            return {
                "ok": True,
                "pack": {
                    **res,
                    "size_bytes": built["size_bytes"],
                    "zip_name": built["zip_name"],
                    "download_url": f"/api/albums/{album_id}/pack/download",
                    "currencies": built["currencies"],
                    "rate_fetched_at": built["rate_fetched_at"],
                },
                "precheck": check,
                "album": _db.album_summary(conn, album_id),
            }
        finally:
            conn.close()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_ALBUM" else 400
        return JSONResponse(status_code=status, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/api/albums/{album_id}/pack/download")
def album_pack_download(album_id: int):
    """
    下载最近一次成功生成的包。
    按库里的记录找文件，而不是按当前版本号拼路径 ——
    打包后又改过价格时，当前版本号已经比产物的版本号高了。
    """
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            row = _db.latest_pack_record(conn, album_id)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})

    if not row:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": "NO_PACK", "message": "这本画册还没有成功打包过", "detail": ""}})

    p = Path(row["pack_path"] or "")
    if not p.is_file():
        return JSONResponse(status_code=410, content={"ok": False, "error": {
            "code": "PACK_FILE_MISSING",
            "message": "打包记录还在，但文件已被移动或删除",
            "detail": str(p)}})

    return FileResponse(
        str(p),
        media_type="application/zip",
        filename=p.name,
    )


@app.post("/api/packs/unpack")
async def pack_unpack(
    file: UploadFile = File(...),
    name: str = Form(""),
    tag_resolutions: str = Form(""),
    expected_tag_fingerprint: str = Form(""),
):
    """
    导入分享包：把发出去的 zip 还原成一本可编辑画册。

    为什么要单独一个路由而不是塞进 /api/albums/{id}/import
    ------------------------------------------------------
    分享包里已经有画册名和币种，导入时画册还不存在 —— 没有 id 可用。
    硬要凑一个「先建空画册再导入」的两步流程，中间失败就会留下空壳。

    name 是可选的新画册名。不给就用包里的名字；给了就改名 ——
    同一个包导入两次很常见（对比两份报价），重名不会报错，
    但用户往往想加个「（客户改过）」之类的后缀。

    返回值里 warnings 必须原样展示给用户：导入是有损的
    （册级加价率不随包传递），不说清会让人以为「导入 = 完整恢复」。
    """
    from starlette.concurrency import run_in_threadpool

    from . import db as _db
    from .album_archive import MAX_TOTAL, ArchiveError, TagConflicts
    from .unpack import UnpackError, unpack_file

    if not file.filename:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NO_FILE", "message": "没有收到文件", "detail": ""}})

    try:
        choices = json.loads(tag_resolutions) if tag_resolutions else None
    except (ValueError, TypeError):
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "BAD_TAG_CHOICES", "message": "标签冲突选项格式错误", "detail": ""}})

    # 落到临时文件而不是全放内存：分享包可能有几百 MB，
    # zipfile 需要随机读，BytesIO 也能用但会白占一份内存。
    import tempfile
    from pathlib import Path as _Path

    tmp = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    tmp_path = _Path(tmp.name)
    try:
        size = 0
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_TOTAL:
                return JSONResponse(status_code=413, content={"ok": False, "error": {
                    "code": "ZIP_TOO_LARGE", "message": "画册包超过 2GB 限制", "detail": ""}})
            tmp.write(chunk)
        tmp.close()
        if not size:
            return JSONResponse(status_code=400, content={"ok": False, "error": {
                "code": "EMPTY_FILE", "message": "文件是空的", "detail": ""}})

        def _run():
            c = _db.connect()
            try:
                return unpack_file(c, tmp_path, name_override=name.strip(), tag_resolutions=choices,
                                   expected_tag_fingerprint=expected_tag_fingerprint or None)
            finally:
                c.close()

        try:
            res = await run_in_threadpool(_run)
        except TagConflicts as e:
            return JSONResponse(status_code=409, content={"ok": False, "error": {
                "code": "TAG_CONFLICTS", "message": str(e), "detail": ""},
                "tagConflicts": e.conflicts, "tagFingerprint": e.fingerprint})
        except ArchiveError as e:
            return JSONResponse(status_code=400, content={"ok": False, "error": {
                "code": "BAD_ARCHIVE", "message": str(e), "detail": ""}})
        except UnpackError as e:
            return JSONResponse(status_code=400, content={"ok": False, "error": {
                "code": e.code, "message": e.message, "detail": e.detail}})
        except _db.MigrateError as e:
            return JSONResponse(status_code=400, content={"ok": False, "error": {
                "code": e.code, "message": e.message, "detail": e.detail}})
        except Exception as e:                      # noqa: BLE001
            # 导入是最容易被畸形包搞崩的入口（zip 结构千奇百怪）。
            # 兜住它，至少给前端一个能看懂的 500，而不是连接被重置。
            return JSONResponse(status_code=500, content={"ok": False, "error": {
                "code": "UNPACK_FAILED",
                "message": "导入失败，包可能已损坏",
                "detail": f"{type(e).__name__}: {e}"}})

        # 导入完成后补一次画册摘要，前端不必再查一次
        c = _db.connect()
        try:
            album = _db.album_summary(c, res["album_id"])
        finally:
            c.close()
        return {"ok": True, **res, "album": album}
    finally:
        tmp.close()
        try:
            tmp_path.unlink(missing_ok=True)
        except (OSError, UnboundLocalError):
            pass


@app.get("/api/albums/{album_id}/pack/history")
def album_pack_history(album_id: int):
    """打包记录，含被拦下的那次及当时的原因。"""
    from . import db as _db

    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            records = _db.list_pack_records(conn, album_id)
            for r in records:
                # blockers 存的是 JSON 字符串，直接给前端会变成一坨转义字符
                if r.get("blockers"):
                    try:
                        r["blockers"] = json.loads(r["blockers"])
                    except (ValueError, TypeError):
                        r["blockers"] = []
                else:
                    r["blockers"] = []
            return {"ok": True, "count": len(records), "records": records}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return JSONResponse(status_code=404, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": e.detail}})


@app.get("/")
def index():
    """极简调试页，方便浏览器直接点「更新」验证接口。"""
    """极简调试页，方便浏览器直接点「更新」验证接口。"""
    html = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>FX Service</title><style>
body{font:13px -apple-system,"PingFang SC",sans-serif;padding:24px;max-width:900px;margin:0 auto}
h1{font-size:15px;font-weight:500}
button{padding:6px 14px;border-radius:8px;border:1px solid #ccc;background:#fff;cursor:pointer}
button.pri{background:#0071e3;color:#fff;border-color:transparent}
pre{background:#f4f4f6;padding:12px;border-radius:8px;overflow:auto;font-size:11px;line-height:1.6}
table{border-collapse:collapse;width:100%;font-size:11.5px;margin-top:10px}
th,td{padding:5px 8px;border-bottom:1px solid #eee;text-align:right}
th:first-child,td:first-child{text-align:left}
th{color:#888;font-weight:400}
</style></head><body>
<h1>汇率牌价服务</h1>
<p><button class="pri" onclick="go()">一键更新</button>
<span id="st" style="margin-left:10px;color:#888"></span></p>
<div id="out"></div>
<script>
async function go(){
  var st=document.getElementById('st'), out=document.getElementById('out');
  st.textContent='请求中…'; out.innerHTML='';
  var t0=performance.now();
  try{
    var r=await fetch('/api/fx/rates');
    var j=await r.json();
    st.textContent='耗时 '+Math.round(performance.now()-t0)+'ms · HTTP '+r.status;
    if(!j.ok){
      out.innerHTML='<pre style="color:#d70015">'+JSON.stringify(j.error,null,2)+'</pre>';return;
    }
    var h='<p>'+j.count+' 个币种 · 牌价时间 '+j.fetched_at+' · 服务端耗时 '+j.elapsed_ms+'ms</p>';
    h+='<table><tr><th>货币</th><th>现汇买入</th><th>现钞买入</th><th>现汇卖出</th><th>现钞卖出</th><th>折算价</th></tr>';
    j.rows.forEach(function(x){
      function f(v){return v===null?'—':v.toFixed(4)}
      h+='<tr><td>'+x.name+'</td><td>'+f(x.cash_buy)+'</td><td>'+f(x.note_buy)+'</td><td>'+f(x.cash_sell)+'</td><td>'+f(x.note_sell)+'</td><td>'+f(x.mid)+'</td></tr>';
    });
    h+='</table>';
    if(j.warnings.length){h+='<pre>'+j.warnings.join('\\n')+'</pre>';}
    out.innerHTML=h;
  }catch(e){ st.textContent='JS 异常'; out.innerHTML='<pre style="color:#d70015">'+e+'</pre>'; }
}
</script></body></html>"""
    return HTMLResponse(html)
