"""手机端（安卓）同步接口。

设计边界
--------
1. 只读为主：手机端是"用画册"，不产生主数据。这里唯一的写入口是
   /actions（图片归位、识图纠错），且都只是把手机侧的观察结果交回 PC 复核。
2. 独立命名空间 /api/mobile/*：现有 /api/albums/* 的字段是按桌面展示裁的，
   手机需要聚合（参数、图片、牌价快照一次给全）。混用会让两边互相牵制。
3. 默认不监听外网。这些路由挂在同一个 app 上，是否对外开放取决于
   uvicorn 绑定的是 127.0.0.1 还是 0.0.0.0 —— 由桌面端"启动同步服务"按钮决定，
   本模块不自己开端口。

价格语义（与 PC 端严格一致）
--------------------------
price_base_cents = NULL → 未定价，手机显示「询价」
price_cents      = 0    → 已定价为零（占位），需配合 all_zero 提示
"""

from __future__ import annotations

import hashlib
import io
import logging
import secrets
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, Header, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from . import db as _db
from . import pricing as _pricing
from .version import __version__

log = logging.getLogger("free_album.mobile")

router = APIRouter(prefix="/api/mobile", tags=["mobile"])

# 配对令牌 10 分钟；设备令牌长期有效，由 PC 侧手动撤销
PAIR_TTL_SECONDS = 600
SERVER_VERSION = __version__

# 进程内的配对会话。放内存而不是库：PC 重启即失效是期望行为，
# 也是安全边界的一部分（重启后必须重新扫码）。
_pair_sessions: dict[str, dict] = {}
_pair_exchange_lock = threading.Lock()

# 只允许本机访问的网段判定。
# 这些接口是「PC 自己在管自己」，一旦同步服务绑到 0.0.0.0，
# 同一 WiFi 下的任何人也能请求到它们 —— /session 会返回全部长期设备令牌，
# 等于把别人的钥匙贴到公告栏。所以在这里硬拦。
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "", "testclient", "::ffff:127.0.0.1"}


def _is_remote(request: Request | None) -> bool:
    """
    是否来自非本机。

    request 为 None 表示被直接函数调用（测试或内部调用），按本机处理 ——
    真正的 HTTP 请求一定会带上 Request，不会被误判。
    """
    if request is None:
        return False
    client = getattr(request, "client", None)
    host = (getattr(client, "host", "") or "").strip().lower()
    return host not in _LOCAL_HOSTS


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _err(status: int, code: str, message: str, detail: str = "") -> JSONResponse:
    return JSONResponse(status_code=status, content={
        "ok": False, "error": {"code": code, "message": message, "detail": detail}})


# ==================== 配对会话（PC 侧界面调用） ====================

@router.post("/session/open")
def session_open(request: Request = None):
    """
    生成一次性配对码，供 PC 界面渲染二维码。

    返回的 token 只在这里出现一次；PC 界面把它编进二维码，
    手机扫码后用它换长期设备令牌。10 分钟内不兑换即失效。

    仅限本机：这个接口会吐出「能换长期钥匙」的敲门砖，
    不能让它从局域网随便拿到。
    """
    if _is_remote(request):
        return _err(403, "LOCAL_ONLY", "配对码只能在电脑本机生成")
    token = secrets.token_hex(8)
    _pair_sessions[token] = {"created": time.time(), "used": False}
    exp = datetime.now().astimezone() + timedelta(seconds=PAIR_TTL_SECONDS)
    return {
        "ok": True,
        "pair_token": token,
        "expires_at": exp.isoformat(timespec="seconds"),
        "ttl_seconds": PAIR_TTL_SECONDS,
    }


@router.get("/session")
def session_state(request: Request = None):
    """PC 界面轮询：服务是否开着、有几台设备配对过、二维码还剩多久。

    仅限本机：返回体里的 devices[].token 是长期钥匙，局域网可见就是把
    所有已配对手机的控制权交出去。手机端有自己的 /manifest，不需要这个。
    """
    if _is_remote(request):
        return _err(403, "LOCAL_ONLY", "设备列表只在电脑本机可查")
    now = time.time()
    live = [
        {"token": k, "remaining": max(0, int(PAIR_TTL_SECONDS - (now - v["created"])))}
        for k, v in _pair_sessions.items()
        if not v["used"] and now - v["created"] < PAIR_TTL_SECONDS
    ]
    conn = _db.connect()
    try:
        # 带上 token：PC 的「撤销」按钮要用它定位设备。
        # 这些路由只监听 127.0.0.1（见模块头注释），令牌不外泄。
        devs = conn.execute(
            "SELECT device_id, token, name, remark, created_at, last_seen FROM mobile_devices"
            " ORDER BY last_seen DESC"
        ).fetchall()
    except Exception:
        devs = []
    finally:
        conn.close()
    return {
        "ok": True,
        "server_version": SERVER_VERSION,
        "pair_sessions": live,
        "devices": [dict(d) for d in devs],
        "server_time": _now_iso(),
    }


