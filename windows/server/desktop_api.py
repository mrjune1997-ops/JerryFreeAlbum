"""桌面端专用接口：只有 EXE 内嵌外壳才会用到。

与 fx_api.py 分开的原因：这些接口依赖「我在一个原生窗口里运行」这个事实
（能弹保存框、能退出进程），单独放一处，将来若把这套服务搬到公网，
直接不挂载这个 router 即可，不必在业务代码里到处判断运行环境。
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from .paths import app_root, data_root, frontend_index, is_frozen
from .version import __version__ as APP_VERSION

log = logging.getLogger("free_album.desktop.api")

router = APIRouter()

APP_NAME = "Jerry Free Album"


# ============================ 界面 ============================

@router.get("/app", response_class=HTMLResponse)
def desktop_index():
    """
    桌面版主界面。

    不走 StaticFiles 挂载整个目录：`prototype/` 里有 _check_*.py 之类的
    一次性脚本，挂上去等于把源码目录暴露给页面。这里只放行一个文件。

    按字节返回而不是 read_text：370 KB 的页面每次请求都解码成 str、
    再被 Response 编码回字节，纯属白搬一趟。no-store 保证升级 EXE 后
    不会拿 WebView 缓存里的旧页面来跑新服务。
    """
    p = frontend_index()
    if not p.is_file():
        return HTMLResponse(
            "<h1>界面文件缺失</h1><p>未找到 prototype/index.html。"
            "请把它与程序放在同一目录后重启。</p>",
            status_code=500,
        )
    try:
        body = p.read_bytes()
    except OSError as e:
        log.warning("读取界面文件失败: %s", e)
        return HTMLResponse(f"<h1>界面文件无法读取</h1><p>{e}</p>", status_code=500)
    return Response(
        content=body,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store, must-revalidate"},
    )


# 界面用到的外部脚本。白名单一个个列，不做目录挂载 ——
# prototype/ 里还有一堆一次性检查脚本，挂上去等于把源码暴露给页面。
_UI_ASSETS = {
    "customers.js": "application/javascript; charset=utf-8",
    "customers.css": "text/css; charset=utf-8",
    "pi141.js": "application/javascript; charset=utf-8",
    "feedback.js": "application/javascript; charset=utf-8",
    "features140.js": "application/javascript; charset=utf-8",
    "features140.css": "text/css; charset=utf-8",
    "comparison.js": "application/javascript; charset=utf-8",
    "comparison.css": "text/css; charset=utf-8",
    "i18n.js": "application/javascript; charset=utf-8",
    "i18n-runtime.js": "application/javascript; charset=utf-8",
}


def _ui_asset(name: str) -> FileResponse | HTMLResponse:
    p = frontend_index().parent / name
    if not p.is_file():
        # 缺文件要让页面立刻报错，而不是静默地「界面全是中文」——
        # 后者会被当成「翻译没做」，前者一眼就知道是部署漏了文件。
        return HTMLResponse(f"/* 缺少 {name} */", status_code=404,
                            media_type="application/javascript")
    return FileResponse(
        str(p),
        media_type=_UI_ASSETS[name],
        # 不缓存：升级 EXE 后旧语言包留在 WebView 缓存里，
        # 表现是「换了版本，界面还是老的译法」，极难自查。
        headers={"Cache-Control": "no-store, must-revalidate"},
    )


@router.get("/i18n.js")
def ui_i18n():
    return _ui_asset("i18n.js")


@router.get("/pi141.js")
def ui_pi141():
    return _ui_asset("pi141.js")


@router.get("/feedback.js")
def feedback_js():
    return _ui_asset("feedback.js")


@router.get("/customers.js")
def ui_customers():
    return _ui_asset("customers.js")


@router.get("/customers.css")
def ui_customers_css():
    return _ui_asset("customers.css")


@router.get("/features140.js")
def ui_features():
    return _ui_asset("features140.js")


@router.get("/features140.css")
def ui_features_css():
    return _ui_asset("features140.css")


@router.get("/comparison.js")
def ui_comparison():
    return _ui_asset("comparison.js")


@router.get("/comparison.css")
def ui_comparison_css():
    return _ui_asset("comparison.css")


@router.get("/i18n-runtime.js")
def ui_i18n_runtime():
    return _ui_asset("i18n-runtime.js")


# ============================ 健康检查 ============================

@router.get("/api/health")
def health():
    """
    外壳启动时轮询这个接口判断「服务真的能用了」。

    不只回 ok：把数据目录、版本、是否冻结一并带上，
    用户反馈问题时截图这一个接口就能定位大半情况。
    """
    root = data_root()
    try:
        usage = shutil.disk_usage(root)
        free_mb = round(usage.free / 1048576)
    except OSError:
        free_mb = -1
    return {
        "ok": True,
        "service": "free-album-desktop",
        "version": APP_VERSION,
        "frozen": is_frozen(),
        "data_dir": str(root),
        "data_writable": _writable(root),
        "free_mb": free_mb,
        "python": sys.version.split()[0],
    }


# 可写探测要真写一次文件（os.access 在 Windows 上会被 ACL 骗过去），
# 而外壳启动时每 250ms 就打一次健康检查，手机端也会轮询 ——
# 每次都写盘既慢又毫无必要。结果缓存几秒，磁盘真出问题时仍然会很快反映出来。
_WRITABLE_TTL = 5.0
_writable_cache: dict[str, tuple[float, bool]] = {}


def _writable(p: Path) -> bool:
    key = str(p)
    hit = _writable_cache.get(key)
    now = time.monotonic()
    if hit is not None and now - hit[0] < _WRITABLE_TTL:
        return hit[1]
    try:
        probe = p / ".health_probe"
        probe.write_bytes(b"1")
        probe.unlink()
        ok = True
    except OSError:
        ok = False
    _writable_cache[key] = (now, ok)
    return ok


# ============================ 桌面动作 ============================

@router.post("/api/desktop/reveal")
def reveal_folder(body: dict | None = None):
    """
    在资源管理器里打开数据目录 / 打包产物目录 / 选购单导出目录 / 分享图目录。

    桌面软件里「文件在哪」是高频疑问，尤其打包完成或导出报价单之后，
    用户要去找 zip 或 html。只允许打开这几个固定目录，不接受任意路径，
    避免变成任意目录遍历的入口。

    path 参数（可选）只用来「选中某个文件」，而且必须落在上面这几个
    已授权的目录里 —— 否则它就是一条能打开任意路径的口子。
    需求「生成长图后直接弹出图片存储位置」需要这个能力：
    只打开目录，用户还得在几十个文件里找那一张。
    """
    body = body or {}
    target = body.get("target", "data")
    root = data_root()
    sub = {"packs": root / "packs", "selections": root / "selections",
           "cards": root / "cards"}.get(target)
    path = sub if sub is not None else root
    if not path.is_dir():
        return JSONResponse(status_code=404, content={
            "ok": False, "error": {"code": "NO_DIR", "message": "目录不存在", "detail": str(path)}})
    if os.name != "nt":
        return JSONResponse(status_code=400, content={
            "ok": False, "error": {"code": "UNSUPPORTED", "message": "仅支持 Windows", "detail": ""}})

    # 要选中的文件：必须真实存在，且 resolve 之后仍在授权目录内。
    # 不校验的话 `/cards/../../..` 之类可以直接把资源管理器开到 C:\。
    pick = (body.get("path") or "").strip()
    sel: Path | None = None
    if pick:
        try:
            cand = Path(pick).resolve()
            if cand.is_file() and path.resolve() in cand.parents:
                sel = cand
        except OSError:
            sel = None

    try:
        if sel is not None:
            # /select, 后跟逗号是 explorer 的语法要求，且路径必须整体加引号，
            # 否则带空格的目录会被拆成两个参数。
            subprocess.Popen(["explorer", "/select,", str(sel)])
        else:
            subprocess.Popen(["explorer", str(path)])
        return {"ok": True, "path": str(sel or path), "selected": sel is not None}
    except OSError as e:
        log.warning("打开目录失败: %s", e)
        return JSONResponse(status_code=500, content={
            "ok": False, "error": {"code": "OPEN_FAILED", "message": "无法打开目录", "detail": str(e)}})


@router.post("/api/desktop/quit")
def quit_app():
    """
    由界面上的「退出」调用。

    不能直接 os._exit：SQLite 的 WAL 还没 checkpoint，图片可能写到一半。
    这里只置关闭标志，交给外壳的 closing 钩子按正常顺序收尾。
    """
    log.info("界面请求退出")
    try:
        import webview
        for w in list(getattr(webview, "windows", [])):
            try:
                w.destroy()
            except Exception:
                pass
        return {"ok": True}
    except Exception as e:
        log.warning("退出请求处理失败: %s", e)
        return JSONResponse(status_code=500, content={
            "ok": False, "error": {"code": "QUIT_FAILED", "message": "退出失败", "detail": str(e)}})


@router.get("/api/desktop/pack-file/{album_id}")
def pack_file(album_id: int):
    """
    直接取最新包文件（给外壳的「另存为」用）。

    与 /api/albums/{id}/pack/download 的区别：那个走浏览器下载语义，
    这个返回文件本身并带 Content-Length，便于外壳弹原生保存框。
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
            "code": "NO_PACK", "message": "这本画册还没有打包过", "detail": ""}})

    p = Path(row["pack_path"] or "")
    if not p.is_file():
        return JSONResponse(status_code=410, content={"ok": False, "error": {
            "code": "PACK_FILE_MISSING",
            "message": "打包记录还在，但文件已被移动或删除",
            "detail": str(p)}})

    return FileResponse(str(p), media_type="application/zip", filename=p.name)


