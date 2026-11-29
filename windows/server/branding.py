"""
册级品牌资源：封面图 + 品牌 LOGO（+ 单据上的客户 LOGO）。

为什么不复用 images.py
----------------------
images.py 存的是**产品图**，它有三条铁律：一律转 RGB、带透明的 PNG 铺白底、
只保留 1400 / 420 两档。这三条对产品图是正确的（画册是白纸，黑底一眼是事故），
但套到 LOGO 上会直接把功能做坏：

  * LOGO 绝大多数是带透明的 PNG。铺白底后贴到单据表头，
    得到的不是「一个 logo」，而是「一块白色方块上面浮着 logo」。
    表头一旦是深色（客户要求、或打印底色），这块白砖就没法看。
  * 封面是画册的门面，色彩与构图本身就是内容，不该被当成产品图统一压缩，
    也不该出现在「待认领」图片区里被误挂到某个产品上。

所以单独一套落盘规则：**保留 alpha、不铺底、独立目录、独立命名**。

  data/branding/<album_id>/cover_<sha1>.<jpg|png>
  data/branding/<album_id>/logo_<sha1>.png
  data/branding/<album_id>/custlogo_<sha1>.png

命名带 sha1 前缀，与产品图同一套思路：中文名、空格、括号在 zip 与不同浏览器里
都是事故源；sha1 天然去重，换一张同图不会在磁盘上堆两份。

这些资源**不参与打包版本号**。封面只影响列表页观感，LOGO 只嵌入选购单表头，
两者都不改变分享包内容 —— 所以改它们不该让「已打包」变成「有未打包变更」，
否则用户会为了换一张 logo 被迫重打 90MB 的包。
"""

from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
from typing import Optional

from PIL import Image, ImageOps

from .paths import data_root as _data_root

BRANDING_DIR = _data_root() / "branding"

# 封面长边上限。与产品大图同档（settings.view_max 的默认值），
# 这样「系统原设定的像素要求」在两处说的是同一个数，不会互相矛盾。
COVER_MAX = 1600
COVER_Q = 88

# LOGO 长边上限。单据表头按 96px 高渲染，1200 已经能覆盖 4 倍屏与打印。
LOGO_MAX = 1200

MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 40_000_000

# 只收 JPG / PNG。这两种覆盖了 99% 的实际素材；
# webp/heic 之类收进来只会让用户在另一个软件里还得再转一次。
ALLOWED_SRC_EXT = {".jpg", ".jpeg", ".png"}
ALLOWED_FORMATS = {"JPEG", "PNG"}

KIND_COVER = "cover"
KIND_LOGO = "logo"
KIND_CUSTLOGO = "custlogo"
_KINDS = (KIND_COVER, KIND_LOGO, KIND_CUSTLOGO)

#: 给人看的格式要求。前端直接读它渲染提示文案，
#: 避免「界面写 4:3、后端实际按 16:9 裁」这种两边各说一套的情况。
FORMAT_HINT = {
    "exts": ["JPG", "PNG"],
    "cover_max_side": COVER_MAX,
    "logo_max_side": LOGO_MAX,
    "max_mb": MAX_BYTES // (1024 * 1024),
    "cover_ratio": "3:2 或 4:3 横图",
    "note": "PNG 透明底会被保留（LOGO 用在单据表头，请优先用透明底 PNG）。",
}


class BrandingError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def album_dir(album_id: int, root: Optional[Path] = None) -> Path:
    return (Path(root) if root else BRANDING_DIR) / str(album_id)


def path_of(album_id: int, stored: str, root: Optional[Path] = None) -> Path:
    """stored 已含扩展名（cover_abc123.png）。"""
    return album_dir(album_id, root) / stored


def _sha(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:20]


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(payload)
    os.replace(tmp, path)


def _probe(data: bytes) -> tuple[Image.Image, str]:
    if not data:
        raise BrandingError("EMPTY_FILE", "文件是空的")
    if len(data) > MAX_BYTES:
        raise BrandingError(
            "TOO_LARGE",
            f"文件不能超过 {MAX_BYTES // (1024 * 1024)} MB",
        )
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Image.DecompressionBombError:
        raise BrandingError("TOO_MANY_PIXELS", "像素数过大")
    except Exception as e:                      # noqa: BLE001 - PIL 抛的类很杂
        raise BrandingError("BAD_IMAGE", f"无法读取这张图：{e}")
    fmt = (im.format or "").upper()
    if fmt not in ALLOWED_FORMATS:
        raise BrandingError(
            "BAD_FORMAT",
            f"只接受 JPG / PNG，收到的是 {fmt or '未知格式'}",
        )
    if im.width * im.height > MAX_PIXELS:
        raise BrandingError("TOO_MANY_PIXELS", "像素数过大")
    return im, fmt


