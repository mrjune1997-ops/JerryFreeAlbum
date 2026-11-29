"""桌面版入口：内置 HTTP 服务 + 内嵌 WebView 窗口。

为什么不是「起个服务再让用户拿浏览器打开」
------------------------------------------
那是网页，不是桌面软件：地址栏、标签页、书签栏都在，用户会误以为要装浏览器；
关掉浏览器进程后服务还挂在后台；双击图标后的第一反应是「怎么跳浏览器了」。

这里把三件事收进一个进程：
  1. uvicorn 在子线程里跑（端口自动挑，冲突就换）；
  2. pywebview 用系统自带的 Edge WebView2 开一个原生窗口；
  3. 窗口关闭 → 置 server.should_exit → 线程收敛 → 进程退出，不留残余。

启动顺序有意如此：先开窗口显示「正在启动」，再起服务、等健康检查通过，
最后把窗口导航到界面。这样即使服务起得慢，用户看到的是进度而不是白屏。
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

# 允许 `python desktop/app_main.py` 直接跑（开发调试用），
# 也允许 PyInstaller 以它作为入口。
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server.paths import (  # noqa: E402  (必须在 sys.path 调整之后)
    ENV_DATA, ENV_PORT, data_root, logs_dir, app_root,
)
from server.version import __version__  # noqa: E402

APP_TITLE = "Jerry Free Album"
APP_VERSION = __version__
PREFERRED_PORT = 8710
PORT_SCAN_LIMIT = 40          # 8710 被占就从 8711 往上找，最多找 40 个
STARTUP_TIMEOUT = 45.0        # 秒。冷启动 + 首次建库 + 杀软扫描都要时间
SINGLE_INSTANCE_KEY = "JerryFreeAlbum.Desktop.SingleInstance"

log = logging.getLogger("free_album.desktop")


# ============================ 日志 ============================

def setup_logging() -> Path:
    """
    日志落到 <数据目录>/logs/desktop.log，按 2MB 滚动保留 3 份。

    桌面软件出问题时用户只会说「打不开」，没有日志就只能猜。
    同时挂一个 excepthook：未捕获异常写日志 + 弹窗给出日志路径，
    而不是让进程静默消失。
    """
    d = logs_dir()
    path = d / "desktop.log"

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
        fh = logging.handlers.RotatingFileHandler(
            str(path), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        fh.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        root.addHandler(fh)

    # 冻结态没有控制台，sys.stderr 可能是 None，StreamHandler 会直接抛错
    if sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter("%(levelname)-7s %(message)s"))
        root.addHandler(sh)

    def _hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        log.error("未捕获异常:\n%s", text)
        try:
            from desktop.dialogs import show_error
            show_error(
                f"{APP_TITLE} 遇到问题",
                "程序遇到未处理的错误，已记录到日志。\n\n"
                f"日志：{path}\n\n{exc_type.__name__}: {exc}",
            )
        except Exception:
            pass

    sys.excepthook = _hook
    # 子线程里的异常默认只打到 stderr（冻结态等于丢弃），一并收进日志
    threading.excepthook = lambda a: log.error(
        "线程 %s 未捕获异常:\n%s", getattr(a.thread, "name", "?"),
        "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))

    log.info("=" * 60)
    log.info("%s v%s 启动 · frozen=%s", APP_TITLE, APP_VERSION, getattr(sys, "frozen", False))
    log.info("数据目录: %s", data_root())
    return path


# ============================ 单实例 ============================

_mutex_handle = None


def acquire_single_instance() -> bool:
    """
    具名互斥体。第二次双击图标时直接提示并退出，
    否则两个实例会各自建库、各自写 WAL，最后图片目录互相覆盖。
    """
    global _mutex_handle
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        handle = kernel32.CreateMutexW(None, True, SINGLE_INSTANCE_KEY)
        err = ctypes.get_last_error()
        if not handle:
            log.warning("创建互斥体失败 (err=%s)，跳过单实例检查", err)
            return True
        if err == 183:            # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _mutex_handle = (kernel32, handle)
        return True
    except Exception as e:        # 非 Windows / 权限受限：不阻塞启动
        log.warning("单实例检查异常，已跳过: %s", e)
        return True


def release_single_instance() -> None:
    if not _mutex_handle:
        return
    kernel32, handle = _mutex_handle
    try:
        kernel32.ReleaseMutex(handle)
        kernel32.CloseHandle(handle)
    except Exception:
        pass


# ============================ 端口 ============================

def pick_port(preferred: int = PREFERRED_PORT) -> int:
    """
    先试偏好端口，被占就顺延。

    端口被占是常态（上一次没退干净、别的软件抢了 8710），
    直接报「端口占用」对用户毫无意义 —— 他并不知道该改什么。

    注意 Windows 的坑：SO_REUSEADDR 在这里不是「快速重用 TIME_WAIT」，
    而是允许两个进程绑同一端口（后绑的能绑上，前者收不到包）。
    用它做探测会得到「探测通过、真绑定时 10048 失败」的假阳性。
    所以 Windows 上不设该选项，让 bind 的结果就是真实占用情况。
    """
    env = os.environ.get(ENV_PORT, "").strip()
    if env.isdigit():
        preferred = int(env)

    for p in range(preferred, preferred + PORT_SCAN_LIMIT):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if os.name == "nt":
                # 显式独占，确保探测结果与后续 uvicorn 的真实绑定一致
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    # 全被占：交给系统随机分配
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ============================ 服务 ============================

class ServerThread(threading.Thread):
    """
    在后台线程里跑 uvicorn，并保留 Server 句柄以便优雅停止。

    带端口重试：pick_port 探测与 uvicorn 真正 bind 之间有个毫秒级窗口，
    别的进程可能正好抢走。这类失败只表现为 "error while attempting to bind"
    然后整个进程退出，用户看到的是启动失败。重试两次基本不会再有。
    """

    def __init__(self, port: int):
        super().__init__(name="uvicorn", daemon=True)
        self.port = port
        self.server = None
        self.error: BaseException | None = None
        self._ready = threading.Event()

    def run(self) -> None:
        import uvicorn
        from server.fx_api import app

        attempts = 3
        for i in range(attempts):
            try:
                config = uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=self.port,
                    log_level="warning",
                    access_log=False,
                    # 冻结态下不能用 reload/workers，也不能让 uvicorn 接管日志
                    log_config=None,
                )
                self.server = uvicorn.Server(config)
                # 关掉 uvicorn 自己的信号处理：主线程要留给 GUI 事件循环
                self.server.install_signal_handlers = lambda: None
                log.info("HTTP 服务启动于 127.0.0.1:%s（第 %d 次尝试）", self.port, i + 1)
                self.server.run()
                log.info("HTTP 服务已停止")
                return          # 正常退出（should_exit），不再重试
            except BaseException as e:
                msg = str(e)
                bind_conflict = "10048" in msg or "address already in use" in msg.lower()
                if bind_conflict and i < attempts - 1:
                    new_port = pick_port(self.port + 1)
                    log.warning("端口 %s 被抢占，改用 %s 重试", self.port, new_port)
                    self.port = new_port
                    continue
                self.error = e
                log.error("HTTP 服务异常退出: %s\n%s", e, traceback.format_exc())
                return
            finally:
                self._ready.set()

    def wait_health(self, timeout: float = STARTUP_TIMEOUT) -> bool:
        """轮询 /api/health 直到通过。健康检查比「端口通了」更可靠。"""
        import urllib.request

        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.error is not None:
                return False
            # 每轮重取端口：启动期间可能因端口冲突换过一次
            url = f"http://127.0.0.1:{self.port}/api/health"
            try:
                with urllib.request.urlopen(url, timeout=1.5) as r:
                    if r.status == 200:
                        body = json.loads(r.read().decode("utf-8"))
                        if body.get("ok"):
                            log.info("健康检查通过 · 端口 %s", self.port)
                            return True
            except Exception:
                pass
            time.sleep(0.25)
        log.error("健康检查超时 (%ss)", timeout)
        return False

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
        if self.is_alive():
            self.join(timeout=6)
            if self.is_alive():
                log.warning("HTTP 线程未在 6 秒内退出，忽略并继续关闭")


# ============================ 窗口状态 ============================

STATE_FILE = "ui_state.json"
DEFAULT_GEOMETRY = {"width": 1440, "height": 900, "x": None, "y": None, "maximized": False}
MIN_SIZE = (1024, 700)


def _virtual_screen() -> tuple[int, int, int, int] | None:
    """
    整个虚拟桌面（含所有显示器）的 (left, top, width, height)。

    用 GetSystemMetrics 而不是 pywebview 的屏幕接口：这一步要在创建窗口
    之前完成，而那时还没有任何窗口对象可用。失败返回 None，调用方退回默认几何。
    """
    if os.name != "nt":
        return None
    try:
        import ctypes

        u = ctypes.windll.user32
        # 76/77 = 虚拟屏原点，78/79 = 虚拟屏尺寸
        return (u.GetSystemMetrics(76), u.GetSystemMetrics(77),
                u.GetSystemMetrics(78), u.GetSystemMetrics(79))
    except Exception:
        return None


def _sane_geometry(g: dict) -> dict:
    """
    把保存的几何收敛到「这台机器上真的能看见」。

    最常见的坏情况：用户把窗口拖到副屏关掉软件，下次开机副屏没接 ——
    窗口开在坐标 (2600, 400)，主屏只有 1920 宽，于是「程序启动了但看不到窗口」。
    尺寸也是同理：4K 屏上拉满的 3200 宽，换到 1366 的笔记本上会把标题栏挤出屏幕。
    """
    out = dict(g)
    try:
        out["width"] = max(MIN_SIZE[0], int(g.get("width") or DEFAULT_GEOMETRY["width"]))
        out["height"] = max(MIN_SIZE[1], int(g.get("height") or DEFAULT_GEOMETRY["height"]))
    except (TypeError, ValueError):
        out["width"], out["height"] = DEFAULT_GEOMETRY["width"], DEFAULT_GEOMETRY["height"]

    scr = _virtual_screen()
    if scr:
        left, top, sw, sh = scr
        # 尺寸不超过虚拟屏；宽高各留出一点系统边距，避免窗口边框正好压在屏幕外
        out["width"] = min(out["width"], max(MIN_SIZE[0], sw))
        out["height"] = min(out["height"], max(MIN_SIZE[1], sh))
        x, y = g.get("x"), g.get("y")
        if not isinstance(x, int) or not isinstance(y, int):
            out["x"] = out["y"] = None
        else:
            # 只要求标题栏落在可见区域内，允许窗口右侧/下侧超出一点
            visible = (left - 40 <= x <= left + sw - 160
                       and top - 10 <= y <= top + sh - 80)
            if not visible:
                log.info("上次的窗口位置 (%s,%s) 已不在当前屏幕内，改为居中", x, y)
                out["x"] = out["y"] = None
    return out


def load_geometry() -> dict:
    """记住上次窗口大小。用户把窗口拉到副屏后，下次不该又回到主屏中央。"""
    g = dict(DEFAULT_GEOMETRY)
    p = data_root() / STATE_FILE
    try:
        if p.is_file():
            saved = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for k in g:
                    if k in saved and saved[k] is not None:
                        g[k] = saved[k]
    except Exception as e:
        log.warning("读取窗口状态失败，用默认值: %s", e)
    return _sane_geometry(g)


def save_geometry(window, maximized: bool = False) -> None:
    """
    保存窗口状态。

    maximized 为真时**不覆盖**宽高与坐标：最大化状态下的 width/height 是整块屏幕，
    存下来之后用户下次取消最大化就再也回不到原来的窗口大小了。
    """
    try:
        p = data_root() / STATE_FILE
        prev = load_geometry()
        data = {
            "width": prev["width"],
            "height": prev["height"],
            "x": prev["x"],
            "y": prev["y"],
            "maximized": bool(maximized),
        }
        if not maximized:
            data["width"] = max(MIN_SIZE[0], int(window.width or DEFAULT_GEOMETRY["width"]))
            data["height"] = max(MIN_SIZE[1], int(window.height or DEFAULT_GEOMETRY["height"]))
            data["x"] = int(window.x) if window.x is not None else None
            data["y"] = int(window.y) if window.y is not None else None
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        log.warning("保存窗口状态失败: %s", e)


# ============================ 页面 ============================

BOOT_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Jerry Free Album</title>
<style>
  html,body{height:100%;margin:0;background:#f2f2f5;color:#1d1d1f;
    font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
    display:flex;align-items:center;justify-content:center;-webkit-user-select:none;user-select:none}
  .box{text-align:center}
  .ring{width:34px;height:34px;margin:0 auto 18px;border-radius:50%;
    border:2.5px solid rgba(0,0,0,.10);border-top-color:#0071e3;animation:spin .8s linear infinite}
  @keyframes spin{to{transform:rotate(360deg)}}
  h1{font-size:15px;font-weight:600;margin:0 0 6px;letter-spacing:.2px}
  p{margin:0;color:#6e6e73;font-size:12.5px}
</style></head><body>
<div class="box">
  <div class="ring"></div>
  <h1>Jerry Free Album</h1>
  <p id="s">正在启动本地服务…</p>
</div>
<script>
  // 主进程会在服务就绪后直接导航到 /app，这里只做一个不占心智的等待态。
  var tips=['正在启动本地服务…','正在准备画册数据…','马上就好…'],i=0;
  setInterval(function(){var e=document.getElementById('s');
    if(e){e.textContent=tips[(++i)%tips.length];}},2600);
</script></body></html>"""


