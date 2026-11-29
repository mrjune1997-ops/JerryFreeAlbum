"""
打包：可交互分享包（方案 C）。

为什么是 HTML 包而不是 PDF
--------------------------
本项目的价格模型是「录入价=真价，外币折算=按牌价实时换算的投影」。
PDF 一旦生成，价格就被烤死了，客户三天后打开看到的还是那天的数，
这跟「外币折算永远随牌价浮动」的设计直接矛盾。
所以产出是一个自包含的 HTML 查看器：
  - 双击即开，不需要装软件、不需要服务器
  - 外币折算按打开时的牌价算；离线打不开牌价时退回包内快照，并明确标注快照时间
  - 包里另存一份 rates.json，任何页面都能独立复原当时的口径

产出结构（zip 内）
------------------
  <画册名>_r<版本>/index.html    自包含查看器，数据内联
  <画册名>_r<版本>/rates.json    牌价快照，含每币种实际用了哪个字段
  <画册名>_r<版本>/README.txt    给客户的一句话说明

体积只算 zip 的实际字节数，不接受前端上报 —— 那是天然的谎报来源。
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import zipfile
from pathlib import Path
from typing import Optional

from . import branding as _branding
from . import db as _db
from . import images as _images
from . import pricing as _pricing
from .price_engine import CODE_TO_CN, resolve_rate

# 定价规则只有一个实现，在 pricing.py。这里保留旧名字是给既有调用方与测试用，
# 新代码请直接 import pricing.final_cents。
final_price_cents = _pricing.final_cents

from .paths import asset_dir as _asset_dir, data_root as _data_root

ASSETS_DIR = _asset_dir()
VIEWER_TEMPLATE = ASSETS_DIR / "viewer.html"
PACKS_DIR = _data_root() / "packs"

DATA_PLACEHOLDER = "/*__PACK_DATA__*/{}"

# Windows 文件名禁用字符；画册名是用户随手起的，必须清洗
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class PackError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def safe_name(name: str, fallback: str = "画册") -> str:
    s = _BAD_NAME.sub("_", (name or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:60] or fallback


def convert_table(rows_by_cn: dict, field: str = "cash_buy") -> dict:
    """
    把中行原始行投影成 {币种代码: {rate, field, note}}，只保留真能换算的。

    这一层刻意放在服务端：打包时算一次、写进包里，客户端刷新牌价时也调同一个
    投影接口。两边各写一份回退链，早晚会分叉成两个价。
    """
    out: dict[str, dict] = {}
    notes: dict[str, str] = {}
    for code, cn in CODE_TO_CN.items():
        if code == "CNY":
            continue
        row = rows_by_cn.get(cn)
        if row is None:
            continue
        rate, used, note = resolve_rate(row, preferred=field)
        if rate is None:
            continue
        out[code] = {"rate": round(float(rate), 4), "field": used}
        if note:
            notes[code] = note
    return {"rows": out, "notes": notes}


def _variant_item(v: dict, rule: float, prod_spec: dict, vimap: dict) -> dict:
    """
    型号进包的一条。

    「型号没填价就按录入价统一」—— 这一条有两种读法，必须选对：

      读法 A（错）：型号缺价 → 回落到**该型号自己的录入价**。
         可是型号自己就是没填价，没有「自己的录入价」可用，
         回落等于原地打转。

      读法 B（对，本次实现）：型号缺价 → 回落到**产品级录入价**，
         也就是用户在这一款产品上填的那个统一价格。
         这正是「细分了型号之后，没逐个填报价，就按录入价统一」的意思。

    实现放在这里而不是 pricing.variant_final：variant_final 是纯函数，
    只认型号自己的两个字段，让它在缺价时去读产品级价格需要额外传参，
    会把「定价只有一个实现」这条边界弄脏。落包是唯一需要这条回落的位置。

    统一前要先看这个产品**是否真的逐型号定价**：如果所有型号都没价、
    产品级有价，那就是「一个价格管所有型号」，全部按产品价；
    如果只有部分型号有价，那缺价的那几个按产品价填 —— 不填的话
    客户看到的是 H4 有价、H7 询价，会以为 H7 不卖。
    """
    v_owned = _pricing.final_cents(
        v.get("price_base_cents"), v.get("price_override_cents"), rule)
    # 型号自己没有终值时才回落；产品级终值已含册级规则，不要再乘一遍
    if v_owned is None:
        v_owned = _pricing.final_cents(
            v.get("_product_base_cents"), v.get("_product_override_cents"), rule)

    visible = bool(v["price_visible"])
    price = v_owned if visible else None
    return {
        "code": v["code"],
        # 型号显示名（1.2.0）。空串表示没设，查看器只显示 code。
        "name": v.get("name") or "",
        "price_cents": price,
        "show_price": visible,
        # 型号级的询价标记：既没自己的价、也没产品价可回落，才是真询价
        "inquiry": price is None and visible,
        # 只有当价格是回落的、不是自己填的，才标出来，
        # 让查看器可以加一句「同价」而不是让客户以为每个型号都单独谈过。
        "price_fallback": (v_owned is not None
                           and _pricing.final_cents(
                               v.get("price_base_cents"),
                               v.get("price_override_cents"), rule) is None),
        # 型号自己的参数已经按「跟随产品级 / 自己的表」解算过，
        # 查看器直接展示，不必再懂继承规则。
        "spec": _db.effective_spec(prod_spec, v.get("spec")),
        # 型号图只有挂在该型号下的那些；产品图仍然挂产品上。
        "images": [{"stored": i["stored"]} for i in vimap.get(int(v["id"]), [])],
    }


def collect(
    conn: sqlite3.Connection,
    album_id: int,
    rate_field: str = "cash_buy",
    rates_payload: Optional[dict] = None,
    refresh_url: str = "",
) -> dict:
    """
    组装要写进包里的全部数据。不碰文件系统，便于单测。
    """
    album = _db.album_summary(conn, album_id)
    products = _db.list_prices(conn, album_id)   # 已带 final_cents / unpriced

    # 缺价不再拒绝出包 —— 改为标记「询价」。
    #
    # 这里原来有一条 `raise PackError("PACK_UNPRICED")`。它守着一条过强的
    # 不变量：「一份画册里每个产品都必须有价」。这条不变量在 B2B 询盘里
    # 根本不成立：几十款灯、客户只看中两三款，其余本来就该「询价」。
    # 旧规则的实际后果是用户被迫给没谈的款随便填个价，
    # 于是发出去的目录里满是假价 —— 比显示「询价」更糟。
    #
    # 现在：缺价产品照常进包，price_cents 写 null，inquiry 写 true。
    # 查看器与所有单据看到 inquiry 就渲染成「询价」，不再显示 ¥0.00。
    inquiry_count = sum(1 for p in products if p["unpriced"])

    items = []
    imap = _db.image_map(conn, album_id)
    vimap = _db.variant_image_map(conn, album_id)
    rule = album["rule_percent"]

    for p in products:
        variants = p.get("variants") or []
        prod_spec = p.get("spec") or {}

        # 型号缺价时回落用。挂在型号 dict 上而不是给 _variant_item 加参数：
        # 那会把「型号不知道自己属于哪个产品」这条边界弄乱 —— 而型号在
        # 库里确实只存自己的价，产品级价格是另一张表的事。
        # 用 _ 前缀表示这是本函数内部临时挂的派生字段，不落库、不对外。
        if variants:
            for v in variants:
                v["_product_base_cents"] = p.get("price_base_cents")
                v["_product_override_cents"] = p.get("price_override_cents")

        # 隐藏价的产品：连数值都不许进包。
        # 查看器虽然按 show_price 不渲染，但数据是明文内联在 index.html 里的，
        # 客户右键查看源码就能读到 —— 「界面上没显示」不等于「没有泄露」。
        # 所以这里直接把价格写成 null，而不是靠渲染层遮挡。
        visible = bool(p["price_visible"]) and bool(album.get("show_price", True))
        # 缺价 → 询价。两件事要分开：
        #   show_price  客户能不能看到金额（册级/单品的隐藏开关）
        #   inquiry     这款本来就没定价，谁看都是「询价」
        # 混成一个布尔值会出错：隐藏了价格的有价款不是「询价」，
        # 而没定价的产品即使 show_price=true 也没有金额可显示。
        inquiry = bool(p["unpriced"])
        packed_variants = [_variant_item(v, rule, prod_spec, vimap) for v in variants]
        if p.get("pricing_mode") == "lump_sum":
            for variant in packed_variants:
                variant.update(price_cents=None, show_price=False, inquiry=False)
        items.append({
            "sku": p["sku"] or "",
            "name": p["name"] or p["sku"] or "未命名产品",
            # 品类也带上：它不敏感，却是画册分组和「按品类套规则」的依据。
            # 少这一个字段，分享包反向导入后所有产品都会掉进「无品类」，
            # 用户得重新按文件夹名一个个补。
            "category": p.get("category") or "",
            "pricing_mode": p.get("pricing_mode", "per_variant"),
            "lump_type": p.get("lump_type"),
            "lump_note": p.get("lump_note", ""),
            "lump_min_cents": _db._pricing.final_cents(p.get("lump_min_cents"), None, rule) if visible else None,
            "lump_max_cents": _db._pricing.final_cents(p.get("lump_max_cents"), None, rule) if visible else None,
            "price_text": p.get("price_text") if visible else None,
            # 终价与「起价」都由 pricing 算好，这里只搬运，不再自己乘百分比
            "price_cents": (p["final_cents"]
                            if (visible and not inquiry) else None),
            "show_price": visible,
            # 询价标记要独立跟着走。查看器靠它决定渲染「询价」还是「—」，
            # 手机端靠它决定是不是要显示报价入口。
            "inquiry": inquiry,
            "spec": prod_spec,
            # 型号逐条带上：分享包和手机端要能列出 H1/H4/H11 各自多少钱，
            # 只给一个「起价」等于把明细吞掉了。
            "variants": packed_variants,
            # 这里只给 stored，落盘路径由 build() 拼 —— collect 不碰文件系统
            "images": [{"stored": i["stored"]} for i in imap.get(int(p["id"]), [])],
        })

    rates = convert_table((rates_payload or {}).get("by_cn", {}), rate_field)

    return {
        "album": {
            "name": album["name"],
            "base_currency": album["base_currency"],
            "revision": album["revision"],
            "product_count": len(items),
            # 用定价状态计数，不用 price_cents 是否为空 ——
            # 隐藏价产品的 price_cents 现在是刻意清空的（防泄漏），
            # 拿它计数会把「有价但不对客户展示」误算成「未定价」。
            "priced_count": sum(1 for p in products if not p["unpriced"]),
            # 品牌资源跟随分享包迁移。只写相对路径和原文件名，绝不暴露本机数据目录。
            "assets": {
                kind: ({"path": f"branding/{asset['stored']}", "filename": asset["filename"]}
                       if asset["stored"] else None)
                for kind, asset in _db.get_album_assets(conn, album_id).items()
                if kind in ("cover", "logo")
            },
        },
        "rate": {
            "fetched_at": (rates_payload or {}).get("fetched_at", ""),
            "field": rate_field,
            "currency_count": len(rates["rows"]),
            "rows": rates["rows"],
            "notes": rates["notes"],
        },
        "refresh_url": refresh_url,
        "products": items,
        "generated_at": _now(),
    }


def _now() -> str:
    from datetime import datetime
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _json_for_script(obj) -> str:
    """
    内联进 <script> 的 JSON 必须把 `</` 转义，否则产品名里出现
    "</script>" 会把脚本提前截断，整个包变成白屏。
    """
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def render_viewer(data: dict) -> str:
    if not VIEWER_TEMPLATE.exists():
        raise PackError("NO_TEMPLATE", f"缺少查看器模板 {VIEWER_TEMPLATE}")
    tpl = VIEWER_TEMPLATE.read_text(encoding="utf-8")
    if DATA_PLACEHOLDER not in tpl:
        raise PackError("BAD_TEMPLATE", "查看器模板里找不到数据占位符")
    return tpl.replace(DATA_PLACEHOLDER, _json_for_script(data), 1)


def _write_readme(target: Path, data: dict) -> None:
    album = data["album"]
    rate = data["rate"]
    ts = rate["fetched_at"] or "未同步"
    img_n = sum(len(p["images"]) for p in data["products"])
    lines = [
        f"{album['name']}",
        "=" * 40,
        "",
        "打开方式",
        "  双击同目录下的 index.html，用浏览器（Chrome / Edge / Safari 均可）打开。",
        "  不需要联网，不需要安装任何软件。",
        "  图片在 images 文件夹里，移动时请把整个文件夹一起拷走。",
        "",
        f"报价币种    {album['base_currency']}",
        f"产品数量    {album['product_count']} 项",
        f"产品图片    {img_n} 张",
        f"画册版本    r{album['revision']}",
        f"打包时间    {data['generated_at']}",
        "",
        "关于两个价格",
        "  主价格 —— 我方报价，币种固定，不随汇率变动。",
        "  对比价 —— 按中国银行牌价折算，仅供参考；折算口径为现汇买入价，",
        "            该币种未公布现汇买入价时依次回退到现钞买入价、中间价。",
        f"  包内牌价快照时间  {ts}",
        "",
        "  页面右上角可切换对比币种；若本机运行着报价服务，点「刷新牌价」",
        "  可取到最新牌价，状态栏会显示实际取价时间。",
        "",
        "  牌价变动会导致对比价与主价格的比例发生变化，这是正常现象。",
    ]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(
    conn: sqlite3.Connection,
    album_id: int,
    rate_field: str = "cash_buy",
    rates_payload: Optional[dict] = None,
    refresh_url: str = "",
    out_root: Optional[Path] = None,
) -> dict:
    """
    生成分享包，返回落盘信息。调用方负责决定是否 mark_packed。

    同版本重复打包会覆盖同名目录，保证幂等 —— 否则每点一次打包就多一份
    90MB 的目录，用户磁盘很快撑爆。
    """
    data = collect(conn, album_id, rate_field, rates_payload, refresh_url)

    root = Path(out_root) if out_root else PACKS_DIR
    root.mkdir(parents=True, exist_ok=True)

    base = safe_name(data["album"]["name"])
    rev = data["album"]["revision"]
    dirname = f"{base}_r{rev}"
    work = root / dirname
    if work.exists():
        shutil.rmtree(work)
    img_dir = work / "images"
    img_dir.mkdir(parents=True, exist_ok=True)

    # 图片用 <stored>.jpg 平铺，不建产品子目录：
    # zip 里上千层嵌套目录在 Windows 资源管理器里解压会慢到让人以为卡死。
    # 客户看到的是 index.html，图片本来就只是它的素材。
    copied: set[str] = set()
    missing: list[str] = []

    def _copy(stored: str) -> Optional[str]:
        """
        复制一张图进包，返回相对路径；文件缺失返回 None。

        型号图与产品图走同一条路：同一张图可能既挂在产品上又挂在型号上，
        copied 集合保证物理文件只复制一次（包里同名文件只能有一份）。
        """
        src = _images.path_of(album_id, stored, "v")
        if not src.is_file():
            missing.append(stored)
            return None
        if stored not in copied:
            shutil.copyfile(src, img_dir / f"{stored}.jpg")
            copied.add(stored)
        return f"images/{stored}.jpg"

    for p in data["products"]:
        rels: list[str] = []
        for im in p["images"]:
            rel = _copy(im["stored"])
            if rel:
                rels.append(rel)
        p["images"] = rels

        # 型号图也要落盘，否则查看器里型号的照片全是空位
        for v in p.get("variants") or []:
            vrels: list[str] = []
            for im in v.get("images") or []:
                rel = _copy(im["stored"])
                if rel:
                    vrels.append(rel)
            v["images"] = vrels

    # 封面与品牌 Logo 使用透明友好的独立格式，不经 images.save() 转码。
    # 记录存在而文件缺失时停止生成，避免交付一个看似成功却丢品牌的包。
    for kind, asset in (data["album"].get("assets") or {}).items():
        if kind not in ("cover", "logo") or not asset:
            continue
        rel = asset.get("path") or ""
        stored = Path(rel).name
        src = _branding.path_of(album_id, stored)
        if not rel.startswith("branding/") or "/" in rel[len("branding/"):]:
            raise PackError("BAD_BRANDING_PATH", f"{kind} 资源路径无效")
        if not src.is_file():
            raise PackError("PACK_BRANDING_MISSING", f"画册{kind}文件不存在，未生成分享包")
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)

    html = render_viewer(data)
    (work / "index.html").write_text(html, encoding="utf-8")
    (work / "rates.json").write_text(
        json.dumps({
            "fetched_at": data["rate"]["fetched_at"],
            "field": data["rate"]["field"],
            "rows": data["rate"]["rows"],
            "notes": data["rate"]["notes"],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_readme(work / "README.txt", data)

    zip_path = root / f"{dirname}.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(work.rglob("*")):
            if f.is_file():
                z.write(f, f"{dirname}/{f.relative_to(work).as_posix()}")

    size = zip_path.stat().st_size
    # 型号图也算进图数：用户看到的「包里有多少张图」应该等于实际落盘的张数，
    # 只算产品图会让带型号图的画册少报一半。
    image_count = (sum(len(p["images"]) for p in data["products"])
                   + sum(len(v.get("images") or [])
                         for p in data["products"]
                         for v in p.get("variants") or []))
    return {
        "album_id": album_id,
        "revision": rev,
        "dirname": dirname,
        "dir": str(work),
        "zip": str(zip_path),
        "zip_name": zip_path.name,
        "size_bytes": size,
        "product_count": data["album"]["product_count"],
        "priced_count": data["album"]["priced_count"],
        "image_count": image_count,
        "missing_images": len(missing),
        "base_currency": data["album"]["base_currency"],
        "rate_fetched_at": data["rate"]["fetched_at"],
        "currencies": data["rate"]["currency_count"],
        "data": data,
    }


def find_pack(album_id: int, revision: int, out_root: Optional[Path] = None) -> Optional[Path]:
    root = Path(out_root) if out_root else PACKS_DIR
    if not root.exists():
        return None
    hits = sorted(root.glob(f"*_r{revision}.zip"),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    return hits[0] if hits else None