@router.patch("/devices/{token}")
def rename_device_local(token: str, body: dict, request: Request = None):
    """Rename a paired device from the desktop only; pairing keeps this remark."""
    if _is_remote(request):
        return _err(403, "LOCAL_ONLY", "只能在电脑本机修改设备备注")
    name = body.get("name") if isinstance(body, dict) else None
    if not isinstance(name, str) or len(name.strip()) > 40:
        return _err(400, "BAD_NAME", "设备备注最多 40 个字符")
    conn = _db.connect()
    try:
        with _db.transaction(conn):
            row = conn.execute("SELECT device_id, name FROM mobile_devices WHERE token=?", (token,)).fetchone()
            if row is None:
                return _err(404, "NO_DEVICE", "没有这个设备")
            remark = name.strip()
            conn.execute("UPDATE mobile_devices SET remark=? WHERE token=?", (remark, token))
        return {"ok": True, "name": remark or row["name"], "remark": remark}
    finally:
        conn.close()


# ==================== 配对 ====================

def _auth(token: str | None) -> dict | None:
    """校验设备令牌，返回设备记录；无效返回 None。"""
    if not token:
        return None
    conn = _db.connect()
    try:
        row = conn.execute(
            "SELECT * FROM mobile_devices WHERE token = ?", (token,)
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE mobile_devices SET last_seen = ? WHERE token = ?",
            (_now_iso(), token),
        )
        conn.commit()
        return dict(row)
    except Exception:
        return None
    finally:
        conn.close()


@router.post("/pair")
def pair(body: dict):
    # Serialize token consumption with the DB commit; the UI and sync server
    # run on different threads in the same process.
    with _pair_exchange_lock:
        return _pair_exchange(body)


def _pair_exchange(body: dict):
    """
    用配对码换长期设备令牌。

    为什么要两步：配对码是"敲门砖"（一次性、短时效），
    设备令牌是"长期钥匙"（可单独撤销）。只用配对码意味着每 10 分钟重扫一次，
    展会现场不可接受；只用长期令牌则无法安全地首次建立信任。
    """
    token = (body or {}).get("token", "")
    device_name = (body or {}).get("device_name", "Android 设备")[:40]
    device_id = (body or {}).get("device_id", "")[:64]

    sess = _pair_sessions.get(token)
    if not sess:
        return _err(401, "BAD_PAIR_TOKEN", "配对码无效，请在电脑上重新生成二维码")
    if sess["used"]:
        # A lost HTTP response must not strand the same installed phone.
        # The code remains single-device and expires normally; revocation wins.
        if (device_id and sess.get("device_id") == device_id
                and time.time() - sess["created"] <= PAIR_TTL_SECONDS):
            saved = sess.get("response")
            if saved and _auth(saved["device_token"]):
                return saved
        return _err(401, "PAIR_TOKEN_USED", "这个配对码已经用过了，请重新扫码")
    if time.time() - sess["created"] > PAIR_TTL_SECONDS:
        _pair_sessions.pop(token, None)
        return _err(401, "PAIR_TOKEN_EXPIRED", "二维码已过期（10 分钟有效），请重新生成")

    dev_token = "dt_" + secrets.token_hex(16)
    now = _now_iso()

    conn = _db.connect()
    try:
        if not device_id:
            device_id = "android-" + secrets.token_hex(6)
        # 同一台设备重扫：复用旧记录、换新令牌，不堆出多条。
        # 注意必须「先 UPDATE，改不到再 INSERT」而不是只 UPDATE ——
        # 首次配对时手机也会带 device_id，那一行还不存在，
        # 纯 UPDATE 会更新 0 行却照样返回 ok，设备拿到一个库里没有的令牌，
        # 之后每次请求都是 401，且用户完全看不出哪里错了。
        cur = conn.execute(
            "UPDATE mobile_devices SET token = ?, name = CASE WHEN COALESCE(remark,'')='' THEN ? ELSE name END, last_seen = ?"
            " WHERE device_id = ?",
            (dev_token, device_name, now, device_id),
        )
        if cur.rowcount == 0:
            conn.execute(
                "INSERT INTO mobile_devices (device_id, token, name, created_at, last_seen)"
                " VALUES (?, ?, ?, ?, ?)",
                (device_id, dev_token, device_name, now, now),
            )
        conn.commit()
    finally:
        conn.close()

    response = {
        "ok": True,
        "device_token": dev_token,
        "device_id": device_id,
        "server": {"version": SERVER_VERSION,
                   "name": (body or {}).get("host_name") or "Jerry Free Album"},
        "paired_at": now,
    }
    sess.update(used=True, device_id=device_id, response=response)
    return response


