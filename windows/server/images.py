"""
图片落盘与派生图。

为什么不留原图
--------------
一张手机拍的 4000×3000 有 4–6 MB。一本画册三百张就是 1.5 GB，
本地磁盘和分享包都吃不消，而且画册里根本用不到这个分辨率。

所以每张图落盘只存两档：
  <hash>_v.jpg   长边 1400，打包进分享包 / 界面大图
  <hash>_t.jpg   长边 420，左栏缩略图

原图本身不保留。如果原图本来就小（长边 ≤ 1400 的 JPEG），_v 直接写原始
字节、不重新编码 —— 二次 JPEG 编码会让细节发糊，而这一步本可以避免。

命名用内容 sha1 前缀而不是原文件名
----------------------------------
中文名、空格、括号在 zip 和不同浏览器里都是事故来源；同时 sha1 天然去重，
「同一张图放在两个文件夹里」不会存两份。原文件名仍然记在库里，
待认领时给用户看。

EXIF 方向必须处理
-----------------
手机竖拍的图，像素是横的，靠 EXIF 里的 Orientation 标记告诉看图软件转过来。
不处理的话，客户在画册里看到的灯是躺着的。
"""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps, UnidentifiedImageError

from .paths import data_root as _data_root

# 见 server/paths.py：EXE 化后数据目录不再跟随 __file__。
DATA_DIR = _data_root()
IMAGES_DIR = DATA_DIR / "images"

THUMB_MAX = 420
VIEW_MAX = 1400
THUMB_Q = 76
VIEW_Q = 82

MAX_BYTES = 40 * 1024 * 1024          # 单张上限。再大基本是误拖进来的 PSD/TIFF
MAX_PIXELS = 60_000_000               # 6000 万像素，防解压炸弹
RAW_JPEG_MAX = 700 * 1024             # 原图不超过这个体积就直接用，不重编码

SUPPORTED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif",
                 ".tif", ".tiff", ".jfif"}

# PIL 自己的炸弹阈值，跟上面保持一致，open() 时就会抛而不是先吃满内存
Image.MAX_IMAGE_PIXELS = MAX_PIXELS


class ImageError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def album_dir(album_id: int, root: Optional[Path] = None) -> Path:
    base = Path(root) if root else IMAGES_DIR
    return base / str(album_id)


def path_of(album_id: int, stored: str, kind: str = "v",
            root: Optional[Path] = None) -> Path:
    """kind: 'v' 大图 / 't' 缩略图"""
    return album_dir(album_id, root) / f"{stored}_{kind}.jpg"


def stored_name(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:20]


def has_ext(name: str) -> bool:
    return Path(name).suffix.lower() in SUPPORTED_EXT


def normalize(name: str) -> tuple[str, str]:
    from .image_match import basename
    base = basename(name)
    return base, Path(base).suffix.lower() or ".jpg"


def probe(data: bytes, max_bytes: Optional[int] = None) -> dict:
    """
    只看尺寸，不做处理。给「已有这张图，跳过」的快速分支用。
    打不开就抛 ImageError，调用方记一条 bad。

    max_bytes 由调用方从设置里取；不传则用模块默认值。
    """
    limit = MAX_BYTES if max_bytes is None else max_bytes
    if not data:
        raise ImageError("EMPTY_FILE", "空文件")
    if len(data) > limit:
        raise ImageError(
            "TOO_LARGE",
            f"超过 {limit // 1024 // 1024} MB，可能是没压缩的原图",
        )
    try:
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
            fmt = (im.format or "").upper()
    except Image.DecompressionBombError:
        raise ImageError("TOO_MANY_PIXELS", f"像素数超过 {MAX_PIXELS // 10000} 万")
    except (UnidentifiedImageError, OSError, ValueError):
        raise ImageError("BAD_IMAGE", "不是可识别的图片格式")
    if w * h > MAX_PIXELS:
        raise ImageError("TOO_MANY_PIXELS", f"尺寸 {w}×{h} 过大")
    if w < 8 or h < 8:
        raise ImageError("TOO_SMALL", f"尺寸只有 {w}×{h}")
    return {"width": w, "height": h, "format": fmt}


def _to_rgb(im: Image.Image) -> Image.Image:
    """
    统一成 RGB。带透明的 PNG 铺白底而不是转成黑底 ——
    画册是白纸，黑底一眼就是事故。
    """
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def _atomic_write(path: Path, payload: bytes) -> None:
    """先写 .part 再改名。中途断电不会留下半张被当成好图的 jpg。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(payload)
    os.replace(tmp, path)


def _encode(im: Image.Image, max_side: int, quality: int) -> bytes:
    copy = im.copy()
    if max(copy.size) > max_side:
        copy.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    copy.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
    return buf.getvalue()


def save(
    album_id: int,
    filename: str,
    data: bytes,
    root: Optional[Path] = None,
    params: Optional[dict] = None,
) -> dict:
    """
    存一张图，返回元信息。同一张图重复调用是幂等的（文件名由内容决定）。

    params 给的是当前生效的压缩参数（见 settings.image_params）。
    不传就用模块常量 —— 测试与 unpack 之类「不想碰数据库」的调用方
    靠这个默认值，行为与以前完全一致。
    """
    info = probe(data)
    base, ext = normalize(filename)
    stored = stored_name(data)

    p = params or {}
    view_max = int(p.get("view_max", VIEW_MAX))
    view_q = int(p.get("view_quality", VIEW_Q))
    thumb_max = int(p.get("thumb_max", THUMB_MAX))
    thumb_q = int(p.get("thumb_quality", THUMB_Q))

    try:
        with Image.open(io.BytesIO(data)) as raw:
            im = ImageOps.exif_transpose(raw)     # 先按 EXIF 转正，再谈尺寸
            im = _to_rgb(im)
            w, h = im.size

            # 原图已经足够小、又是 JPEG，就别再压一遍
            if (info["format"] == "JPEG" and len(data) <= RAW_JPEG_MAX
                    and max(w, h) <= view_max):
                view = data
                view_size = (w, h)
            else:
                view = _encode(im, view_max, view_q)
                with Image.open(io.BytesIO(view)) as v:
                    view_size = v.size

            thumb = _encode(im, thumb_max, thumb_q)
    except Image.DecompressionBombError:
        raise ImageError("TOO_MANY_PIXELS", "像素数过大")
    except (OSError, ValueError) as e:
        raise ImageError("BAD_IMAGE", f"无法处理这张图：{e}")

    _atomic_write(path_of(album_id, stored, "v", root), view)
    _atomic_write(path_of(album_id, stored, "t", root), thumb)

    return {
        "stored": stored,
        "ext": ".jpg",
        "filename": base,
        "src_ext": ext,
        "width": view_size[0],
        "height": view_size[1],
        "bytes": len(data),
        "stored_bytes": len(view) + len(thumb),
        "orig_width": info["width"],
        "orig_height": info["height"],
    }


def remove(album_id: int, stored: str, root: Optional[Path] = None) -> None:
    for kind in ("v", "t"):
        try:
            path_of(album_id, stored, kind, root).unlink(missing_ok=True)
        except OSError:
            pass


def exists(album_id: int, stored: str, root: Optional[Path] = None) -> bool:
    return path_of(album_id, stored, "v", root).is_file()


def disk_usage(album_id: int, root: Optional[Path] = None) -> int:
    d = album_dir(album_id, root)
    if not d.is_dir():
        return 0
    return sum(f.stat().st_size for f in d.iterdir() if f.is_file())
