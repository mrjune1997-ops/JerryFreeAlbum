"""数据目录 / 资源目录的唯一解析入口。

为什么需要这一层
----------------
开发态直接跑 `python -m uvicorn server.fx_api:app`，`__file__` 指向仓库里的
`server/`，数据落在 `server/data`，一切正常。

一旦用 PyInstaller 冻结成 EXE，`server/` 会被塞进 `_internal`（onefile 则是
每次启动新建的临时目录）。那里是只读的、路径每次都变。若还按
`Path(__file__).parent / "data"` 取路径，会出现三个后果：
  1. 用户第一次运行就在系统临时目录里建库，程序关了数据就没了；
  2. 图片写不进去（临时目录被清理 / 无写权限），上传报 500；
  3. 打包产物落在临时目录，用户根本找不到 zip。

所以把「资源从哪读」和「数据往哪写」彻底分开：
  - resource_root()：只读资源，冻结态取 sys._MEIPASS；
  - data_root()    ：可写数据，冻结态取 exe 同级 data/，开发态取 server/data。

解析顺序（先命中先用）
----------------------
data_root:
  1. 环境变量 FREE_ALBUM_DATA
  2. 启动参数 --data（由 desktop/app_main.py 写进同一个环境变量）
  3. exe 同级的 free_album_data.txt 里第一行有效路径
  4. 冻结态：exe 同级 /data；开发态：server/data
  5. 以上都不可写 → %LOCALAPPDATA%/JerryFreeAlbum/data

第 3 条是为了「装好的程序读现有数据」：把一行路径写进 txt 即可，
不必把 1GB 图片复制一份。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ENV_DATA = "FREE_ALBUM_DATA"
ENV_PORT = "FREE_ALBUM_PORT"
CONFIG_NAME = "free_album_data.txt"

_cached_data_root: Path | None = None


def is_frozen() -> bool:
    """是否运行在 PyInstaller 冻结环境里。"""
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """exe 所在目录（冻结态）/ 仓库根目录（开发态）。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_root() -> Path:
    """只读资源的根。冻结态是解包目录，开发态是仓库根。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def _parse_config_lines(text: str, base: Path) -> list[Path]:
    """从配置文本里取出所有候选路径，跳过注释与空行。"""
    out: list[Path] = []
    for raw in text.splitlines():
        # 去 BOM / 零宽字符，再剥引号：用户常用记事本手改，容易带这些
        line = raw.strip().lstrip("\ufeff").strip().strip('"').strip("'")
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        p = Path(line)
        if not p.is_absolute():
            p = (base / p).resolve()
        out.append(p)
    return out


def _read_config_path() -> Path | None:
    """
    读 exe 同级的 free_album_data.txt。

    只取第一个「有效且真实存在」的目录；都不存在时退回第一条有效行，
    让 data_root 去尝试创建 —— 用户写了个新路径、还没建目录，是正常用法。

    为什么要试两种编码
    ------------------
    安装器用 SaveStringsToUTF8File 写的是带 BOM 的 UTF-8；
    而用户拿记事本"另存为 ANSI"就会变成 GBK。两种都得认，
    否则中文路径（本项目数据目录几乎必然是中文）会解析成乱码目录，
    表现为"程序能开但一本画册都没有"，排查成本极高。
    """
    for base in (app_root(), resource_root()):
        cfg = base / CONFIG_NAME
        if not cfg.is_file():
            continue
        try:
            blob = cfg.read_bytes()
        except OSError:
            continue

        candidates: list[Path] = []
        for enc in ("utf-8-sig", "gbk", "utf-8"):
            try:
                text = blob.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
            for p in _parse_config_lines(text, base):
                if p not in candidates:
                    candidates.append(p)
            if candidates:
                break

        if not candidates:
            continue
        for p in candidates:
            if p.is_dir():
                return p
        return candidates[0]
    return None


def _writable(p: Path) -> bool:
    """真正试写一次。只看 os.access 在 Windows 上会被 ACL 骗过去。"""
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".write_probe"
        probe.write_bytes(b"ok")
        probe.unlink()
        return True
    except OSError:
        return False


def data_root(refresh: bool = False) -> Path:
    """可写数据根目录。进程内只解析一次，避免中途换了路径。"""
    global _cached_data_root
    if _cached_data_root is not None and not refresh:
        return _cached_data_root

    candidates: list[Path] = []

    env = os.environ.get(ENV_DATA, "").strip()
    if env:
        candidates.append(Path(env).expanduser())

    cfg = _read_config_path()
    if cfg is not None:
        candidates.append(cfg)

    if is_frozen():
        # 装好的程序：数据放在 exe 旁边，用户能看见、能备份、能整个搬走
        candidates.append(app_root() / "data")
    else:
        # 开发态：沿用原来的 server/data，已有画册数据不用搬家，
        # 也让 pytest 的 monkeypatch 与手工排查路径保持不变
        candidates.append(Path(__file__).resolve().parent / "data")

    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "JerryFreeAlbum" / "data")

    for c in candidates:
        try:
            c = c.resolve()
        except OSError:
            continue
        if _writable(c):
            _cached_data_root = c
            return c

    # 全都不可写：退回用户目录，至少不会崩在启动阶段
    fallback = Path.home() / "JerryFreeAlbum" / "data"
    fallback.mkdir(parents=True, exist_ok=True)
    _cached_data_root = fallback
    return fallback


def logs_dir() -> Path:
    d = data_root() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def frontend_index() -> Path:
    """
    前端单页。优先用 exe 同级 / 仓库里的 prototype/index.html。

    这样改一行 HTML 不用重新打包 —— 对外发布时把原型文件和 exe 放一起即可。
    找不到才退回包内资源。
    """
    for base in (app_root(), resource_root()):
        p = base / "prototype" / "index.html"
        if p.is_file():
            return p
    return resource_root() / "prototype" / "index.html"


def asset_dir() -> Path:
    """分享包模板等只读资源目录（server/assets）。"""
    for base in (app_root(), resource_root()):
        p = base / "server" / "assets"
        if p.is_dir():
            return p
    return resource_root() / "server" / "assets"