@router.delete("/devices/{token}")
def revoke_device(token: str, request: Request = None):
    """撤销某台设备。仅限本机 —— 否则局域网里任何人都能把你的手机踢下线。"""
    if _is_remote(request):
        return _err(403, "LOCAL_ONLY", "只能在本机撤销设备")
    conn = _db.connect()
    try:
        cur = conn.execute("DELETE FROM mobile_devices WHERE token = ?", (token,))
        conn.commit()
        if cur.rowcount == 0:
            return _err(404, "NO_DEVICE", "没有这个设备")
        return {"ok": True, "revoked": token}
    finally:
        conn.close()


# ==================== 同步数据 ====================

def _album_brief(conn, album_row: dict) -> dict:
    """
    画册摘要。补齐手机端判断"能不能放心用"所需的三个数字：
      priced_count  非零价格的产品数
      all_zero      全册都是 0（占位状态）
      image_count   图片数，用于估算下载量
    """
    aid = album_row["id"]
    stats = _db.image_stats(conn, aid)
    priced = conn.execute(
        "SELECT COUNT(*) FROM products WHERE album_id = ?"
        " AND COALESCE(price_override_cents, price_base_cents, 0) > 0",
        (aid,),
    ).fetchone()[0]

    cover = conn.execute(
        "SELECT id FROM images WHERE album_id = ? AND product_id IS NOT NULL"
        " ORDER BY id LIMIT 1",
        (aid,),
    ).fetchone()

    # 已打包的分享包：手机端可直接取走离线分发（见 /albums/{id}/pack）。
    # 这里只报「有没有、多大、叫什么」，不读文件内容 —— manifest 要保持在 2KB 级。
    pack = _db.latest_pack_record(conn, aid)
    pack_info = {"available": False, "filename": "", "bytes": 0, "created_at": ""}
    if pack:
        p = Path(pack.get("pack_path") or "")
        pack_info = {
            "available": p.is_file(),
            "filename": p.name,
            "bytes": int(pack.get("size_bytes") or 0),
            "created_at": pack.get("created_at") or "",
        }

    return {
        "id": aid,
        "name": album_row["name"],
        "base_currency": album_row["base_currency"],
        "rule_percent": album_row.get("rule_percent", 0.0),
        "revision": album_row["revision"],
        "product_count": album_row.get("product_count", 0),
        "image_count": stats["total"],
        "image_bytes": stats["bytes"],
        "priced_count": int(priced or 0),
        "all_zero": int(priced or 0) == 0 and stats["total"] > 0,
        "show_price": bool(album_row.get("show_price", True)),
        "packed_at": album_row.get("packed_at"),
        "cover_image_id": cover["id"] if cover else None,
        "pack": pack_info,
    }


@router.get("/manifest")
def manifest(authorization: str | None = Header(None)):
    """
    同步探活。手机每次打开都先打这个，<2KB。

    只回版本号等极轻量信息：手机据此判断"要不要下 25MB"。
    真正的数据在 /bundle。
    """
    dev = _auth(_bearer(authorization))
    if not dev:
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    conn = _db.connect()
    try:
        rows = conn.execute(
            "SELECT a.id, a.name, a.base_currency, a.rule_percent, a.show_price, a.revision,"
            " a.packed_at, COUNT(p.id) AS product_count"
            " FROM albums a LEFT JOIN products p ON p.album_id = a.id"
            " GROUP BY a.id ORDER BY a.updated_at DESC, a.id DESC"
        ).fetchall()
        albums = [_album_brief(conn, dict(r)) for r in rows]
    finally:
        conn.close()

    return {"ok": True,
            "server": {"version": SERVER_VERSION, "time": _now_iso()},
            "albums": albums}


