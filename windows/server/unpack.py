"""
导入分享包：把已经发出去的 zip 还原成一本可编辑的画册。

为什么要做反向导入
------------------
分享包本来是单向的：本机是唯一真相，客户拿到的只是一份只读投影。
但真实使用里会反复出现两种需求：

  1. 换了电脑 / 重装了系统，手里只剩当初发出去的包
  2. 客户改了几处价格和参数，把包发回来，希望「在这份基础上继续改」

这两种情况如果只能重建，等于让人对着几百张图从零录一遍。
所以需要一条明确的反向通道，并且必须说清它还原得了什么、还原不了什么。

还原边界（这条最重要，别指望它无损）
------------------------------------
分享包是**给客户看的产物**，不是数据库备份，所以有损是设计使然：

  ✔ 还原 产品型号 / 名称 / 品类 / 参数表 / 型号列表 / 图片 / 是否显示价格
  ✘ 丢失 册级加价率 rule_percent —— 包里从来不含它（它是成本结构，
         客户拿到终价反推就能算出成本，属于商业机密）。导入后规则记 0%，
         也就是说**包里的终价被当作录入价**存进来，价格数字一分不差，
         但它现在是「不含加价」的基准价。
  ✘ 丢失 型号 spec 的「跟随产品级 / 显式空表」三态。包里存的是已经解算
         过的具体表，无法反推用户当初是「没设」还是「设成了空」。
         导入时统一写成「自己的完整表」—— 视觉结果一致，但之后改产品级
         参数，这些型号不会跟着变。
  ✘ 丢失 图片原始分辨率。包里是长边 1400 的查看器尺寸，原图当时就没留。
         导入会重新走 images.save() 生成缩略图，所以图能正常显示，
         但不会再变回手机拍的 4000px。
  ✘ 丢失 打包历史、脏标记、排序之外的元数据。

这三条不是「以后再补」，是格式本身的边界。所以接口返回里带 warnings，
前端要如实告诉用户，不能让人以为导入 = 恢复。

价格为什么不做「反算」
----------------------
一个自然的想法是：包里有终价，若能猜到 rule_percent 就反算出录入价。
但猜不到 —— 包内根本没有这个数。若按 0% 处理，则终价即录入价，
数字上完全一致，用户核对时不会发现差一分。这比「猜一个百分比再反算、
结果差几分钱」可靠得多。宁可不还原规则，也不制造对不上的价格。
"""

from __future__ import annotations

import json
import re
import sqlite3
import zipfile
from pathlib import Path, PurePosixPath
from typing import Optional

from . import branding as _branding
from . import db as _db
from . import images as _images

#: 数据段的锚点。模板里是 `var DATA = /*__PACK_DATA__*/{};`，
#: 打包时占位符被替换成真实 JSON，产物里只剩 `var DATA = {...};` ——
#: 那串注释已经不存在了，拿它当锚点一个都匹配不到。
DATA_ANCHOR = re.compile(r"var\s+DATA\s*=\s*", re.S)

MAX_ZIP_BYTES = 2 * 1024 * 1024 * 1024     # 2 GB，防止有人把整个硬盘拖进来
MAX_HTML_BYTES = 64 * 1024 * 1024          # 单页内联数据上限，正常画册远低于此