def error_html(title: str, message: str, log_path: Path) -> str:
    """服务起不来时，窗口里要给出可执行的信息，而不是一片白。"""
    import html as _h
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{_h.escape(title)}</title><style>
html,body{{height:100%;margin:0;background:#f2f2f5;color:#1d1d1f;
 font:14px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
 display:flex;align-items:center;justify-content:center}}
.box{{max-width:560px;padding:28px 32px;background:#fff;border-radius:16px;
 box-shadow:0 8px 32px rgba(0,0,0,.08)}}
h1{{font-size:16px;margin:0 0 12px;color:#d70015}}
p{{margin:0 0 10px;color:#3a3a3c;font-size:13px;white-space:pre-wrap}}
code{{display:block;margin-top:14px;padding:10px 12px;background:#f5f5f7;border-radius:8px;
 font:12px/1.6 ui-monospace,Menlo,monospace;color:#6e6e73;word-break:break-all}}
</style></head><body><div class="box">
<h1>{_h.escape(title)}</h1><p>{_h.escape(message)}</p>
<code>日志：{_h.escape(str(log_path))}</code></div></body></html>"""


class NativeBridge:
    """
    暴露给页面的原生能力。目前只有一件事：选目录。

    为什么非要走原生
    ----------------
    浏览器出于安全不给网页绝对路径，`<input webkitdirectory>` 只拿得到
    webkitRelativePath。而「画册绑定项目文件夹」要存的是绝对路径，
    下次要靠它直接定位图片源目录。这个能力只有宿主能给。

    为什么窗口存在下划线属性里
    -------------------------
    pywebview 暴露 js_api 时会**递归遍历对象的全部公开属性**来生成可调用函数表，
    遇到对象就继续往下钻。以前这里叫 `window`，于是它一路钻进了
    WinForms / WebView2 的整个对象图，直到撞上 Python 递归上限 ——
    日志里刷出十几条 "Error while processing window.native.ModifierKeys.A.A.A…"，
    既污染日志又白烧几百毫秒。下划线开头的属性会被跳过，这也是 pywebview
    约定的私有命名方式。

    为什么用类属性
    --------------
    js_api 必须在 create_window 时传入，那时窗口对象还没返回，
    只能等创建完再回填。页面调用发生在导航之后，读到的一定是填好的值。
    """

    _window = None

    def pick_folder(self, title: str = "选择项目文件夹") -> str:
        w = NativeBridge._window
        if w is None:
            return ""
        try:
            # 延迟导入：webview 在 main() 里按需加载，模块级没有这个名字
            import webview as _wv
            res = w.create_file_dialog(_wv.FOLDER_DIALOG, directory="")
        except Exception as e:
            log.warning("打开目录选择器失败: %s", e)
            return ""
        if not res:
            return ""
        # FOLDER_DIALOG 正常返回 (path,)；个别平台给字符串，两种都兜住
        if isinstance(res, (list, tuple)):
            return str(res[0]) if res else ""
        return str(res)


def main() -> int:
    log_path = setup_logging()

    # 数据目录先落定：后面所有模块的路径常量都依赖它，必须在导入 fx_api 之前设好
    os.environ[ENV_DATA] = str(data_root())
    log.info("数据目录已锁定: %s", os.environ[ENV_DATA])

    if not acquire_single_instance():
        log.info("检测到已有实例，退出")
        try:
            from desktop.dialogs import show_info
            show_info(APP_TITLE, "程序已经在运行了。\n请在任务栏找到它的窗口。")
        except Exception:
            pass
        return 0

    try:
        import webview
    except Exception as e:
        log.error("WebView 组件加载失败: %s\n%s", e, traceback.format_exc())
        _fatal(
            "无法加载界面组件",
            "缺少 WebView2 运行时，或系统组件注册异常。\n\n"
            "解决办法：安装 Microsoft Edge WebView2 Runtime（Win10/11 通常已自带）。\n"
            f"错误：{e}",
            log_path,
        )
        return 2

    port = pick_port()
    srv = ServerThread(port)
    geom = load_geometry()

    # 允许下载：分享包是 zip，界面上「下载分享包」是个 <a download>。
    # 不开这个开关，WebView2 会静默取消下载 —— 用户点了没反应，最难排查的一类问题。
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
    except Exception as e:
        log.warning("开启下载失败（分享包可能无法保存）: %s", e)

    # 把 localStorage / cookies 放到数据目录：默认落在 %LOCALAPPDATA% 下某个随机域，
    # 换台机器或清了缓存，用户上次看的那本画册就丢了。
    storage = data_root() / "webview"
    try:
        storage.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        log.warning("WebView 存储目录不可用，改用默认位置: %s", e)
        storage = None


    window = webview.create_window(
        APP_TITLE,
        html=BOOT_HTML,
        width=int(geom["width"]), height=int(geom["height"]),
        x=geom["x"], y=geom["y"],
        min_size=MIN_SIZE,
        background_color="#f2f2f5",
        text_select=True,
        confirm_close=False,
        js_api=NativeBridge(),
    )

    # 桥接对象要能看到窗口才能弹系统对话框；create_window 之后才能赋上。
    NativeBridge._window = window

    state = {"closing": False, "maximized": bool(geom.get("maximized"))}

    # 记录最大化状态。用户上次是最大化的，这次就该直接最大化 ——
    # 否则每次启动都要手动点一下，而窗口位置又是「上次最大化时」的坐标。
    def _mark_maximized():
        state["maximized"] = True

    def _mark_restored():
        state["maximized"] = False

    try:
        window.events.maximized += _mark_maximized
        window.events.restored += _mark_restored
    except Exception as e:      # 个别后端不实现这两个事件，不影响启动
        log.warning("窗口最大化事件不可用: %s", e)

    def _on_closing():
        """
        用户点窗口 ×。这里先把服务停掉再真正关窗：
        反过来的话窗口消失后进程还要挂几秒，用户会以为关不掉而反复点。
        """
        if state["closing"]:
            return True
        state["closing"] = True
        log.info("窗口关闭，开始收尾")
        try:
            save_geometry(window, state["maximized"])
        except Exception:
            pass
        srv.stop()
        return True

    window.events.closing += _on_closing

    def _boot():
        """窗口已显示后的后台引导：起服务 → 等健康 → 导航。"""
        srv.start()
        if not srv.wait_health():
            msg = ("本地服务未能启动。\n\n"
                   "常见原因：\n"
                   "· 数据目录不可写（被安全软件拦截 / 磁盘已满）\n"
                   "· 端口被占用且自动换端口失败\n"
                   "· 上次异常退出残留了数据库锁文件")
            if srv.error:
                msg += f"\n\n服务错误：{srv.error}"
            try:
                window.load_html(error_html("启动失败", msg, log_path))
            except Exception:
                pass
            return

        # 恢复上次的最大化状态。放在导航之前：先定好窗口尺寸，
        # 页面再按最终视口宽度布局，避免「先按小窗口渲染、再被拉大」的跳动。
        if state["maximized"]:
            try:
                window.maximize()
            except Exception as e:
                log.warning("恢复最大化失败: %s", e)

        try:
            # 用 srv.port 而不是外层 port：重试时端口可能已经换了
            window.load_url(f"http://127.0.0.1:{srv.port}/app")
            log.info("界面已加载: http://127.0.0.1:%s/app", srv.port)
        except Exception as e:
            log.error("界面加载失败: %s", e)
            try:
                window.load_html(error_html("界面加载失败", str(e), log_path))
            except Exception:
                pass

    # 用独立线程引导：create_window 之后必须先进入 GUI 主循环，
    # 窗口才会真正创建出来；在循环之前调 load_url 会作用在一个还不存在的窗口上。
    threading.Thread(target=_boot, name="boot", daemon=True).start()

    try:
        webview.start(
            debug=False,
            private_mode=False,
            storage_path=str(storage) if storage else None,
        )
    except Exception as e:
        log.error("GUI 主循环异常: %s\n%s", e, traceback.format_exc())
        _fatal("界面启动失败", f"{e}", log_path)
        return 3
    finally:
        srv.stop()
        release_single_instance()
        log.info("进程退出")
        # 冻结态下 daemon 线程可能让进程多挂一会儿，直接收尾
        logging.shutdown()

    return 0


def _fatal(title: str, message: str, log_path: Path) -> None:
    """GUI 起不来时的最后一道提示：至少让用户知道去哪看日志。"""
    text = f"{message}\n\n日志：{log_path}"
    try:
        from desktop.dialogs import show_error
        show_error(title, text)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
        except Exception:
            print(text, file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
