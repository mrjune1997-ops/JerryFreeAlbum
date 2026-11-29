"""
选购单接口：/api/albums/{id}/selections 与 /api/selections/{id}。

单独一个 router 的原因
----------------------
与 desktop_api / mobile_api 同一个思路：这块功能只有桌面端界面在用，
逻辑上是一个自成一体的「小业务」（挑货 → 计数 → 报总价 → 出单）。
挂在 fx_api 里会让那个已经 2000 行的文件再多两百行，且和汇率、打包混在一起，
以后想单独复用到手机端时又得先拆。

错误约定与项目其余部分一致：{ok:false, error:{code, message, detail}}。
404 只给「这个 id 不存在」，其余（未定价、选了错的型号）用 400/409，
因为它们是「参数在业务上不合法」，不是资源缺失 ——
前端据此区分「刷新一下」还是「换个操作」。
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import db as _db
from . import quote as _quote

router = APIRouter()

#: 这些 code 表示「请求指向的东西不存在」，映射 404；其余一律 400。
_NOT_FOUND = {"NO_ALBUM", "NO_SELECTION", "NO_PRODUCT", "NO_VARIANT", "NO_ITEM",
              "NO_IMAGE"}


def _err(e: _db.MigrateError) -> JSONResponse:
    status = 404 if e.code in _NOT_FOUND else 400
    return JSONResponse(status_code=status, content={"ok": False, "error": {
        "code": e.code, "message": e.message, "detail": e.detail}})


class SelectionCreateIn(BaseModel):
    title: str = Field("", max_length=120, description="留空自动按日期命名")
    customer: str = Field("", max_length=120)
    note: str = Field("", max_length=2000)
    #: 建单时就指定抬头身份。不传 = 跟随默认身份（之后改默认会自动生效）。
    profile_id: int | None = Field(None, ge=1)


class InstallmentIn(BaseModel):
    """一期付款。label 留空时界面显示「第 N 期」。"""
    label: str = Field("", max_length=24)
    percent: float = Field(0, ge=0, le=100)


class SelectionUpdateIn(BaseModel):
    title: str | None = Field(None, max_length=120)
    customer: str | None = Field(None, max_length=120)
    note: str | None = Field(None, max_length=2000)
    clauses: list[str] | None = None
    refresh_stamp: bool = False
    #: 这张单的抬头用哪张名片。不传 = 保持原样（新单子没指定时用默认身份）。
    profile_id: int | None = Field(None, ge=1)
    #: 显式清成「跟随默认身份」。与 profile_id 互斥，见 db.update_selection 注释。
    clear_profile: bool = False
    #: 换算本单金额；锁定汇率快照并保留原币原金额，反复切换无累计误差。
    currency: str | None = Field(None, min_length=3, max_length=3)
    fx_rate: float | None = Field(None, gt=0, description="手动汇率：1 单位目标外币 = 多少 CNY")
    order_no: str | None = Field(None, max_length=120)
    order_date: str | None = Field(None, max_length=10)
    language: str | None = Field(None, max_length=12)
    customer_info: dict[str, str] | None = None
    #: 整单减免（分）。0 = 取消减免，所以「不传」和「传 0」必须能区分 ——
    #: 这也是这里全部用 Optional 而不是 default=0 的原因。
    discount_cents: int | None = Field(None, ge=0)
    #: 运费（分）。通常计入税基（客户要求 FOB 时填 0 即可）。
    freight_cents: int | None = Field(None, ge=0)
    #: 税率（%）。夹在 0–100，超出直接 400，不静默截断金额参数。
    tax_percent: float | None = Field(None, ge=0, le=100)
    #: 单价已含税。true 时合计不再加一遍税，但税额仍单独列出供客户核对。
    tax_included: bool | None = None
    #: 定金比例（%）。0 = 不分期，报价单不出现定金/尾款两行。
    deposit_percent: float | None = Field(None, ge=0, le=100)
    #: 多期付款。传 [] = 取消分期，不传 = 不动。
    #:
    #: 与 deposit_percent 的关系：分期更细，填了就以它为准，
    #: deposit_percent 会被同步成第一期的比例（见 db.update_selection）。
    #: 期数上限 6，每期 0–100，超过 100 的合计会被夹到 100 并标记。
    installments: list[InstallmentIn] | None = None


class SelectionItemIn(BaseModel):
    """
    加入一行。unit_price_cents 一般不用传：服务端按当前对外价算。

    留这个字段是给「这个客户单独谈过价」的场景：报价单上的数字可以人工指定，
    但清单一存下来就是快照，之后产品调价不会倒回来改这张单。
    """
    product_id: int
    variant_id: int | None = None
    qty: int = Field(1, ge=1, le=1_000_000)
    unit: str = Field("套", max_length=8)
    unit_price_cents: int | None = Field(None, ge=0)
    #: 这一行的临时折扣（%）。与改单价二选一：折扣留着「原价」在库里，
    #: 客户问「你打了多少折」时能答得上；直接改单价则只剩一个折后数。
    discount_percent: float = Field(0, ge=0, le=100)


class SelectionItemPatchIn(BaseModel):
    qty: int | None = Field(None, ge=1, le=1_000_000)
    unit: str | None = Field(None, max_length=8)
    unit_price_cents: int | None = Field(None, ge=0)
    discount_percent: float | None = Field(None, ge=0, le=100)
    unit_reduction_cents: int | None = Field(None, ge=0)


class SelectionBindIn(BaseModel):
    item_ids: list[int] = Field(..., min_length=1, max_length=250)
    action: str = Field("bind", pattern="^(bind|unbind)$")


# 显式解析前向引用。
#
# 本模块有 `from __future__ import annotations`，所有注解在运行时都是字符串；
# 而 SelectionUpdateIn 里引用了在它上面定义的 InstallmentIn。正常情况下
# pydantic 首次使用时会自行解析，但只要模块被以某种顺序导入（例如测试里
# 先 import db、再由 db 间接触发模型构造），解析时机就可能落在
# InstallmentIn 进入命名空间之前，报
#   `SelectionUpdateIn` is not fully defined; you should define `InstallmentIn`
# 这个错误只跟导入顺序有关，跟代码对不对无关 —— 属于最难查的一类偶发失败。
# 这里在模块加载末尾主动 rebuild 一次，把时机钉死。
SelectionUpdateIn.model_rebuild()


def _has_money_params(body: SelectionUpdateIn) -> bool:
    """
    有没有任何一个整单金额参数。

    tax_included 单独判 is not None 而不是靠真假：false 是合法值
    （客户取消「含税报价」），和「没传」不是一回事。
    """
    return any(getattr(body, k) is not None for k in (
        "discount_cents", "freight_cents", "tax_percent",
        "tax_included", "deposit_percent", "installments"))


# ---------------------------------------------------------------- 单头

@router.get("/api/albums/{album_id}/selections")
def selection_list(album_id: int):
    """画册下的选购单列表（新的在前），带行数与总金额。"""
    try:
        conn = _db.connect()
        try:
            _db.get_album(conn, album_id)
            rows = _db.list_selections(conn, album_id)
            return {"ok": True, "count": len(rows), "selections": rows}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.post("/api/albums/{album_id}/selections")
def selection_create(album_id: int, body: SelectionCreateIn):
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                sid = _db.create_selection(
                    conn, album_id, body.title, body.customer, body.note,
                    profile_id=body.profile_id)
            return {"ok": True, **_db.selection_detail(conn, sid)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.get("/api/selections/{selection_id}")
def selection_get(selection_id: int):
    """一张单的完整视图：明细（含图片 id 与当前价）+ 合计。"""
    try:
        conn = _db.connect()
        try:
            return {"ok": True, **_db.selection_detail(conn, selection_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.patch("/api/selections/{selection_id}")
def selection_update(selection_id: int, body: SelectionUpdateIn):
    if (body.title is None and body.customer is None and body.note is None
            and body.profile_id is None and not body.clear_profile
            and body.clauses is None and not body.refresh_stamp
            and body.currency is None and not _has_money_params(body)
            and all(getattr(body, k) is None for k in ("order_no", "order_date", "language", "customer_info"))):
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOTHING_TO_UPDATE", "message": "没有任何要修改的字段",
            "detail": "title / customer / note / profile_id / currency / "
                      "discount_cents / freight_cents / tax_percent / "
                      "tax_included / deposit_percent / installments "
                      "至少给一个"}})
    if body.profile_id is not None and body.clear_profile:
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "CONFLICTING_UPDATE", "message": "不能同时指定和清空身份",
            "detail": "profile_id 与 clear_profile 只能给一个，否则无法判断以哪个为准"}})
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                _db.update_selection(conn, selection_id,
                                     title=body.title, customer=body.customer,
                                     note=body.note,
                                     profile_id=body.profile_id,
                                     clear_profile=body.clear_profile,
                                     currency=body.currency,
                                     fx_rate=body.fx_rate, order_no=body.order_no,
                                     order_date=body.order_date, language=body.language,
                                     customer_info=body.customer_info,
                                     clauses=body.clauses,
                                     refresh_stamp=body.refresh_stamp,
                                     discount_cents=body.discount_cents,
                                     freight_cents=body.freight_cents,
                                     tax_percent=body.tax_percent,
                                     tax_included=body.tax_included,
                                     deposit_percent=body.deposit_percent,
                                     installments=(
                                         [x.model_dump()
                                          for x in body.installments]
                                         if body.installments is not None
                                         else None))
            return {"ok": True, **_db.selection_detail(conn, selection_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.delete("/api/selections/{selection_id}")
def selection_delete(selection_id: int):
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.delete_selection(conn, selection_id)
            return {"ok": True, **res}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


# ---------------------------------------------------------------- 明细

@router.post("/api/selections/{selection_id}/items")
def selection_item_add(selection_id: int, body: SelectionItemIn):
    """
    加一行。同一「产品 + 型号」已存在时合并数量（merged=true）。

    每次都返回整张单：前端要把新行画出来、把合计改掉、还要处理
    「原来就有这一行」的分支 —— 让服务端回全量比前端自己拼省一个分支。
    """
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.add_selection_item(
                    conn, selection_id, body.product_id,
                    variant_id=body.variant_id, qty=body.qty, unit=body.unit,
                    unit_price_cents=body.unit_price_cents,
                    discount_percent=body.discount_percent,
                )
            return {"ok": True, **res, **_db.selection_detail(conn, selection_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.patch("/api/selection-items/{item_id}")
def selection_item_update(item_id: int, body: SelectionItemPatchIn):
    if (body.qty is None and body.unit is None
            and body.unit_price_cents is None
            and body.discount_percent is None
            and body.unit_reduction_cents is None):
        return JSONResponse(status_code=400, content={"ok": False, "error": {
            "code": "NOTHING_TO_UPDATE", "message": "没有任何要修改的字段",
            "detail": "qty / unit / unit_price_cents / discount_percent / unit_reduction_cents "
                      "至少给一个"}})
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.update_selection_item(
                    conn, item_id, qty=body.qty, unit=body.unit,
                    unit_price_cents=body.unit_price_cents,
                    discount_percent=body.discount_percent,
                    unit_reduction_cents=body.unit_reduction_cents)
            return {"ok": True, **res,
                    **_db.selection_detail(conn, res["order_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.delete("/api/selection-items/{item_id}")
def selection_item_delete(item_id: int):
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                res = _db.delete_selection_item(conn, item_id)
            return {"ok": True, **res,
                    **_db.selection_detail(conn, res["order_id"])}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.post("/api/selections/{selection_id}/bind")
def selection_bind(selection_id: int, body: SelectionBindIn):
    """把清单中选中的多个商品绑定成组，或解除这些商品的绑定。"""
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                changed = _db.bind_selection_items(
                    conn, selection_id, body.item_ids, body.action)
            return {"ok": True, **changed, **_db.selection_detail(conn, selection_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


@router.post("/api/selections/{selection_id}/items/sync-prices")
def selection_sync_prices(selection_id: int):
    """
    把变过价的明细刷成当前价。用户手动点，不在读取时自动改 ——
    自动改会让「上周发出去的单子和现在打开的不一样」，正是快照要防的事。
    """
    try:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                changed = _db.sync_selection_prices(conn, selection_id)
            return {"ok": True, "changed": changed,
                    **_db.selection_detail(conn, selection_id)}
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)


# ---------------------------------------------------------------- 分享

@router.post("/api/selections/{selection_id}/share")
def selection_share(selection_id: int, lang: str | None = None):
    """
    生成可发给客户的单文件 HTML，返回落盘路径与大小。

    不直接返回文件字节：桌面端要告诉用户「文件在哪、有多大、发哪个」，
    用户下一步通常是把它拖进微信 —— 给路径 + 一个「打开所在文件夹」
    比启动一次浏览器下载更贴近实际动作。
    """
    try:
        conn = _db.connect()
        try:
            res = _quote.build(conn, selection_id, lang=lang)
            return res
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)
    except _quote.QuoteError as e:      # 模板/磁盘问题，不是用户输入问题
        return JSONResponse(status_code=500, content={"ok": False, "error": {
            "code": e.code, "message": e.message, "detail": ""}})
    except OSError as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": {
            "code": "WRITE_FAILED", "message": "无法写入分享文件",
            "detail": str(e)}})


@router.get("/api/selections/{selection_id}/share/file")
def selection_share_file(selection_id: int, lang: str | None = None):
    """
    重新生成并作为附件返回。给「打开所在文件夹」不可用的情况兜底
    （数据目录被改到只读位置、用户在远程桌面上看不到本机文件夹）。
    """
    try:
        conn = _db.connect()
        try:
            res = _quote.build(conn, selection_id, lang=lang)
        finally:
            conn.close()
    except _db.MigrateError as e:
        return _err(e)
    except OSError as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": {
            "code": "WRITE_FAILED", "message": "无法写入分享文件",
            "detail": str(e)}})
    return FileResponse(res["path"], media_type="text/html; charset=utf-8",
                        filename=res["filename"])
