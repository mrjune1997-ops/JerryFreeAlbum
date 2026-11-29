"""局域网同步服务：手机上「连电脑」的那一半。

为什么不在主服务上直接绑 0.0.0.0
--------------------------------
主服务监听 127.0.0.1，承载的是「自己给自己用」的全部接口（改价、删产品、
打包）。把它摊到局域网，等于把整本画册的写权限交给同 WiFi 的所有人，
而手机端根本不需要那些接口。

所以另起一个端口，只挂 /api/mobile/*，随用随开、关软件即关。
图纸上就一句话：主服务向内，同步服务向外。

端口策略
--------
独立 uvicorn 实例，同一份 app 对象但只 include mobile_router 的极简 app。
手机关掉页面就断，不影响主界面 —— 也避免主服务被外部流量拖慢。
"""

from __future__ import annotations

import logging
import socket
import threading
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import mobile_api

log = logging.getLogger("free_album.sync")

# 同步服务默认端口。选 8899 是因为它不在常见占用列表里，
# 且与主服务（8710 起）留出距离，避免端口探测互相干扰。
SYNC_PORT = 8899
PORT_SCAN = 20


def lan_ip() -> str:
    """
    本机在局域网里的 IP。

    不查网卡列表：那种做法要区分「已连接但没网线的以太网卡」、
    虚拟机虚拟网卡、VPN 网卡，Windows 上尤其容易挑错。
    这里用 UDP「连一下」8.8.8.8 —— 不真的发包，只是让内核选出
    默认路由对应的源地址，正是手机能访问到的那个。
    失败则退回 127.0.0.1（此时二维码扫了也没用，但至少不崩）。
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(0.4)
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def build_app() -> FastAPI:
    """
    同步服务专用 app：只有手机端接口，加一个根路径的落地页。

    故意不 include 桌面接口和业务接口 —— 少挂一个 router 就少一处
    需要论证「外部访问它会不会出事」的地方。
    """
    app = FastAPI(
        title="Jerry Free Album · 手机同步",
        docs_url=None,          # 不暴露 /docs：外部能打开交互文档没有好处
        redoc_url=None,
        openapi_url=None,
    )
    app.include_router(mobile_api.router)
    from .mobile_bridge import router as mobile_bridge_router
    app.include_router(mobile_bridge_router)

    @app.get("/")
    def landing():
        return JSONResponse({
            "ok": True,
            "service": "free-album-sync",
            "version": mobile_api.SERVER_VERSION,
            "hint": "请用手机 APP 扫描电脑上的二维码连接",
        })

    @app.get("/ping")
    def ping():
        """手机端首次连接时先打这个：不验证令牌，只确认「这里确实是画册服务」。"""
        return {"ok": True, "service": "free-album-sync",
                "version": mobile_api.SERVER_VERSION}

    return app


def pick_port(preferred: int = SYNC_PORT, limit: int = PORT_SCAN) -> int:
    """
    找一个能绑的端口。

    Windows 上必须用 SO_EXCLUSIVEADDRUSE：默认的 SO_REUSEADDR 语义
    允许两个进程绑同一端口，探测认为「空着」但 uvicorn 真绑时 10048。
    """
    import os

    for p in range(preferred, preferred + limit):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if os.name == "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("0.0.0.0", p))
                return p
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]


class SyncServer:
    """
    可反复启停的同步服务。

    生命周期绑在用户点击「开启/关闭同步」上，不做自动启动：
    谁也不想打开画册软件就无声无息地在局域网开了个监听端口。
    """

    def __init__(self):
        self._thread: threading.Thread | None = None
        self._server = None
        self.port: int = 0
        self.error: str = ""
        self.started_at: float = 0.0

    # ---------------------------------------------------------------- 状态
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self.error)

    def state(self) -> dict:
        ip = lan_ip()
        return {
            "ok": True,
            "running": self.running,
            "host": ip,
            "port": self.port if self.running else 0,
            "url": f"http://{ip}:{self.port}" if self.running else "",
            "version": mobile_api.SERVER_VERSION,
            "uptime": int(time.time() - self.started_at) if self.running else 0,
            "error": self.error,
        }

    # ---------------------------------------------------------------- 启停
    def start(self) -> dict:
        if self.running:
            return self.state()
        self.error = ""
        port = pick_port()
        app = build_app()

        def run():
            import uvicorn
            try:
                config = uvicorn.Config(
                    app,
                    host="0.0.0.0",     # 对外：手机要能连
                    port=port,
                    log_level="warning",
                    access_log=False,
                    log_config=None,
                )
                self._server = uvicorn.Server(config)
                # 子线程里不能装信号处理，否则 ValueError
                self._server.install_signal_handlers = lambda: None
                self._server.run()
            except BaseException as e:      # 端口被抢、环境异常都不能弄崩主进程
                self.error = f"{type(e).__name__}: {e}"
                log.error("同步服务退出: %s", self.error)

        t = threading.Thread(target=run, name="sync-uvicorn", daemon=True)
        t.start()

        # 等服务真的能应答再返回，否则前端立刻轮询会看到 running=False。
        # 探 127.0.0.1 而不是 LAN IP：本机回环一定通，
        # 而 LAN IP 在某些网络策略下（防火墙只放行特定程序）会连自己都连不上，
        # 那属于「手机可能连不上」，不能据此判定服务没起来。
        deadline = time.time() + 8
        while time.time() < deadline:
            if self.error:
                break
            if _responds("127.0.0.1", port):
                self._thread = t
                self.port = port
                self.started_at = time.time()
                log.info("同步服务已开启 http://%s:%s", lan_ip(), port)
                return self.state()
            time.sleep(0.1)

        self.error = self.error or "同步服务启动超时"
        log.error("同步服务启动失败: %s", self.error)
        return self.state()

    def stop(self) -> dict:
        if self._server is not None:
            try:
                self._server.should_exit = True
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=4)
        self._thread = None
        self._server = None
        self.port = 0
        self.started_at = 0.0
        log.info("同步服务已关闭")
        return self.state()


def _responds(host: str, port: int, timeout: float = 0.5) -> bool:
    """探 /ping。比「端口能连上」准 —— 端口可能是别的程序占的。"""
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/ping",
                                    timeout=timeout) as r:
            if r.status != 200:
                return False
            return json.loads(r.read().decode("utf-8")).get("service") == "free-album-sync"
    except Exception:
        return False


# ============================ 二维码 ============================

def pair_payload(token: str, port: int = 0) -> dict:
    """
    二维码里的内容。用 JSON 而不是 URL：

    URL 方案要在手机上注册 scheme（jerryalbum://pair?...），
    安卓上不同厂商对自定义 scheme 的拦截策略不一，微信扫码还会拦。
    JSON 让 APP 自己解析，扫码器只负责把文字交过来，最稳。
    v 留给将来改协议用。
    """
    return {"v": 1, "h": lan_ip(), "p": int(port or 0), "t": token,
            "n": hostname()}


def hostname() -> str:
    """电脑名，手机端显示「已连接 潘俊杰的电脑」，比一串 IP 好认。"""
    try:
        return socket.gethostname()[:32] or "电脑"
    except Exception:
        return "电脑"


def qr_svg(data: str, scale: int = 4) -> str:
    """
    把二维码渲染成内联 SVG。

    用 segno 而不是 qrcode：纯 Python、零依赖、直接出 SVG。
    qrcode 要拖 Pillow 才能出图，打包体积白白多几 MB。

    未安装时返回空串，前端会退化成「显示配对码文本」——
    功能仍可用，只是要手输。不让一个可选依赖决定功能存在与否。
    """
    try:
        import segno
    except ImportError:
        log.warning("未安装 segno，二维码降级为文本配对码")
        return ""
    try:
        q = segno.make(data, error="m")
        # svg_inline 内部已经把 XML 声明去掉了，再传 xmldecl 会撞成
        # "got multiple values for keyword argument" —— 所以这里只给样式参数。
        return q.svg_inline(scale=scale, dark="#111", light="#ffffff", border=4)
    except Exception as e:
        log.warning("生成二维码失败: %s", e)
        return ""


def qr_data_uri(data: str, scale: int = 6) -> str:
    """PNG data URI，给需要 <img> 的场景。"""
    try:
        import segno
        return segno.make(data, error="m").png_data_uri(scale=scale, border=4)
    except Exception:
        return ""