@router.get("/albums/{album_id}/bundle")
def bundle(album_id: int, authorization: str | None = Header(None)):
    """
    整册数据：产品 + 规格 + 图片元数据 + 牌价快照，一次给全。

    为什么整册而不是分页增量
    ------------------------
    253 个产品约 200KB JSON，局域网一次拿完 < 1 秒。
    而字段级增量要算 diff、要处理乱序应用、要保证两端最终一致 ——
    在展会现场出问题时无法现场排查。整册替换是"要么全对、要么全错"，
    错了重来一次即可，心智负担最低。
    """
    dev = _auth(_bearer(authorization))
    if not dev:
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    conn = _db.connect()
    try:
        album = _db.album_summary(conn, album_id)
        rows = _db.list_prices(conn, album_id)
        imap = _db.image_map(conn, album_id)
        # 型号图与产品图分开取：一张 H4 的照片挂在型号上，不属于产品。
        # 手机端要在详情页按型号切换图片，所以必须一起下发归属关系。
        vimap = _db.variant_image_map(conn, album_id)

        products = []
        for p in rows:
            # 终价（有型号取最低型号价）与是否缺价都由 pricing 统一算过，
            # 手机端不再自己乘百分比 —— 那是「同一个产品在四处显示四个价」的来源。
            final = p["final_cents"]
            variants = p.get("variants") or []
            rule = album["rule_percent"]

            products.append({
                "id": p["id"],
                "sku": p["sku"] or "",
                "name": p["name"] or p["sku"] or "未命名产品",
                "category": p["category"] or "",
                # 语义：null=未定价，0=已定价为零。两者手机端展示完全不同
                "price_cents": final,
                "price_visible": bool(p["price_visible"]),
                "spec": p.get("spec") or {},
                "variants": [
                    {"id": v["id"],
                     "code": v["code"],
                     "name": v.get("name") or "",
                     # 型号级的 spec 三态：None = 跟随产品级，{} = 明确空表。
                     # 手机端只在选中该型号时用它覆盖产品参数，不落库。
                     "spec": v.get("spec"),
                     "price_cents": _pricing.variant_final(v, rule),
                     "price_visible": bool(v["price_visible"]),
                     "images": [
                         {"id": i["id"], "w": i["width"], "h": i["height"],
                          "bytes": i["bytes"], "sha1": i["stored"]}
                         for i in vimap.get(int(v["id"]), [])
                     ]}
                    for v in variants
                ],
                "images": [
                    {"id": i["id"], "w": i["width"], "h": i["height"],
                     "bytes": i["bytes"], "sha1": i["stored"]}
                    for i in imap.get(int(p["id"]), [])
                ],
            })

        brief = _album_brief(conn, album)
        rates = _read_rate_snapshot()
    except _db.MigrateError as e:
        status = 404 if e.code == "NO_ALBUM" else 400
        return _err(status, e.code, e.message, e.detail)
    finally:
        conn.close()

    return {"ok": True, "album": brief, "products": products,
            "rate_snapshot": rates, "generated_at": _now_iso()}


def _read_rate_snapshot() -> dict:
    """
    牌价快照。手机端离线也能算外币对比价，所以必须随包下发。

    读不到不算错误：画册本身可用，只是缺对比价。
    """
    import json
    from .paths import data_root

    p = data_root() / "fx_latest.json"
    if not p.is_file():
        return {"fetched_at": "", "field": "cash_buy", "rows": {}}
    try:
        snap = json.loads(p.read_text(encoding="utf-8"))
        rows = {}
        from .price_engine import CODE_TO_CN
        for r in snap.get("rows", []):
            for code, cn in CODE_TO_CN.items():
                if r.get("name") == cn and r.get("mid"):
                    rows[code] = r["mid"]
                    break
        return {"fetched_at": snap.get("fetched_at", ""),
                "field": "cash_buy", "rows": rows}
    except Exception as e:
        log.warning("读取牌价快照失败: %s", e)
        return {"fetched_at": "", "field": "cash_buy", "rows": {}}


@router.get("/images/{image_id}")
def image(image_id: int, size: str = Query("view", pattern="^(thumb|view)$"),
          authorization: str | None = Header(None)):
    """
    取图片。带 ETag（内容 sha1），手机端用 If-None-Match 可拿 304 省流量。

    缩略图与详情图分档：列表用 thumb（约 6KB），详情用 view（约 120KB）。
    253 个产品全用详情图要 25MB，全用缩略图只要 3MB —— 空间紧张时
    只同步 thumb 也能完成"查型号、看参数、报价格"的主流程。
    """
    dev = _auth(_bearer(authorization))
    if not dev:
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    from . import images as _images

    conn = _db.connect()
    try:
        img = _db.image_by_id(conn, image_id)
    finally:
        conn.close()
    if not img:
        return _err(404, "NO_IMAGE", "图片不存在")

    # 对外的档位名（thumb/view）与磁盘档位（t/v）是两套：前者是接口契约，
    # 后者是落盘约定。直接拿 size 去拼文件名会得到 aaa111_thumb.jpg，
    # 而磁盘上从来只有 aaa111_t.jpg —— 每个请求都会 410。
    kind = "t" if size == "thumb" else "v"
    path = _images.path_of(img["album_id"], img["stored"], kind)
    if not path.is_file():
        return _err(410, "IMAGE_FILE_MISSING", "图片记录还在，但文件已被删除",
                    str(path))

    etag = f'"{img["stored"]}-{size}"'
    return FileResponse(
        str(path),
        media_type="image/jpeg",
        headers={"ETag": etag, "Cache-Control": "private, max-age=86400"},
    )


# ==================== 手机上传图片 ====================