def _check_ext(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_SRC_EXT:
        raise BrandingError(
            "BAD_EXT",
            f"只接受 {'/'.join(sorted(e.lstrip('.').upper() for e in ALLOWED_SRC_EXT))}",
        )
    return ext


def _has_alpha(im: Image.Image) -> bool:
    return im.mode in ("RGBA", "LA") or (
        im.mode == "P" and "transparency" in im.info
    )


def save(
    album_id: int,
    filename: str,
    data: bytes,
    kind: str = KIND_COVER,
    root: Optional[Path] = None,
) -> dict:
    """
    存一张册级品牌图，返回元信息。

    kind 决定落盘格式：
      cover    → 按**源格式**存：传 PNG 就存 PNG（无损，设计稿常有硬边文字），
                 传 JPG 就存 JPG。带 alpha 的 PNG 自然保留透明。
      logo     → 一律 PNG，**保留透明通道**。绝不能转 RGB。
      custlogo → 同 logo

    「按源格式存」而不是「一律转 JPEG」：封面常是设计师出的图，含文字、
    硬边与品牌色，JPEG 的块状伪影在这种图上肉眼可见。体积差几 MB 换画质，
    这个交换在封面这种一册只有一张的图上明显划算。
    """
    if kind not in _KINDS:
        raise BrandingError("BAD_KIND", f"未知资源类型 {kind}")
    _check_ext(filename)
    im, src_fmt = _probe(data)

    try:
        im = ImageOps.exif_transpose(im)      # 手机拍的封面可能带方向标记
    except Exception:                          # noqa: BLE001
        pass                                   # 没有 EXIF 就按原样走

    keep_alpha = _has_alpha(im) or kind in (KIND_LOGO, KIND_CUSTLOGO)
    max_side = LOGO_MAX if kind != KIND_COVER else COVER_MAX

    if keep_alpha or (kind == KIND_COVER and src_fmt == "PNG"):
        work = im.convert("RGBA") if keep_alpha else im.convert("RGB")
        if max(work.size) > max_side:
            work.thumbnail((max_side, max_side), Image.LANCZOS)
        buf = io.BytesIO()
        work.convert("RGBA" if keep_alpha else "RGB").save(buf, "PNG", optimize=True)
        payload, ext = buf.getvalue(), ".png"
        out_w, out_h = work.size
    else:
        work = im.convert("RGB")
        if max(work.size) > max_side:
            work.thumbnail((max_side, max_side), Image.LANCZOS)
        buf = io.BytesIO()
        work.save(buf, "JPEG", quality=COVER_Q, optimize=True, progressive=True)
        payload, ext = buf.getvalue(), ".jpg"
        out_w, out_h = work.size

    stored = f"{kind}_{_sha(data)}{ext}"
    _atomic_write(path_of(album_id, stored, root), payload)

    base = Path(filename).name or kind
    return {
        "kind": kind,
        "stored": stored,
        "filename": base,
        "ext": ext,
        "format": src_fmt,
        "width": out_w,
        "height": out_h,
        "bytes": len(data),
        "stored_bytes": len(payload),
        "has_alpha": keep_alpha,
        # 原图比例：前端据此判断「传了个竖图当封面」并给出提示，
        # 而不是默默压扁成卡片高度。
        "ratio": round(out_w / out_h, 4) if out_h else 0.0,
    }


def remove(album_id: int, stored: str, root: Optional[Path] = None) -> None:
    if not stored:
        return
    try:
        path_of(album_id, stored, root).unlink(missing_ok=True)
    except OSError:
        pass


def exists(album_id: int, stored: str, root: Optional[Path] = None) -> bool:
    return bool(stored) and path_of(album_id, stored, root).is_file()


def disk_usage(album_id: int, root: Optional[Path] = None) -> int:
    d = album_dir(album_id, root)
    if not d.is_dir():
        return 0
    return sum(f.stat().st_size for f in d.iterdir() if f.is_file())