@router.get("/api/desktop/info")
def info():
    """设置/关于面板用的只读信息。"""
    from . import db
    from .catalogue_transfer import setting, AUTHOR, DATA_SCHEMA_VERSION
    import json
    from .paths import resource_root
    conn = db.connect()
    try:
        count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        imported = setting(conn, "lastImportTime")
    finally:
        conn.close()
    return {
        "ok": True,
        "app": APP_NAME,
        "version": APP_VERSION,
        "frozen": is_frozen(),
        "app_root": str(app_root()),
        "data_dir": str(data_root()),
        "schemaVersion": DATA_SCHEMA_VERSION,
        "databaseSchemaVersion": db.SCHEMA_VERSION,
        "productCount": count,
        "lastImportTime": imported,
        "buildDate": (json.loads((resource_root() / "server/build_info.json").read_text(encoding="utf-8-sig"))["buildDate"]
                      if (resource_root() / "server/build_info.json").is_file() else "开发环境"),
        "author": AUTHOR,
    }


# ============================ 手机同步 ============================
#
# 这一组只从本机调用（主服务绑 127.0.0.1，天然满足）。
# 真正的局域网监听由 sync_server 另起一个端口承担，
# 见 server/sync_server.py 里关于「主服务向内、同步服务向外」的说明。