@router.post("/images")
async def upload_image(
    file: UploadFile = File(...),
    album_id: int = Form(...),
    product_id: int = Form(...),
    authorization: str | None = Header(None),
):
    """
    手机端传一张产品图。

    为什么单独开一个 multipart 路由而不塞进 `/actions`
    ---------------------------------------------
    `/actions` 的 body 是 JSON。图片只能 base64 进 payload，膨胀 33%，
    一批 100 条就是几十 MB —— 手机内存与 OkHttp 缓冲都吃不消。
    而且图片上传是「一条一条」的语义：传失败了该重传那一张，
    不该把同批的文字操作也拖下水。

    1:1 的约定
    ----------
    手机端已用 `SquareImage` 把图填充成正方形才发过来（见 andriod 侧注释）。
    这里不做二次填充：若原图真的不是 1:1（旧版本 APP、或别的客户端），
    也不悄悄改图，而是照原样存下并回传实际尺寸 ——
    改用户看不到的像素比报错更难排查。

    幂等
    ----
    `images.save()` 的落盘名是内容 sha1，`add_image` 用 INSERT OR IGNORE。
    所以重复上传同一张图不会产生第二条记录，只会返回已有的 image_id
    并置 `duplicate=True`。队列重试时因此天然安全。
    """
    dev = _auth(_bearer(authorization))
    if not dev:
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    from . import db as _db
    from . import images as _images

    data = await file.read()
    if not data:
        return _err(400, "EMPTY_FILE", "文件是空的")
    if len(data) > _images.MAX_BYTES:
        return _err(413, "TOO_LARGE",
                    f"单张图不能超过 {_images.MAX_BYTES // (1024 * 1024)} MB")

    fname = file.filename or "image.jpg"

    def _run() -> dict:
        conn = _db.connect()
        try:
            with _db.transaction(conn):
                _db.get_album(conn, album_id)
                row = conn.execute(
                    "SELECT album_id FROM products WHERE id = ?", (product_id,)
                ).fetchone()
                # 不能只信手机传来的 album_id：两个参数是分开传的，
                # 一旦错配（比如前端拿错了 productId），图会挂到别册的产品上。
                if row is None or int(row["album_id"]) != album_id:
                    raise _db.MigrateError(
                        "NO_PRODUCT", f"产品 {product_id} 不属于画册 {album_id}")
                try:
                    info = _images.save(album_id, fname, data)
                except _images.ImageError as e:
                    raise _db.MigrateError(e.code, str(e))
                iid = _db.add_image(
                    conn, album_id, product_id, info["filename"], info["stored"],
                    info["ext"], info["width"], info["height"], info["bytes"])
                # add_image 返回 None = 这张图已经挂在这个产品上了
                duplicate = iid is None
                if duplicate:
                    found = conn.execute(
                        "SELECT id FROM images"
                        " WHERE album_id = ? AND stored = ? AND product_id = ?",
                        (album_id, info["stored"], product_id),
                    ).fetchone()
                    iid = int(found["id"]) if found else None
                else:
                    _db.bump_revision(conn, album_id)
                return {
                    "image_id": iid,
                    "album_id": album_id,
                    "product_id": product_id,
                    "filename": info["filename"],
                    "width": info["width"],
                    "height": info["height"],
                    "bytes": info["bytes"],
                    "duplicate": duplicate,
                }
        finally:
            conn.close()

    from starlette.concurrency import run_in_threadpool
    try:
        res = await run_in_threadpool(_run)
    except _db.MigrateError as e:
        status = 404 if e.code in ("NO_PRODUCT", "NO_ALBUM") else 400
        return _err(status, e.code, e.message)

    log.info("手机上传图片 album=%s product=%s image=%s %dx%d dup=%s",
             album_id, product_id, res["image_id"], res["width"], res["height"],
             res["duplicate"])
    return {"ok": True, **res}


# ==================== 回传手机侧操作 ====================

@router.post("/actions")
def actions(body: dict, authorization: str | None = Header(None)):
    """
    批量提交手机侧操作。逐条判定、逐条返回，不做整体回滚。

    为什么逐条：一条"产品已删除"的错误不该让另外 19 条正确归位也失败。
    手机端把成功的标记完成、失败的留在队列重试，最终自然收敛。
    """
    dev = _auth(_bearer(authorization))
    if not dev:
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    items = (body or {}).get("actions") or []
    if not isinstance(items, list) or not items:
        return _err(400, "NO_ACTIONS", "没有要处理的操作")

    accepted, rejected = [], []
    conn = _db.connect()
    try:
        for it in items[:200]:      # 单次上限，防误传巨大数组把服务拖死
            lid = it.get("local_id", "")
            typ = it.get("type", "")
            payload = it.get("payload") or {}
            try:
                if typ == "claim_image":
                    iid = int(payload.get("image_id"))
                    pid = payload.get("product_id")
                    pid = int(pid) if pid is not None else None
                    res = _db.claim_image(conn, iid, pid)
                    accepted.append({"local_id": lid, "result": res})
                elif typ == "match_feedback":
                    # 纠错样本：当前 PC 端尚无独立的样本表，
                    # 先记为一条图片备注，等特征库落地后接上。
                    iid = int(payload.get("image_id"))
                    _db.claim_image(conn, iid, int(payload.get("right_product_id")))
                    accepted.append({"local_id": lid,
                                     "result": {"image_id": iid, "marked": True}})
                else:
                    rejected.append({"local_id": lid, "code": "UNKNOWN_TYPE",
                                     "message": f"不支持的操作类型 {typ}"})
            except _db.MigrateError as e:
                rejected.append({"local_id": lid, "code": e.code, "message": e.message})
            except (TypeError, ValueError) as e:
                rejected.append({"local_id": lid, "code": "BAD_PAYLOAD",
                                 "message": f"参数不合法: {e}"})
        conn.commit()
    finally:
        conn.close()

    return {"ok": True, "accepted": accepted, "rejected": rejected}