class UnpackError(Exception):
    """导入失败。code 供前端映射文案，message 给人看。"""

    def __init__(self, code: str, message: str, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


def _extract_json(text: str, start: int) -> Optional[str]:
    """
    从 start 处的 `{` 开始做括号配对，返回完整的 JSON 文本。

    为什么不用正则 `\\{.*?\\}`：产品名、参数值都是用户数据，里面完全可能
    出现 `}`（比如参数写成「尺寸 {小}」）。非贪婪正则会在这里提前收尾，
    得到一个截断的 JSON，然后报「文件已损坏」—— 用户明明什么都没做错。

    配对时要跳过字符串内部：字符串里的 `{` `}` `\\"` 都不是结构字符。
    不跳过就会在第一个带引号的花括号上翻车。
    """
    if start >= len(text) or text[start] != "{":
        return None

    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


# ------------------------------------------------------------------ 解析

def _read_member(z: zipfile.ZipFile, name: str, limit: int) -> bytes:
    """
    读一个成员并校验体积。

    zipfile 会把声明的 file_size 直接信了，一个 100 KB 的压缩包可以声称
    自己解压后 10 GB（zip bomb）。所以先看声明值，超限直接拒绝，
    再真读一次并复核实际长度。
    """
    info = z.getinfo(name)
    if info.file_size > limit:
        raise UnpackError(
            "TOO_LARGE",
            f"包内 {name} 体积异常（{info.file_size} 字节），拒绝解压",
        )
    data = z.read(name)
    if len(data) > limit:
        raise UnpackError("TOO_LARGE", f"包内 {name} 实际体积超出上限")
    return data


def find_viewer(z: zipfile.ZipFile) -> tuple[str, bytes]:
    """
    定位包内那份 index.html，返回 (成员名, 内容)。

    正常包只有一个顶层目录、一个 index.html。但用户可能用系统自带解压
    再重新压一遍，于是出现 `包名/包名/index.html` 或夹杂 `__MACOSX/`。
    所以不假定层级，按「文件名是 index.html 且含数据段」来挑。

    判据是数据段本身而不是占位符注释：打包时 `/*__PACK_DATA__*/{}` 已经被
    替换成真实数据，产物里**没有**那串注释了。拿它做判据会一个都匹配不到。
    """
    candidates = [
        n for n in z.namelist()
        if n.lower().endswith("index.html") and not n.startswith("__MACOSX/")
    ]
    if not candidates:
        raise UnpackError(
            "NO_VIEWER",
            "这个 zip 里没有 index.html，不像是本程序导出的分享包",
        )

    # 浅的优先：用户重新压缩后常多套一层，浅的那个才是真的
    candidates.sort(key=lambda n: (n.count("/"), len(n)))
    for name in candidates:
        raw = _read_member(z, name, MAX_HTML_BYTES)
        if _locate_data(raw.decode("utf-8", errors="replace")) is not None:
            return name, raw

    raise UnpackError(
        "NO_DATA",
        "包里的 index.html 找不到产品数据，可能是被改过的文件",
        f"检查过 {len(candidates)} 个 index.html",
    )


def _locate_data(html: str) -> Optional[dict]:
    """在 HTML 里找到 `var DATA = {...}` 并解析。找不到返回 None。"""
    m = DATA_ANCHOR.search(html)
    if not m:
        return None
    raw = _extract_json(html, m.end())
    if raw is None:
        return None
    # pack 写入时把 `</` 转义成 `<\/`，防止产品名里的 </script> 截断脚本。
    # 解析前必须还原，否则名称里带斜杠的产品会留下 `<\/` 字面量。
    try:
        return json.loads(raw.replace("<\\/", "</"))
    except json.JSONDecodeError:
        return None


def parse_data(html: str) -> dict:
    """
    从查看器 HTML 里抠出内联的数据对象。

    边界判定见 _extract_json：不用正则截断，做括号配对，
    这样产品名/参数值里出现 `}` 也不会把 JSON 切坏。
    """
    data = _locate_data(html)
    if data is None:
        raise UnpackError(
            "NO_DATA",
            "index.html 里找不到产品数据段，文件可能已损坏",
        )
    if not isinstance(data, dict) or "products" not in data:
        raise UnpackError("BAD_DATA", "包内数据缺少 products 字段")
    return data


def read_pack(path: Path) -> tuple[dict, dict[str, bytes]]:
    """
    打开一个分享包，返回 (数据, 图片字节表)。

    图片按 `images/<stored>.jpg` 平铺，这里只读出需要的那些 ——
    包里可能还留着用户自己塞进去的其他文件，不读。
    """
    if path.stat().st_size > MAX_ZIP_BYTES:
        raise UnpackError(
            "TOO_LARGE",
            f"包超过 {MAX_ZIP_BYTES // (1024 ** 3)} GB，不像正常画册",
        )
    if not zipfile.is_zipfile(path):
        raise UnpackError("NOT_ZIP", "这个文件不是 zip 压缩包")

    with zipfile.ZipFile(path) as z:
        name, raw = find_viewer(z)
        html = raw.decode("utf-8", errors="replace")
        data = parse_data(html)

        # 包里出现的所有 stored 名，一次收齐。
        # 注意包内写的是 "images/<stored>.jpg" 这样的相对路径，
        # 要取 basename 再剥扩展名，否则和磁盘上的 `<stored>.jpg` 对不上。
        wanted: set[str] = set()
        for p in data.get("products") or []:
            wanted.update(_norm_images(p.get("images")))
            for v in p.get("variants") or []:
                wanted.update(_norm_images(v.get("images")))

        blobs: dict[str, bytes] = {}
        prefix = name.rsplit("/", 1)[0] + "/" if "/" in name else ""
        for member in z.namelist():
            if "/images/" not in member and not member.startswith(prefix + "images/"):
                continue
            base = member.rsplit("/", 1)[-1]
            stored = base.rsplit(".", 1)[0]
            if stored not in wanted:
                continue
            try:
                blobs[stored] = _read_member(z, member, _images.MAX_BYTES)
            except UnpackError:
                # 单张图过大不该毁掉整次导入，跳过它，最后由调用方报缺图数
                continue

        # Brand assets are optional for legacy customer ZIPs. New packages record
        # paths relative to index.html so a repacked/nested ZIP remains readable.
        assets = ((data.get("album") or {}).get("assets") or {})
        names = set(z.namelist())
        for kind in ("cover", "logo"):
            asset = assets.get(kind)
            if not isinstance(asset, dict):
                continue
            rel = asset.get("path")
            safe = PurePosixPath(rel) if isinstance(rel, str) else PurePosixPath(".")
            if (not isinstance(rel, str) or not rel.startswith("branding/")
                    or safe.is_absolute() or any(part in ("", ".", "..") for part in safe.parts)
                    or len(safe.parts) != 2):
                raise UnpackError("BAD_DATA", f"包内 {kind} 资源路径无效")
            member = prefix + rel
            if member not in names:
                continue
            try:
                blobs[f"__branding_{kind}__"] = _read_member(z, member, _branding.MAX_BYTES)
            except UnpackError:
                # A missing/oversized brand image should not discard otherwise valid products.
                continue

    return data, blobs


# ------------------------------------------------------------------ 落库

def _norm_images(items) -> list[str]:
    """包内图片列表可能是 ["images/x.jpg"] 或 [{"stored": "x"}]，统一成 stored。"""
    out: list[str] = []
    for im in items or []:
        if isinstance(im, str):
            # "images/ab12.jpg" -> "ab12"
            base = im.rsplit("/", 1)[-1]
            out.append(base.rsplit(".", 1)[0])
        elif isinstance(im, dict) and im.get("stored"):
            out.append(str(im["stored"]))
    return out


def import_pack(
    conn: sqlite3.Connection,
    data: dict,
    blobs: dict[str, bytes],
    name_override: str = "",
    root: Optional[Path] = None,
    created_resources: Optional[list[Path]] = None,
) -> dict:
    """
    把解析好的数据写进库，返回导入结果。调用方负责开事务。

    价格语义：包里的 price_cents 是**终价**，而 rule_percent 不在包里，
    所以这里把它原样写成 price_base_cents、规则记 0。
    数字一分不差，含义从「含加价的终价」变成「不含加价的基准价」——
    这正是用户在换机场景下想要的：包里的报价就是他的报价。
    """
    album_meta = data.get("album") or {}
    name = (name_override or album_meta.get("name") or "").strip() or "导入的画册"
    base_currency = (album_meta.get("base_currency") or "CNY").strip().upper()
    if len(base_currency) != 3:
        raise UnpackError("BAD_CURRENCY", f"包内币种不合法：{base_currency!r}")

    album_id = _db.create_album(
        conn, name, base_currency,
        rule_percent=0.0,          # 见模块文档：包里没有这个数，不猜
        folder_path="",
    )

    stats = {
        "album_id": album_id,
        "album_name": name,
        "base_currency": base_currency,
        "products": 0,
        "variants": 0,
        "images": 0,
        "images_missing": 0,
        "skipped_products": 0,
        "duplicate_skus": [],
        "branding_restored": [],
        "branding_missing": 0,
    }

    seen_sku: set[str] = set()

    for p in data.get("products") or []:
        sku = (p.get("sku") or "").strip()
        if not sku:
            # 没有型号的产品在库里无法区分，也无法被引用。跳过并计数，
            # 不静默生成一个「未命名-1」——那种数据以后没人敢删。
            stats["skipped_products"] += 1
            continue
        if sku in seen_sku:
            # 库里对 (album, sku) 有唯一约束，重复会让整包导入失败。
            # 这里降级为「跳过并报告」，用户能看到是哪几个重了。
            stats["duplicate_skus"].append(sku)
            continue
        seen_sku.add(sku)

        # 隐藏价的产品在包里 price_cents 已是 null（pack 侧清空了）。
        # 这里保持 null，并且把 price_visible 记 0，语义才完整：
        # 「这个产品有报价，但不对客户显示」——报价确实丢了，只能如实标注。
        visible = bool(p.get("show_price", True))
        cents = p.get("price_cents")
        variants = p.get("variants") or []

        # 有型号的产品：包里的 price_cents 是「最低型号价」（列表页的起价），
        # 不是产品级录入价 —— collect() 里它是 pricing.product_final() 的结果。
        # 把它写进 products.price_base_cents 会凭空造出一个用户从没填过的价格，
        # 而且一旦用户日后把型号全删了，这个假价格就会顶上来当真实报价。
        # 所以这里显式留空，价格只由型号承载。
        base_cents = None if variants else (
            int(cents) if cents is not None else None)

        pid = _db.create_product(
            conn, album_id, sku,
            name=p.get("name") or sku,
            price_base_cents=base_cents,
            category=p.get("category") or "",
            spec=p.get("spec") if isinstance(p.get("spec"), dict) else {},
        )
        if not visible:
            conn.execute(
                "UPDATE products SET price_visible = 0 WHERE id = ?", (pid,)
            )
        if p.get("pricing_mode") == "lump_sum":
            _db.update_product_pricing(conn, pid, {
                "pricing_mode": "lump_sum", "lump_type": p.get("lump_type") or "fixed",
                "lump_price_cents": int(cents) if cents is not None else None,
                "lump_min_cents": p.get("lump_min_cents"), "lump_max_cents": p.get("lump_max_cents"),
                "lump_note": str(p.get("lump_note") or "")})
        stats["products"] += 1

        for v in variants:
            code = (v.get("code") or "").strip()
            if not code:
                continue
            vcents = v.get("price_cents")
            vspec = v.get("spec")
            # 包里 spec 已解算成具体表。写成 {} 表示「这个型号显式没有参数」，
            # 写成 None 才是「跟随产品级」。这里无法区分，统一按
            # 「有自己的完整表」写入 —— 视觉结果与包内一致。
            vid = _db.create_variant(
                conn, pid, code,
                price_base_cents=int(vcents) if vcents is not None else None,
                spec=vspec if isinstance(vspec, dict) else {},
            )
            if not bool(v.get("show_price", True)):
                conn.execute(
                    "UPDATE product_variants SET price_visible = 0 WHERE id = ?",
                    (vid,),
                )
            stats["variants"] += 1

            for stored in _norm_images(v.get("images")):
                _attach(conn, album_id, pid, stored, blobs, vid, stats, root)

        for stored in _norm_images(p.get("images")):
            _attach(conn, album_id, pid, stored, blobs, None, stats, root)

    # Re-save through branding's validator to preserve image limits, alpha and
    # canonical filenames instead of trusting names supplied by an incoming ZIP.
    for kind in ("cover", "logo"):
        asset = ((album_meta.get("assets") or {}).get(kind))
        if not isinstance(asset, dict):
            continue
        payload = blobs.get(f"__branding_{kind}__")
        if not payload:
            stats["branding_missing"] += 1
            continue
        try:
            info = _branding.save(album_id, str(asset.get("filename") or f"{kind}.png"), payload, kind)
        except _branding.BrandingError:
            stats["branding_missing"] += 1
            continue
        saved_path = _branding.path_of(album_id, info["stored"])
        if created_resources is not None:
            created_resources.append(saved_path)
        _db.set_album_asset(conn, album_id, kind, info["stored"], info["filename"])
        stats["branding_restored"].append(kind)

    # 版本号归零：这是一本全新的画册，还没有打包过。
    # create_product 会把 dirty 置 1，符合「新增即待打包」的语义。
    conn.execute("UPDATE albums SET revision = 0 WHERE id = ?", (album_id,))
    return stats


def _attach(
    conn: sqlite3.Connection,
    album_id: int,
    product_id: int,
    stored: str,
    blobs: dict[str, bytes],
    variant_id: Optional[int],
    stats: dict,
    root: Optional[Path],
) -> bool:
    """
    把一张图挂到产品 / 型号下，返回是否成功。

    必须重新走 images.save()：包里的 stored 是按内容 sha1 算的，
    但新画册的图片目录还没建、缩略图也不存在。直接复制文件会得到
    「大图能看、缩略条全空」的半残状态。
    """
    payload = blobs.get(stored)
    if not payload:
        stats["images_missing"] += 1
        return False
    try:
        info = _images.save(album_id, f"{stored}.jpg", payload, root=root)
    except _images.ImageError:
        stats["images_missing"] += 1
        return False

    iid = _db.add_image(
        conn, album_id, product_id,
        info["filename"], info["stored"],
        info["ext"], info["width"], info["height"], info["bytes"],
        variant_id=variant_id,
    )
    # iid 为 None = 同一归属下已有同一张图（内容相同），不算缺失
    if iid is not None:
        stats["images"] += 1
    return True


def unpack_file(
    conn: sqlite3.Connection,
    path: Path,
    name_override: str = "",
    root: Optional[Path] = None,
    *,
    tag_resolutions: Optional[dict] = None,
    expected_tag_fingerprint: Optional[str] = None,
) -> dict:
    """
    一步到位：读包 → 落库。整个动作在一个事务里，失败全回滚。

    回滚的必要性：导入一本 300 张图的画册要几秒，中途某个产品型号重复
    就会抛错。不包事务的话，库里留下一本「只有一半产品」的画册，
    用户既不敢用也不敢删（删了图也删不干净）。
    """
    from .album_archive import is_archive, restore_archive
    if is_archive(path):
        return restore_archive(conn, path, name_override, root, tag_resolutions, expected_tag_fingerprint)
    data, blobs = read_pack(path)

    created_resources: list[Path] = []
    try:
        with _db.transaction(conn):
            stats = import_pack(conn, data, blobs, name_override, root, created_resources)
    except Exception:
        for resource in reversed(created_resources):
            resource.unlink(missing_ok=True)
        raise

    stats["warnings"] = _warnings(data, stats)
    return stats


def _warnings(data: dict, stats: dict) -> list[dict]:
    """
    如实告知用户这次导入损失了什么。

    这些不是异常，是格式边界（见模块文档）。但必须逐条摆出来 ——
    用户以为「导入 = 完整恢复」时，最容易在加价率上出错：
    他导入后按老习惯改了产品价，却不知道规则已经变成 0%，
    打出去的包价比原来低了一截。
    """
    out: list[dict] = [
        {"code": "NO_RULE",
         "message": "册级加价率未随包传递（分享包从不包含它），已记为 0%；"
                    "包内终价已原样存为录入价，价格数字不变"},
        {"code": "SPEC_FLATTENED",
         "message": "型号参数已解算成具体表，导入后不再跟随产品级参数"},
        {"code": "VIEWER_RES",
         "message": "图片为查看器尺寸（长边 1400），原图不会恢复"},
    ]
    if stats.get("images_missing"):
        out.append({
            "code": "IMAGES_MISSING",
            "message": f"{stats['images_missing']} 张图在包里找不到或已损坏，未导入",
        })
    if stats.get("branding_missing"):
        out.append({
            "code": "BRANDING_MISSING",
            "message": f"{stats['branding_missing']} 个封面或 Logo 文件缺失或无法读取，未导入",
        })
    if stats.get("skipped_products"):
        out.append({
            "code": "SKU_EMPTY",
            "message": f"{stats['skipped_products']} 个产品没有型号，已跳过",
        })
    if stats.get("duplicate_skus"):
        out.append({
            "code": "SKU_DUPLICATE",
            "message": "包内型号重复，已跳过："
                       + "、".join(stats["duplicate_skus"][:5]),
        })
    return out