_sync = None


def _sync_server():
    """惰性创建：没点过「开启同步」的会话里不该出现任何监听对象。"""
    global _sync
    if _sync is None:
        from .sync_server import SyncServer
        _sync = SyncServer()
    return _sync


@router.get("/api/desktop/sync")
def sync_state():
    """同步服务当前是否在跑、地址是什么、已连几台设备。"""
    st = _sync_server().state()
    try:
        from .mobile_api import _pair_sessions, PAIR_TTL_SECONDS
        import time as _t
        now = _t.time()
        st["pair_pending"] = sum(
            1 for v in _pair_sessions.values()
            if not v["used"] and now - v["created"] < PAIR_TTL_SECONDS
        )
    except Exception:
        st["pair_pending"] = 0
    return st


@router.post("/api/desktop/sync/start")
def sync_start():
    """开启局域网同步。返回地址与二维码，界面直接渲染。"""
    srv = _sync_server()
    st = srv.start()
    if not st["running"]:
        return JSONResponse(status_code=500, content={
            "ok": False,
            "error": {"code": "START_FAILED",
                      "message": "同步服务启动失败",
                      "detail": st.get("error", "")}})
    return _with_pairing(st)


@router.post("/api/desktop/sync/stop")
def sync_stop():
    """关闭同步。已在配对的手机也会断（服务没了），符合直觉。"""
    return _sync_server().stop()