@router.get("/match/health")
def match_health(authorization: str | None = Header(None)):
    """
    识图能力探活。手机端据此决定相机按钮是"可用"还是"降级为手动浏览"。
    """
    dev = _auth(_bearer(authorization))
    if not dev:
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    return {"ok": True, "match_available": True,
            "note": "匹配在 PC 端执行，手机只需上传照片"}


# ==================== 已打包画册（离线分发） ====================
#
# 手机扫码连上后，除了实时读 bundle，还能直接把电脑上**已经打好的分享包**
# 取走：展会现场网络差、或者客户要一份文件时，zip 比 400 张图更好带走。
# 只读、带设备令牌、不在此处生成包 —— 打包仍由桌面端唯一负责。

@router.get("/albums/{album_id}/pack")
def pack_info(album_id: int, authorization: str | None = Header(None)):
    """最新分享包的元信息。手机端据此决定是否显示「接收分享包」。"""
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    conn = _db.connect()
    try:
        _db.get_album(conn, album_id)
        rec = _db.latest_pack_record(conn, album_id)
    except _db.MigrateError as e:
        return _err(404 if e.code == "NO_ALBUM" else 400, e.code, e.message)
    finally:
        conn.close()

    if not rec:
        return _err(404, "NO_PACK", "这本画册还没有打包过，请先在电脑上打包")

    p = Path(rec.get("pack_path") or "")
    if not p.is_file():
        return _err(410, "PACK_FILE_MISSING", "打包记录还在，但文件已被移动或删除",
                    str(p))

    return {"ok": True, "album_id": album_id, "filename": p.name,
            "bytes": int(rec.get("size_bytes") or p.stat().st_size),
            "revision": int(rec.get("revision") or 0),
            "created_at": rec.get("created_at") or ""}


@router.get("/albums/{album_id}/pack/file")
def pack_file(album_id: int, authorization: str | None = Header(None)):
    """
    下载分享包本体。

    用 FileResponse 而不是把字节读进内存：一本册的包可能上百 MB，
    手机端只需要一个可断点续传的文件流。文件名带画册名，方便客户在
    手机文件管理器里认出来。
    """
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    conn = _db.connect()
    try:
        _db.get_album(conn, album_id)
        rec = _db.latest_pack_record(conn, album_id)
    except _db.MigrateError as e:
        return _err(404 if e.code == "NO_ALBUM" else 400, e.code, e.message)
    finally:
        conn.close()

    if not rec:
        return _err(404, "NO_PACK", "这本画册还没有打包过，请先在电脑上打包")
    p = Path(rec.get("pack_path") or "")
    if not p.is_file():
        return _err(410, "PACK_FILE_MISSING", "打包记录还在，但文件已被移动或删除",
                    str(p))

    return FileResponse(str(p), media_type="application/zip", filename=p.name)


# ==================== 选购单 ====================
#
# 与桌面端 selection_api.py 共用 db 层，不另写一套业务规则：
# 「同一产品+型号合并数量」「单价是快照、不随调价自动改」这些语义
# 必须两边完全一致，否则同一张单在电脑和手机上看出的总价会不一样。
#
# 唯一的差异是入口：手机端只能通过设备令牌访问，且不暴露分享文件的落盘路径
# （手机不需要知道电脑的目录结构，直接拿字节）。

_NOT_FOUND_CODES = {"NO_ALBUM", "NO_SELECTION", "NO_PRODUCT", "NO_VARIANT",
                    "NO_ITEM", "NO_IMAGE"}


def _sel_err(e: _db.MigrateError) -> JSONResponse:
    return _err(404 if e.code in _NOT_FOUND_CODES else 400, e.code, e.message, e.detail)


def _clamp(value, limit: int) -> str:
    return (value or "").strip()[:limit]


@router.get("/albums/{album_id}/selections")
def selection_list(album_id: int, authorization: str | None = Header(None)):
    """本册的选购单列表，带行数与总金额（与桌面端字段一致）。"""
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    conn = _db.connect()
    try:
        _db.get_album(conn, album_id)
        rows = _db.list_selections(conn, album_id)
        return {"ok": True, "count": len(rows), "selections": rows}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.post("/selections")
def selection_create(body: dict, authorization: str | None = Header(None)):
    """新建选购单。标题留空时由服务端按「画册名 + 日期」生成，与桌面端一致。"""
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    body = body or {}
    try:
        album_id = int(body.get("album_id"))
    except (TypeError, ValueError):
        return _err(400, "BAD_PAYLOAD", "缺少 album_id")

    conn = _db.connect()
    try:
        with _db.transaction(conn):
            sid = _db.create_selection(
                conn, album_id,
                title=_clamp(body.get("title"), 120),
                customer=_clamp(body.get("customer"), 120),
                note=_clamp(body.get("note"), 2000),
            )
        return {"ok": True, **_db.selection_detail(conn, sid)}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.get("/selections/{selection_id}")
def selection_get(selection_id: int, authorization: str | None = Header(None)):
    """一张单的完整视图：明细（含图片 id 与当前价）+ 合计。"""
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    conn = _db.connect()
    try:
        return {"ok": True, **_db.selection_detail(conn, selection_id)}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.patch("/selections/{selection_id}")
def selection_update(selection_id: int, body: dict,
                     authorization: str | None = Header(None)):
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    body = body or {}
    has_any = any(k in body for k in ("title", "customer", "note"))
    if not has_any:
        return _err(400, "NOTHING_TO_UPDATE", "没有任何要修改的字段",
                    "title / customer / note 至少给一个")
    conn = _db.connect()
    try:
        with _db.transaction(conn):
            _db.update_selection(
                conn, selection_id,
                title=None if "title" not in body else _clamp(body.get("title"), 120),
                customer=None if "customer" not in body else _clamp(body.get("customer"), 120),
                note=None if "note" not in body else _clamp(body.get("note"), 2000),
            )
        return {"ok": True, **_db.selection_detail(conn, selection_id)}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.delete("/selections/{selection_id}")
def selection_delete(selection_id: int, authorization: str | None = Header(None)):
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    conn = _db.connect()
    try:
        with _db.transaction(conn):
            res = _db.delete_selection(conn, selection_id)
        return {"ok": True, **res}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.post("/selections/{selection_id}/items")
def selection_item_add(selection_id: int, body: dict,
                       authorization: str | None = Header(None)):
    """
    加一行。同一「产品 + 型号」已存在时合并数量（merged=true）。

    单价默认由服务端按**当前对外价**算 —— 手机端传上来的本地价格只用于
    界面预览，不能作为成交价写入，否则电脑端调价后两边对不上账。
    """
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    body = body or {}
    try:
        product_id = int(body.get("product_id"))
        variant_id = body.get("variant_id")
        variant_id = int(variant_id) if variant_id is not None else None
        qty = int(body.get("qty") or 1)
        unit_price = body.get("unit_price_cents")
        unit_price = int(unit_price) if unit_price is not None else None
    except (TypeError, ValueError):
        return _err(400, "BAD_PAYLOAD", "product_id / qty 必须是整数")
    if not (1 <= qty <= 1_000_000):
        return _err(400, "BAD_PAYLOAD", "数量必须在 1–1000000 之间")

    conn = _db.connect()
    try:
        with _db.transaction(conn):
            # Cross-album item picking is a Windows desktop workflow. Keep the
            # paired mobile API's previous single-album contract unchanged.
            order = _db.get_selection_row(conn, selection_id)
            product = _db.get_product(conn, product_id)
            if int(product["album_id"]) != int(order["album_id"]):
                raise _db.MigrateError(
                    "CROSS_ALBUM", "产品不属于这张选购单所在的画册", "")
            res = _db.add_selection_item(
                conn, selection_id, product_id,
                variant_id=variant_id, qty=qty,
                unit=_clamp(body.get("unit"), 8) or "套",
                unit_price_cents=unit_price,
            )
        return {"ok": True, **res, **_db.selection_detail(conn, selection_id)}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.patch("/selection-items/{item_id}")
def selection_item_update(item_id: int, body: dict,
                          authorization: str | None = Header(None)):
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    body = body or {}
    if not any(k in body for k in ("qty", "unit", "unit_price_cents")):
        return _err(400, "NOTHING_TO_UPDATE", "没有任何要修改的字段",
                    "qty / unit / unit_price_cents 至少给一个")
    qty = body.get("qty")
    unit_price = body.get("unit_price_cents")
    try:
        qty = int(qty) if qty is not None else None
        unit_price = int(unit_price) if unit_price is not None else None
    except (TypeError, ValueError):
        return _err(400, "BAD_PAYLOAD", "qty / unit_price_cents 必须是整数")
    if qty is not None and not (1 <= qty <= 1_000_000):
        return _err(400, "BAD_PAYLOAD", "数量必须在 1–1000000 之间")

    conn = _db.connect()
    try:
        with _db.transaction(conn):
            res = _db.update_selection_item(
                conn, item_id, qty=qty,
                unit=None if "unit" not in body else (_clamp(body.get("unit"), 8) or "套"),
                unit_price_cents=unit_price,
            )
        return {"ok": True, **res, **_db.selection_detail(conn, res["order_id"])}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.delete("/selection-items/{item_id}")