@router.post("/api/desktop/sync/qr")
def sync_qr():
    """
    生成一张新二维码。每次调用都换新配对码 —— 二维码贴在屏幕上被拍照
    也没关系，10 分钟或扫一次就作废。

    未安装 segno 时 qr 为空串，界面退化为显示 8 位配对码供手动输入，
    功能不因此消失。
    """
    st = _sync_server().state()
    if not st["running"]:
        return JSONResponse(status_code=400, content={
            "ok": False, "error": {"code": "NOT_RUNNING",
                                   "message": "请先开启同步服务", "detail": ""}})
    return _with_pairing(st)


def _with_pairing(st: dict) -> dict:
    """把地址、配对码、二维码打包成一份，前端一次拿全。"""
    import json as _json

    from . import mobile_api
    from .sync_server import pair_payload, qr_svg

    opened = mobile_api.session_open()
    token = opened["pair_token"]

    payload = pair_payload(token, st["port"])
    text = _json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    return {
        "ok": True,
        "running": True,
        "host": st["host"],
        "port": st["port"],
        "url": st["url"],
        "pair_token": token,
        "expires_at": opened["expires_at"],
        "ttl_seconds": opened["ttl_seconds"],
        "payload": text,
        "qr_svg": qr_svg(text),
    }


# ============================ 防火墙 ============================
#
# 「手机连不上」十次有九次是防火墙，而不是代码问题：
# 同步服务首次绑 0.0.0.0 时 Windows 会弹一次询问框，
# 用户点「取消」就会生成一条**阻止**规则，而且此后不再提示 ——
# 表现成「明明开着却连不上」，还查不出原因。
#
# 这里提供一个一键放行：弹 UAC，用管理员权限加规则。
# 不加也行（用户可以自己去防火墙里勾），但把这个坑填平更省事。

# 同步服务可能落在 8899..8918 之间，规则要覆盖整段，
# 否则端口顺延后又要重新放行一次。
SYNC_PORT_RANGE = "8899-8918"


@router.post("/api/desktop/sync/firewall")
def sync_firewall():
    """以管理员权限添加/更新防火墙放行规则。会弹 UAC 确认框。"""
    if os.name != "nt":
        return JSONResponse(status_code=400, content={
            "ok": False, "error": {"code": "UNSUPPORTED",
                                   "message": "仅支持 Windows", "detail": ""}})

    exe = sys.executable
    if not is_frozen():
        # 开发态下 sys.executable 是 python.exe，放行它没有意义
        return JSONResponse(status_code=400, content={
            "ok": False, "error": {
                "code": "DEV_MODE",
                "message": "开发模式下不修改防火墙",
                "detail": "请直接运行打包后的 EXE 再点此按钮"}})

    # 规则名固定，重复点击只会覆盖不会堆一堆
    rule = "Jerry Free Album 手机同步"
    # netsh 的参数顺序有讲究：先 delete 再 add，避免同名规则堆积。
    # 用 ; 串联；失败不影响后续（delete 在没有旧规则时会报错，属正常）。
    script = (
        f'netsh advfirewall firewall delete rule name="{rule}" >nul 2>&1 & '
        f'netsh advfirewall firewall add rule name="{rule}" '
        f'dir=in action=allow program="{exe}" '
        f'enable=yes profile=private protocol=TCP '
        f'localport={SYNC_PORT_RANGE}'
    )

    try:
        import ctypes

        # ShellExecuteW + "runas" 是触发 UAC 的标准姿势。
        # 返回值 > 32 表示成功启动；5 表示用户拒绝（ERROR_ACCESS_DENIED）。
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "cmd.exe", f'/c {script}', None, 0)
        if rc <= 32:
            return JSONResponse(status_code=403, content={
                "ok": False, "error": {
                    "code": "UAC_DENIED",
                    "message": "未获得管理员权限，防火墙规则未修改",
                    "detail": f"ShellExecute 返回 {rc}"}})
        log.info("已请求提权修改防火墙规则（端口 %s）", SYNC_PORT_RANGE)
        return {"ok": True, "rule": rule, "ports": SYNC_PORT_RANGE,
                "note": "若弹出 UAC 请点「是」。规则对专用网络生效。"}
    except Exception as e:
        log.warning("修改防火墙失败: %s", e)
        return JSONResponse(status_code=500, content={
            "ok": False, "error": {"code": "FIREWALL_FAILED",
                                   "message": "修改防火墙失败", "detail": str(e)}})