def selection_item_delete(item_id: int, authorization: str | None = Header(None)):
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    conn = _db.connect()
    try:
        with _db.transaction(conn):
            res = _db.delete_selection_item(conn, item_id)
        return {"ok": True, **res, **_db.selection_detail(conn, res["order_id"])}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.post("/selections/{selection_id}/sync-prices")
def selection_sync_prices(selection_id: int, authorization: str | None = Header(None)):
    """
    把变过价的明细刷成当前价。与桌面端一样是**手动**动作：
    自动改会让上周发出去的单子和现在打开的不一样，正是快照要防的事。
    """
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")
    conn = _db.connect()
    try:
        with _db.transaction(conn):
            changed = _db.sync_selection_prices(conn, selection_id)
        return {"ok": True, "changed": changed,
                **_db.selection_detail(conn, selection_id)}
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()


@router.get("/selections/{selection_id}/share")
def selection_share_file(selection_id: int,
                         authorization: str | None = Header(None)):
    """
    生成并返回可发给客户的单文件 HTML（与桌面端「分享给客户」同一套模板）。

    手机端拿到的是一份自包含 HTML：图片内联、离线可看，
    可以直接转微信或用系统分享发给客户。
    """
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    from . import quote as _quote
    conn = _db.connect()
    try:
        res = _quote.build(conn, selection_id)
    except _db.MigrateError as e:
        return _sel_err(e)
    except _quote.QuoteError as e:
        return _err(500, e.code, e.message)
    except OSError as e:
        return _err(500, "WRITE_FAILED", "无法写入分享文件", str(e))
    finally:
        conn.close()

    return FileResponse(res["path"], media_type="text/html; charset=utf-8",
                        filename=res["filename"])


@router.get("/selections/{selection_id}/card")
def selection_card_image(selection_id: int, theme: str = Query("light"),
                         authorization: str | None = Header(None)):
    """
    报价单长图（PNG）。手机端存进相册后可以直接发微信。

    为什么由电脑画、手机只负责下载
    ----------------------------
    长图里的每一个数字、每一处折行、LOGO 的位置，都是桌面端 PIL 渲染出来的；
    手机端另画一遍必然出现「同一张单两个样子」—— 而客户同时收到电脑发的图
    和手机发的图时，第一反应是问哪个价是真的。所以手机端只要拿到同一张 PNG。

    主题参数只接受 light / dark，非法值按 light 处理：
    这里不做 400 —— 一张图选错主题是小事，报错让销售在客户面前卡住是大事。
    """
    if not _auth(_bearer(authorization)):
        return _err(401, "UNAUTHORIZED", "设备未配对或令牌已失效，请重新扫码")

    from . import card as _card

    conn = _db.connect()
    try:
        data = _db.selection_detail(conn, selection_id)
    except _db.MigrateError as e:
        return _sel_err(e)
    finally:
        conn.close()

    th = theme if theme in ("light", "dark") else "light"
    img = _card.render_selection_card(data, theme=th, show_profile=True)

    buf = io.BytesIO()
    # optimize=True：大片纯色的报价单能省 20–30% 体积，
    # 手机流量和微信图片压缩都吃这个红利。
    img.save(buf, "PNG", optimize=True)
    blob = buf.getvalue()

    # 文件名给一个 ASCII 兜底 + UTF-8 原名：安卓端自己会另存，
    # 但用浏览器/第三方工具下载时 filename* 才是显示得出来的那个。
    no = _db.selection_no(selection_id)
    ascii_name = f"quote_{no or selection_id}_{th}.png"
    utf8_name = f"报价单_{no or selection_id}_{th}.png"
    return Response(
        content=blob,
        media_type="image/png",
        headers={
            # 报价单会随价格变，缓存一张旧的发出去就是错价
            "Cache-Control": "no-store",
            "Content-Disposition":
                f"attachment; filename=\"{ascii_name}\"; "
                f"filename*=UTF-8''{urllib.parse.quote(utf8_name)}",
            "X-Quote-No": no,
            "X-Image-Width": str(img.width),
            "X-Image-Height": str(img.height),
        },
    )


def _bearer(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()
    if v.lower().startswith("bearer "):
        return v[7:].strip()
    return v
