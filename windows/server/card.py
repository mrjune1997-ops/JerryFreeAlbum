"""
产品分享卡片（长图）渲染。

为什么由后端用 PIL 画，而不是前端 canvas / html2canvas
------------------------------------------------------
四个理由，按重要性排：

1. **两端口径必须一致。** Windows 端「生成长图」弹存储位置，App 端存手机相册。
   如果前端画，Android 那边得靠 WebView 截屏 —— 各家 WebView 的
   devicePixelRatio 与抗锯齿策略不同，同一个产品在电脑上和手机上
   出来的图不一样，客户对比两次会觉得价格/参数被改过。

2. **高度不可控。** 一个产品带 8 张详情图 + 14 行参数，canvas 在部分
   浏览器上 16384px 就被静默截断（不报错，只是少画一半）。PIL 没有这个限制。

3. **主题跟系统。** 需求要求「白色主题时是白色，暗色主题时是暗色」。
   画图这件事在服务端做，主题就只是一个参数；在前端做则要依赖
   localStorage，而 App 端「跟随系统」读的是系统设置，两边又分叉了。

4. **文字排版。** 中文在 canvas 上依赖系统已加载的字体，字体没就位时
   首帧渲染出豆腐块（再重绘才行）。PIL 一次画定。

为什么不用 HTML 模板 + 现成渲染器
-------------------------------
项目里已经有 quote.py 用 HTML 出单 —— 那是因为**报价单要能打印、要能转发**。
分享卡片只有「看」和「存」两个用途，一个 PNG 最省事，客户在微信里
点开就是图，不用等他点「打开浏览器」。

坐标系
------
所有像素都是 2 倍图（retina）：画布按 2× 出，PNG 里不写 DPI，
客户端按自身密度缩放。这样「看起来清楚」与「文件别太大」能兼顾。
"""
from __future__ import annotations

import io
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from . import branding as _branding
from . import contacts as _contacts
from . import images as _images
from .export_locale import Draw, localized, tr
from .export_view import customer_rows, translate_values
from .export_view import selection as selection_view

# ------------------------------------------------------------------ 尺寸

#: 输出宽度（2 倍图）。1240 是微信/WhatsApp 里既不清楚也不糊的常见宽度。
W = 1240

PAD = 56                     # 页面左右留白
GAP = 28                     # 区块间距
RADIUS = 20

#: 主题两套调色。命名按「用途」而不是「颜色」，改配色只改值。
THEMES = {
    "light": {
        "bg": (242, 242, 245),
        "card": (255, 255, 255),
        "card_2": (250, 250, 252),
        "text": (29, 29, 31),
        "text_2": (110, 110, 115),
        "text_3": (161, 161, 166),
        # 图片区底色：与卡片同色。需求「白色主题时是白色」——
        # 这里刻意不铺纯白以外的任何色，因为产品图常自带白底，
        # 铺一层灰会让图看起来像贴在一块补丁上。
        "img_bg": (255, 255, 255),
        "line": (0, 0, 0, 18),
        "accent": (0, 113, 227),
        "accent_soft": (232, 242, 253),
        "chip": (244, 244, 246),
    },
    "dark": {
        "bg": (22, 22, 24),
        "card": (32, 32, 35),
        "card_2": (39, 39, 43),
        "text": (245, 245, 247),
        "text_2": (168, 168, 173),
        "text_3": (120, 120, 126),
        # 暗色主题下产品图背景也跟着暗。这是需求第 4 条的核心：
        # 客户在深色界面上看到的产品图不该是一块刺眼的白砖。
        "img_bg": (26, 26, 29),
        "line": (255, 255, 255, 22),
        "accent": (10, 132, 255),
        "accent_soft": (26, 44, 69),
        "chip": (48, 48, 52),
    },
}

#: 字体候选。Windows 自带 msyh（微软雅黑），macOS 走 PingFang，
#: Linux 兜底 Noto / 文泉驿。全都没有时退回 PIL 内置位图字体 ——
#: 中文会变方块，但至少图能出、能看见布局，不至于整条链路报错。
_FONT_CANDIDATES = (
    ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc"),
    ("C:/Windows/Fonts/msyh.ttf", "C:/Windows/Fonts/msyhbd.ttf"),
    ("/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/PingFang.ttc"),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
     "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc"),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
     "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
     "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
)

_font_cache: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _font(size: int, bold: bool = False):
    """按字号取字体。缓存起来 —— 一张图要画几十段文字，每次开文件很慢。"""
    key = (size, bold)
    if key in _font_cache:
        return _font_cache[key]
    for reg, bd in _FONT_CANDIDATES:
        p = bd if bold else reg
        for cand in (p, reg):
            if cand and Path(cand).is_file():
                try:
                    f = ImageFont.truetype(cand, size)
                    _font_cache[key] = f
                    return f
                except OSError:
                    continue
    f = ImageFont.load_default()
    _font_cache[key] = f
    return f


_SYMBOL = {
    "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CNY": "¥",
    "HKD": "HK$", "AUD": "A$", "CAD": "C$", "SGD": "S$", "TWD": "NT$",
    "KRW": "₩", "THB": "฿", "CHF": "CHF ",
}


def money(cents: Optional[int], currency: str = "CNY") -> str:
    """与前端 fmtMoney / quote.money 同一套写法。None 是「询价」的调用方责任。"""
    if cents is None:
        return "询价"
    v = int(cents) / 100.0
    return f"{_SYMBOL.get(currency, currency + ' ')}{v:,.2f}"


# ------------------------------------------------------------------ 排版工具

def _tw(draw: ImageDraw.ImageDraw, s: str, font) -> int:
    """单行文本宽度。用 textlength 而不是 getbbox —— 后者对空格和
    行尾字符的处理在旧版 PIL 上不一致。"""
    s = tr(s)
    try:
        return int(draw.textlength(s, font=font))
    except AttributeError:                     # Pillow < 8
        return draw.textsize(s, font=font)[0]


def _wrap(draw: ImageDraw.ImageDraw, s: str, font, max_w: int) -> list[str]:
    """
    按像素宽度折行。中文没有空格分词，逐字断；英文按词断。

    不能直接按字符数折 —— 等宽假设在混排（「H4-6000K 远近光」）下会
    在行尾留一大片空白，看起来像排版坏了。
    """
    s = (s or "").strip()
    s = tr(s)
    if not s:
        return []
    if "\n" in s or "\r" in s:
        result = []
        for part in s.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            result.extend(_wrap(draw, part, font, max_w) or [""])
        return result
    lines: list[str] = []
    cur = ""
    # 先按「汉字 / 非汉字词」切成最小可断单元
    tokens = re.findall(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]|[^\s\u4e00-\u9fff]+|\s+", s)
    tokens = [piece for token in tokens for piece in (list(token) if _tw(draw, token, font) > max_w else [token])]
    for t in tokens:
        cand = cur + t
        if _tw(draw, cand, font) <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur.rstrip())
            cur = t.lstrip()
    if cur.strip():
        lines.append(cur.rstrip())
    return lines


def _round_rect(draw, box, r, fill=None, outline=None, width=1):
    """PIL 的 rounded_rectangle 在 9.2 之后才有；这里统一走一个函数，
    免得项目在旧 Pillow 上炸掉。"""
    try:
        draw.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)
    except AttributeError:                     # pragma: no cover
        draw.rectangle(box, fill=fill, outline=outline, width=width)


def _alpha_layer(size):
    return Image.new("RGBA", size, (0, 0, 0, 0))


# ------------------------------------------------------------------ 数据整理

def _product_payload(conn: sqlite3.Connection, product_id: int) -> dict:
    """
    一张卡片需要的全部数据：产品、型号、图、身份、LOGO。

    刻意不返回「已渲染的 HTML」之类中间形态 —— 渲染层只吃数据，
    这样以后要出 PDF 或 Word 版时还能复用。
    """
    from . import db as _db

    p = _db.get_product(conn, product_id)
    album = _db.get_album(conn, int(p["album_id"]))
    aid = int(p["album_id"])
    rule = float(album.rule_percent or 0)
    cur = album.base_currency
    show_price = bool(album.show_price)

    variants = _db.list_variants(conn, product_id)
    imgs = _db.image_map(conn, aid).get(product_id, [])
    vimap = _db.variant_image_map(conn, aid)

    # 产品级没图时用型号图兜底。一个产品把图全挂在型号上是常态
    # （每个接口一张实拍），只认产品级图会让这类产品分享出去是一张空白卡。
    if not imgs:
        for v in variants:
            vi = vimap.get(int(v["id"])) or []
            if vi:
                imgs = vi
                break

    from . import pricing as _pricing
    # is_unpriced 要带 variants 一起判 —— 它的语义是「有没有一个客户能看到的
    # 金额」，而这个判断必须看型号。只传 p 会走「无型号」分支，
    # 把「型号都没价但产品级有价」误判成询价。
    probe = dict(p)
    probe["variants"] = variants
    unpriced = _pricing.is_unpriced(probe)

    base = p.get("price_base_cents")
    over = p.get("price_override_cents")
    final = (_pricing.product_final(p, rule) if p.get("pricing_mode") == "lump_sum"
             else _pricing.final_cents(base, over, rule))

    var_rows = []
    for v in variants:
        vb, vo = v.get("price_base_cents"), v.get("price_override_cents")
        vfinal = _pricing.final_cents(vb, vo, rule)
        # fallback 的判据必须是「型号自己有没有填价」，不能是
        # 「算出来的金额等不等于产品价」—— H4 单独填了 1280、产品级也是 1280 时，
        # 金额相等但这不是回落，标「按录入价」会让客户以为这个型号没单独立价。
        has_own = (vb is not None or vo is not None)
        fallback = False
        # 型号自己没价 → 按产品的录入价统一（需求第 2 条）。
        # 产品也没价 → 询价。这两种情况的显示完全不同，必须区分。
        if vfinal is None and final is not None:
            vfinal = final
            fallback = not has_own
        var_rows.append({
            "code": v.get("code") or "",
            "name": v.get("name") or "",
            "price_cents": vfinal if show_price else None,
            "fallback": fallback and show_price,
            "inquiry": vfinal is None and show_price,
            "images": vimap.get(int(v["id"])) or [],
        })

    prof = _db.default_profile(conn)
    logo_stored = _db.album_asset_flag(conn, aid, "logo")

    return {
        "product": p,
        "album": album,
        "currency": cur,
        "final_cents": final if show_price else None,
        "show_price": show_price,
        "inquiry": (unpriced or final is None) and show_price,
        "variants": var_rows,
        "images": imgs,
        "profile": prof,
        "logo_stored": logo_stored,
        "aid": aid,
    }


def _load_img(path: Path, max_w: int = 0) -> Optional[Image.Image]:
    """读图。坏图返回 None 而不是抛 —— 一张图坏了不该让整张卡片失败。"""
    try:
        if not path.is_file():
            return None
        im = Image.open(path)
        im.load()
        if max_w and im.width > max_w:
            ratio = max_w / im.width
            im = im.resize((max_w, max(1, int(im.height * ratio))), Image.LANCZOS)
        return im
    except Exception:                          # noqa: BLE001  坏文件/不支持格式
        return None


# ------------------------------------------------------------------ 渲染

@localized
def render_product_card(
    conn: sqlite3.Connection,
    product_id: int,
    theme: str = "light",
    show_profile: bool = True,
    currency: str | None = None,
) -> Image.Image:
    """
    单个产品的分享长图。

    版式（自上而下）：
      表头   LOGO + 品牌名            右：身份署名
      主图   产品首图（大图，居中留白）
      正文   产品名 / 型号 / 品类 / 参数表
      型号   各型号与价格（有型号时才出这一块）
      页脚   生成时间 + 画册名
    """
    data = _prepare_payload(conn, product_id, currency)
    return _render(data, theme, show_profile, multi=False)


@localized
def render_multi_card(
    conn: sqlite3.Connection,
    product_ids: list[int],
    theme: str = "light",
    show_profile: bool = True,
    title: str = "",
    currency: str | None = None,
) -> Image.Image:
    """
    多个产品的长图（需求：产品管理页多选生成长图分享给客户）。

    与单产品卡片的差别只在「正文区」：每行一个产品，左侧小图 +
    右侧名称/型号/价格。不做法式拼贴 —— 客户拿这张图是为了比价和选货，
    信息密度比美观重要。
    """
    if not product_ids:
        raise ValueError("至少选一个产品")
    payloads = [_prepare_payload(conn, int(pid), currency) for pid in product_ids]
    title = tr(title)
    return _render_multi(payloads, theme, show_profile, title)


def _render(data: dict, theme: str, show_profile: bool, multi: bool) -> Image.Image:
    C = THEMES.get(theme) or THEMES["light"]
    p = data["product"]
    cur = data["currency"]
    inner_w = W - PAD * 2

    # ---- 先量高度，再建画布 ----
    # PIL 只能往已存在的画布上画，不能「先画再裁」。所以整页分两趟：
    # 第一趟用同样规则算高，第二趟才真画。两趟共用同一批排版函数
    # （_wrap / _tw），否则一定出现「算的和画的差 20px」。
    h = _measure(data, C, show_profile, inner_w)
    canvas = Image.new("RGB", (W, h), C["bg"])
    draw = _draw(canvas, "RGBA")

    y = _paint_header(canvas, draw, data, C, show_profile, inner_w)
    if not multi:
        y = _paint_hero(canvas, draw, data, C, y, inner_w)
        y = _paint_body(canvas, draw, data, C, y, inner_w)
        y = _paint_variants(canvas, draw, data, C, y, inner_w)
    y = _paint_footer(canvas, draw, data, C, y, inner_w)
    return canvas


def _render_multi(payloads: list[dict], theme: str, show_profile: bool,
                  title: str) -> Image.Image:
    C = THEMES.get(theme) or THEMES["light"]
    inner_w = W - PAD * 2
    h = _measure_multi(payloads, C, show_profile, inner_w, title)
    canvas = Image.new("RGB", (W, h), C["bg"])
    draw = _draw(canvas, "RGBA")
    y = _paint_header(canvas, draw, payloads[0], C, show_profile, inner_w,
                      subtitle=title or f"产品清单 · {len(payloads)} 款")
    y = _paint_multi_rows(canvas, draw, payloads, C, y, inner_w)
    y = _paint_footer(canvas, draw, payloads[0], C, y, inner_w)
    return canvas


# ---------------------------------------------------------------- 表头

HEAD_H = 132
LOGO_MAX_H = 52
#: 客户 LOGO 也按主 LOGO 的高度画，但可以矮一点 ——
#: 并列时两边等高会显得像「联名」，而实际关系是「我开单给你」。
CLOGO_MAX_H = 44


def _load_logo(aid, stored, max_h, max_w=240):
    """按落盘名加载一张 LOGO 并等比缩到表头高度内。失败返回 None。"""
    if not stored:
        return None
    im = _load_img(_branding.path_of(aid, stored))
    if not im:
        return None
    r = min(1.0, max_h / max(1, im.height), max_w / max(1, im.width))
    im = im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))),
                   Image.LANCZOS)
    return im.convert("RGBA") if im.mode != "RGBA" else im


def _contact_line(profile: dict) -> str:
    """表头里那一行联系方式：「号 (WhatsApp) / 另一个号」。

    单独成函数不是为了复用（只有表头一处用），而是为了**能被断言**：
    号码去重是四个渲染器共用的规则，而画进 PNG 的文字读不回来 ——
    留在 _paint_header 里就只能靠人眼比对截图。
    """
    phone = (profile.get("phone") or "").strip()
    wa = (profile.get("whatsapp") or "").strip()
    out: list[str] = []
    if phone:
        out.append(phone)
    if wa:
        # 手机号与 WhatsApp 常常就是同一串。两个都印会变成
        # 「+86 138… / WA +86 138…」，客户以为要打两个号。
        # 相同时只印一次、补一句 (WhatsApp)：信息没丢，重复没了。
        # 归一规则在 contacts.py —— 与 HTML 报价单、PI 表格共用一份。
        if _contacts.same_number(phone, wa):
            out[0] = phone + " (WhatsApp)"
        else:
            out.append("WA " + wa)
    return " / ".join(out)


def _paint_header(canvas, draw, data, C, show_profile, inner_w,
                  subtitle: str = "") -> int:
    """
    表头：左「主 LOGO + 客户 LOGO」并列，再跟画册名 / 副标题；右身份署名。

    subtitle 是「这一张图是什么」——单产品卡片固定「产品分享」，
    多产品清单用「产品清单 · N 款」或用户自定义的标题。
    它与画册名是两行不同的东西，不能互相覆盖。

    两个 LOGO 都贴左侧并排（`logo_stored` 在左、`custlogo_stored` 在右），
    依据是需求原文「并列 logo（主 logo 在左、客户 logo 在右），
    放在分享表头左侧」：它们同属「这份文件是谁给谁的」这一个语义块。
    客户 LOGO 只在选购单里传（产品分享图没有「买方」这个概念）。
    """
    y = PAD
    logo = _load_logo(data.get("aid"), data.get("logo_stored"), LOGO_MAX_H)
    clogo = _load_logo(data.get("aid"), data.get("custlogo_stored"),
                       CLOGO_MAX_H, max_w=200)

    # 左：主 LOGO + 客户 LOGO 并排，再跟画册名 / 标题
    #
    # 需求原话是「并列 logo（主 logo 在左、客户 logo 在右），
    # 放在分享表头左侧」—— 两个 logo 都属于「这份文件是谁给谁的」，
    # 是同一个语义块，所以要挨在一起；不能一个甩到最右边去，
    # 那样客户会以为客户 LOGO 是另一个无关的角标。
    x = PAD
    if logo is not None:
        cy = y + (LOGO_MAX_H - logo.height) // 2
        canvas.paste(logo, (x, cy), logo)
        x += logo.width + 18
    if clogo is not None:
        # 客户 logo 矮一档并居中，避免两者等高看起来像「联名出品」
        cy = y + (LOGO_MAX_H - clogo.height) // 2
        canvas.paste(clogo, (x, cy), clogo)
        x += clogo.width + 18

    left_width = max(140, int(inner_w * .47) - (x - PAD))
    name_lines = _wrap(draw, _db_safe_album_name(data), _font(30, True), left_width)
    sub_lines = _wrap(draw, subtitle or "产品分享", _font(22), left_width)
    yy = y + 2
    for text in name_lines:
        draw.text((x, yy), text, font=_font(30, True), fill=C["text"])
        yy += 40
    for text in sub_lines:
        draw.text((x, yy), text, font=_font(22), fill=C["text_2"])
        yy += 32
    right_y = y + 2
    for text, size, bold in _header_profile_lines(data, show_profile, inner_w):
        font = _font(size, bold)
        draw.text((W - PAD - _tw(draw, text, font), right_y), text, font=font, fill=C["text"] if bold else C["text_2"])
        right_y += int(size * 1.5)
    y += _header_height(data, show_profile, inner_w, subtitle)
    # 分隔线
    draw.line([(PAD, y), (W - PAD, y)], fill=C["line"], width=2)
    return y + GAP


def _db_safe_album_name(data: dict) -> str:
    """
    表头要显示的册名。

    三种形态都要吃，因为它们真的同时存在：
      * `data["album"]` 是 dict（`selection_detail()` 的返回）；
      * `data["album"]` 是对象（早期产品卡路径传的 Row 包装）；
      * `data["album_name"]` 是平铺的字符串（选购单长图构造 head_data 时用的就是这个）。

    少认一种的后果是「表头第一行空白、顶部一条白带」——
    不报错、不掉数据、单测也照常通过，只有把图调出来看才发现。
    """
    flat = (data.get("album_name") or "").strip()
    if flat:
        return flat
    alb = data.get("album")
    if not alb:
        return ""
    if isinstance(alb, dict):
        return (alb.get("name") or "").strip()
    try:
        return (alb["name"] or "").strip()
    except (TypeError, KeyError, IndexError):
        return (getattr(alb, "name", "") or "").strip()


# ---------------------------------------------------------------- 主图

def _hero_height(data: dict, inner_w: int) -> int:
    """主图高度按首图宽高比算，夹在 320–560 之间。
    太矮看不出产品，太高整张图就只剩一张照片。"""
    imgs = data.get("images") or []
    if not imgs:
        return 0
    first = data["images"][0]
    im = _load_img(_images.path_of(data["aid"], first["stored"], "v"), max_w=inner_w - 64)
    if im is None:
        return 0
    ratio = im.height / max(1, im.width)
    return max(320, min(560, int((inner_w - 64) * ratio) + 64))


def _paint_hero(canvas, draw, data, C, y, inner_w) -> int:
    h = _hero_height(data, inner_w)
    if not h:
        return y
    box = (PAD, y, PAD + inner_w, y + h)
    _round_rect(draw, box, RADIUS, fill=C["img_bg"])
    draw.rectangle(box, outline=C["line"], width=2)

    first = data["images"][0]
    im = _load_img(_images.path_of(data["aid"], first["stored"], "v"), max_w=inner_w - 64)
    if im is not None:
        # 等比缩放后居中。绝不拉伸 —— 灯壳的比例是客户判断型号的依据。
        avail_w, avail_h = inner_w - 64, h - 64
        r = min(avail_w / im.width, avail_h / im.height)
        nw, nh = max(1, int(im.width * r)), max(1, int(im.height * r))
        im = im.resize((nw, nh), Image.LANCZOS).convert("RGB")
        canvas.paste(im, (PAD + (inner_w - nw) // 2, y + (h - nh) // 2))
    return y + h + GAP


# ---------------------------------------------------------------- 正文

def _spec_rows(p: dict) -> list[tuple[str, str]]:
    """参数表。spec 是 JSON 对象（键→值），按插入序展示 ——
    导入模板决定了顺序，改为字典序会把「功率/色温/流明」这类
    有阅读顺序的字段打乱。"""
    spec = p.get("spec") or {}
    out = []
    if isinstance(spec, dict):
        for k, v in spec.items():
            ks = str(k or "").strip()
            vs = str(v if v is not None else "").strip()
            if ks and vs:
                out.append((ks, vs))
    elif isinstance(spec, list):
        for item in spec:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                ks, vs = str(item[0] or "").strip(), str(item[1] or "").strip()
                if ks and vs:
                    out.append((ks, vs))
    return out


SPEC_ROW_H = 46
SPEC_LABEL_W = 200


def _body_height(data: dict, inner_w: int) -> int:
    p = data["product"]
    h = 0
    # 名称
    f_name = _font(40, True)
    h += len(_wrap(_tmp_draw(), p.get("name") or "未命名产品", f_name, inner_w)) * 50 + 10
    # 型号 + 品类小标签
    h += 34
    # 价格块
    h += 76
    # 参数
    rows = _spec_rows(p)
    if rows:
        h += 24 + sum(row[2] for row in _product_spec_layout(rows, inner_w)[1]) + 12
    return h


_tmp = None


def _tmp_draw():
    """量文字宽度要一个 draw 对象。建一个 1×1 画布足够。"""
    global _tmp
    if _tmp is None:
        _tmp = _draw(Image.new("RGB", (1, 1)))
    return _tmp


def _paint_body(canvas, draw, data, C, y, inner_w) -> int:
    p = data["product"]
    cur = data["currency"]

    # 产品名
    f_name = _font(40, True)
    for line in _wrap(draw, p.get("name") or "未命名产品", f_name, inner_w):
        draw.text((PAD, y), line, font=f_name, fill=C["text"])
        y += 50
    y += 10

    # 型号 / 品类 一行小字
    f_meta = _font(22)
    bits = []
    if p.get("sku"):
        bits.append(p["sku"])
    if p.get("category"):
        bits.append(p["category"])
    if bits:
        draw.text((PAD, y), " · ".join(bits), font=f_meta, fill=C["text_3"])
    y += 34

    # 价格：询价时不给数字，也不给 ¥0.00 ——
    # 「0」在报价场景里是一个真实报价，会比「不报价」更糟。
    f_price = _font(48, True)
    price_txt = ("询价" if data["inquiry"] else money(data["final_cents"], cur)) if data.get("show_price", True) else ""
    draw.text((PAD, y), price_txt, font=f_price,
              fill=C["text_2"] if data["inquiry"] else C["accent"])
    if not data["inquiry"] and data.get("show_price", True):
        f_cur = _font(22)
        pw = _tw(draw, price_txt, f_price)
        draw.text((PAD + pw + 12, y + 20), cur, font=f_cur, fill=C["text_3"])
    y += 76

    # 参数表
    rows = _spec_rows(p)
    if rows:
        y += 24
        f_k = _font(24)
        f_v = _font(24)
        label_w, layout = _product_spec_layout(rows, inner_w)
        for i, (keys, values, row_h) in enumerate(layout):
            if i % 2 == 0:
                _round_rect(draw, (PAD, y - 6, PAD + inner_w, y + row_h - 12), 10, fill=C["card_2"])
            for j, text in enumerate(keys):
                draw.text((PAD + 16, y + 4 + j * 30), text, font=f_k, fill=C["text_2"])
            for j, text in enumerate(values):
                draw.text((PAD + label_w, y + 4 + j * 30), text, font=f_v, fill=C["text"])
            y += row_h
        y += 12
    return y + GAP


# ---------------------------------------------------------------- 型号

def _variants_height(data: dict, inner_w: int) -> int:
    vs = data.get("variants") or []
    if not vs:
        return 0
    return 60 + len(vs) * 58 + 16


def _paint_variants(canvas, draw, data, C, y, inner_w) -> int:
    vs = data.get("variants") or []
    if not vs:
        return y
    h = _variants_height(data, inner_w)
    _round_rect(draw, (PAD, y, PAD + inner_w, y + h), RADIUS, fill=C["card"])
    draw.rectangle((PAD, y, PAD + inner_w, y + h), outline=C["line"], width=2)

    f_hd = _font(22, True)
    draw.text((PAD + 20, y + 18), f"可选型号 · {len(vs)} 个", font=f_hd, fill=C["text_2"])

    cur = data["currency"]
    f_code = _font(24)
    f_price = _font(24, True)
    f_note = _font(18)
    yy = y + 56
    for v in vs:
        label = v["code"] or v["name"] or "—"
        if v["name"] and v["name"] != v["code"]:
            label = f"{v['code']} · {v['name']}" if v["code"] else v["name"]
        draw.text((PAD + 20, yy), label, font=f_code, fill=C["text"])

        if not data.get("show_price", True):
            ptxt, pcol = "", C["text"]
        elif v["inquiry"]:
            ptxt = "询价"
            pcol = C["text_3"]
        else:
            ptxt = money(v["price_cents"], cur)
            pcol = C["text"]
        pw = _tw(draw, ptxt, f_price)
        draw.text((PAD + inner_w - 20 - pw, yy), ptxt, font=f_price, fill=pcol)

        # 型号缺价回落产品价时标注来源 —— 否则客户以为这个型号单独报过价
        if v["fallback"]:
            note = "按录入价"
            nw = _tw(draw, note, f_note)
            draw.text((PAD + inner_w - 28 - pw - nw, yy + 6), note,
                      font=f_note, fill=C["text_3"])
        yy += 58
    return y + h + GAP


# ---------------------------------------------------------------- 多产品行

#: 多产品清单每行的节距与缩略图边长。
#: 必须满足 MTHUMB + 上下留白（各 20） ≤ MROW_H - 24（卡片本身的高度），
#: 否则缩略图会探出卡片底边，看起来像一块贴在行外的白砖。
MROW_H = 212
MTHUMB = 148


def _paint_multi_rows(canvas, draw, payloads, C, y, inner_w) -> int:
    f_name = _font(28, True)
    f_meta = _font(20)
    f_price = _font(30, True)
    for d in payloads:
        p = d["product"]
        _round_rect(draw, (PAD, y, PAD + inner_w, y + MROW_H - 24), RADIUS, fill=C["card"])
        draw.rectangle((PAD, y, PAD + inner_w, y + MROW_H - 24), outline=C["line"], width=2)

        # 缩略图
        tx, ty = PAD + 20, y + 20
        _round_rect(draw, (tx, ty, tx + MTHUMB, ty + MTHUMB), 12, fill=C["img_bg"])
        imgs = d.get("images") or []
        if imgs:
            im = _load_img(_images.path_of(d["aid"], imgs[0]["stored"], "t"),
                           max_w=MTHUMB)
            if im is not None:
                r = min(MTHUMB / im.width, MTHUMB / im.height)
                nw, nh = max(1, int(im.width * r)), max(1, int(im.height * r))
                im = im.resize((nw, nh), Image.LANCZOS).convert("RGB")
                canvas.paste(im, (tx + (MTHUMB - nw) // 2, ty + (MTHUMB - nh) // 2))

        cx = tx + MTHUMB + 24
        # 名称的可用宽度要扣掉右侧价格占的宽度，否则一个长名字会直接
        # 压到价格上 —— 这两块都是右对齐/左对齐的固定位置，不会互相让位。
        ptxt = ("询价" if d["inquiry"] else money(d["final_cents"], d["currency"])) if d.get("show_price", True) else ""
        pw = _tw(draw, ptxt, f_price)
        cw = (PAD + inner_w - 24 - cx) - pw - 20
        yy = ty + 6
        for line in _wrap(draw, p.get("name") or "未命名产品", f_name, max(80, cw))[:2]:
            draw.text((cx, yy), line, font=f_name, fill=C["text"])
            yy += 36
        meta = " · ".join(x for x in (p.get("sku"), p.get("category")) if x)
        vn = len(d.get("variants") or [])
        if vn:
            meta += ((" · " if meta else "") + f"{vn} 个型号")
        if meta:
            draw.text((cx, yy), meta, font=f_meta, fill=C["text_3"])

        draw.text((PAD + inner_w - 24 - pw, ty + 8), ptxt, font=f_price,
                  fill=C["text_2"] if d["inquiry"] else C["accent"])

        y += MROW_H
    return y + GAP - 24


# ---------------------------------------------------------------- 页脚

def _paint_footer(canvas, draw, data, C, y, inner_w) -> int:
    y += 8
    f = _font(18)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    txt = f"{ts} 生成 · 价格以正式报价单为准"
    w = _tw(draw, txt, f)
    draw.text(((W - w) // 2, y), txt, font=f, fill=C["text_3"])
    return y + 32 + PAD


# ---------------------------------------------------------------- 量高

def _measure(data: dict, C: dict, show_profile: bool, inner_w: int) -> int:
    h = PAD + _header_height(data, show_profile, inner_w) + 2 + GAP
    h += _hero_height(data, inner_w)
    if _hero_height(data, inner_w):
        h += GAP
    h += _body_height(data, inner_w) + GAP
    h += _variants_height(data, inner_w)
    if _variants_height(data, inner_w):
        h += GAP
    h += 8 + 32 + PAD
    return max(400, h)


def _measure_multi(payloads, C, show_profile, inner_w, title) -> int:
    h = PAD + _header_height(payloads[0], show_profile, inner_w, title or f"产品清单 · {len(payloads)} 款") + 2 + GAP
    h += len(payloads) * MROW_H + GAP - 24
    h += 8 + 32 + PAD
    return max(400, h)


# ---------------------------------------------------------------- 选购单长图

#: 明细表的列宽（占 inner_w 的比例）。图片 | 产品 | 单价 | 数量 | 小计
_COL_W = (0.16, 0.40, 0.16, 0.12, 0.16)
#: 明细行高。有图的行要容得下缩略图，没图的行也保持同高 ——
#: 同一张表里行高不齐会让客户以为哪里缺了一行。
ROW_H = 132
THUMB = 96


def _sel_rows(items: list[dict], inner_w: int) -> list[dict]:
    """
    把明细压成「一行要画什么」。折行在这里做，量高与绘制共用同一批结果。

    折行必须只做一次：PIL 不能先画再裁，量高时按 A 规则折、绘制时按 B 规则折，
    就会得到「算的和画的差 20px」，最后一行被切掉或底下多一块空白。
    """
    tmp = _tmp_draw()
    f_name = _font(24, True)
    f_sku = _font(19)
    name_w = int(inner_w * _COL_W[1]) - 24
    out = []
    previous_group = None
    for it in items:
        nm = it.get("product_name") or "未命名产品"
        sub = it.get("variant_label") or ""
        if sub and it.get("product_sku"):
            sub = f"{sub} · {it['product_sku']}"
        elif it.get("product_sku"):
            sub = it["product_sku"]
        reduction = int(it.get("unit_reduction_cents") or 0)
        if reduction:
            sub += " · " + tr("每件减免") + " " + money(reduction, it.get("currency") or "CNY")
        nm_lines = _wrap(tmp, tr(nm), f_name, name_w)
        sub_lines = _wrap(tmp, sub, f_sku, name_w) if sub else []
        # 行高按内容长出来，但不超过两行产品名 + 一行型号 ——
        # 再长就把字挤小了，客户也读不下去。
        spec_lines = _wrap(tmp, it.get("spec_text", ""), _font(19), inner_w - 40) if it.get("spec_text") else []
        spec_h = len(spec_lines) * 27 + 20 if spec_lines else 0
        need = 24 + len(nm_lines[:2]) * 32 + len(sub_lines[:1]) * 26 + 24
        group = it.get("binding_group_id")
        binding_title = it.get("binding_group_label", "") if group != previous_group else ""
        previous_group = group
        out.append({
            "item": it,
            "nm_lines": nm_lines[:2],
            "sub_lines": sub_lines[:1],
            "spec_lines": spec_lines,
            "spec_h": spec_h,
            "binding_title": binding_title,
            "binding_h": 42 if binding_title else 0,
            "h": max(ROW_H, need) + spec_h + (42 if binding_title else 0),
        })
    return out


def _sel_table_height(rows: list[dict]) -> int:
    head = 52                                    # 表头
    body = sum(r["h"] for r in rows)
    return head + body


def _paint_sel_table(canvas, draw, rows, C, y, inner_w) -> int:
    """画明细表。返回表底 y。"""
    cols = [int(inner_w * w) for w in _COL_W]
    # 让列宽加起来正好等于 inner_w，避免右侧多出几像素的缝
    cols[-1] = inner_w - sum(cols[:-1])
    xs = [0]
    for w in cols:
        xs.append(xs[-1] + w)

    f_h = _font(19, True)
    f_name = _font(24, True)
    f_sku = _font(19)
    f_money = _font(23)
    f_qty = _font(22)

    # ---- 表头
    y0 = y
    draw.rectangle([PAD, y0, PAD + inner_w, y0 + 52], fill=C["card_2"])
    heads = ("图片", "产品 / 型号", "单价", "数量", "小计")
    for i, h in enumerate(heads):
        right = i >= 2
        if right:
            w = _tw(draw, h, f_h)
            tx = PAD + xs[i + 1] - 20 - w
        else:
            tx = PAD + xs[i] + 20
        draw.text((tx, y0 + 15), h, font=f_h, fill=C["text_2"])
    y = y0 + 52

    # ---- 行
    for index, r in enumerate(rows):
        it = r["item"]
        if r.get("binding_title"):
            draw.rectangle([PAD, y, PAD + inner_w, y + r["binding_h"]], fill=C["accent_soft"])
            draw.text((PAD + 20, y + 9), r["binding_title"], font=f_h, fill=C["accent"])
            y += r["binding_h"]
        row_top = y
        h = r["h"] - r.get("spec_h", 0) - r.get("binding_h", 0)
        # 隔行浅底：数字列很多，纯靠留白分不清哪一行到哪
        if index % 2 == 1:
            draw.rectangle([PAD, y, PAD + inner_w, y + h], fill=C["card_2"])

        # 图片列
        im = None
        stored = it.get("image_stored")
        if stored:
            from . import images as _images
            im = _load_img(_images.path_of(int(it["aid"]), stored, "t"),
                           max_w=THUMB)
        cx = PAD + xs[0] + 20
        cy = y + (h - THUMB) // 2
        if im is not None:
            if im.mode != "RGBA":
                im = im.convert("RGBA")
            iw, ih = im.size
            sc = min(THUMB / max(1, iw), THUMB / max(1, ih))
            im = im.resize((max(1, int(iw * sc)), max(1, int(ih * sc))), Image.LANCZOS)
            _round_rect(draw, [cx, cy, cx + THUMB, cy + THUMB], 10, fill=C["img_bg"])
            canvas.paste(im, (cx + (THUMB - im.width) // 2,
                              cy + (THUMB - im.height) // 2), im)
        else:
            _round_rect(draw, [cx, cy, cx + THUMB, cy + THUMB], 10, fill=C["img_bg"])

        # 产品名列
        ty = y + (h - (len(r["nm_lines"]) * 32 + len(r["sub_lines"]) * 26)) // 2
        tx = PAD + xs[1] + 12
        for ln in r["nm_lines"]:
            draw.text((tx, ty), ln, font=f_name, fill=C["text"])
            ty += 32
        for ln in r["sub_lines"]:
            draw.text((tx, ty), ln, font=f_sku, fill=C["text_3"])
            ty += 26

        # 单价 / 数量 / 小计（右对齐）
        cur = it.get("currency") or "CNY"
        unit = money(it.get("effective_unit_cents"), cur)
        if it.get("discount_percent") or it.get("unit_reduction_cents"):
            unit_txt = unit
            was = money(it.get("unit_price_cents"), cur)
        else:
            unit_txt, was = unit, ""
        vals = (unit_txt, str(it.get("qty") or 0),
                money(it.get("subtotal_cents"), cur))
        for k, v in enumerate(vals):
            col = k + 2
            f = f_qty if k == 1 else f_money
            w = _tw(draw, v, f)
            vx = PAD + xs[col + 1] - 20 - w
            vy = y + (h - 28) // 2
            draw.text((vx, vy), v, font=f,
                      fill=C["text"] if k == 2 else C["text_2"])
            if k == 0 and was:
                # 折前原价划在单价下面，客户能看出打了折
                w2 = _tw(draw, was, f_sku)
                draw.text((PAD + xs[col + 1] - 20 - w2, vy + 30), was,
                          font=f_sku, fill=C["text_3"])
        y += h
        if r.get("spec_lines"):
            draw.rectangle([PAD, y, PAD + inner_w, y + r["spec_h"]], fill=C["card_2"])
            for ln in r["spec_lines"]:
                draw.text((PAD + 20, y + 8), ln, font=f_sku, fill=C["text_2"])
                y += 27
            y += 20
        if it.get("binding_group_id") is not None:
            draw.line([PAD, row_top, PAD, y], fill=C["accent"], width=2)
            draw.line([PAD + inner_w - 1, row_top, PAD + inner_w - 1, y], fill=C["accent"], width=2)
            next_group = rows[index + 1]["item"].get("binding_group_id") if index + 1 < len(rows) else None
            if next_group != it["binding_group_id"]:
                draw.line([PAD, y - 1, PAD + inner_w, y - 1], fill=C["accent"], width=2)

    return y


def _sel_clause_rows(profile: dict, clauses=None) -> tuple[list[tuple[str, str]],
                                            list[tuple[str, str]]]:
    """
    长图用的条款/账户两栏，取法与 PI（Excel）、HTML 报价单同源。

    为什么长图也要有
    ----------------
    这张图是微信里被转发最多的形态。客户拿到图只会做两件事：
    看多少钱、问怎么付。没有条款和账户，业务员还得再打一遍字；
    更糟的是不同业务员打出来的说法不一致。

    返回 (terms, bank)，各为已过滤掉空值的 (标签, 值) 列表。
    """
    profile = profile or {}
    terms = [
        ("付款方式", profile.get("pay_terms", "")),
        ("交期", profile.get("lead_time", "")),
        ("报价有效期", profile.get("validity", "")),
    ]
    terms += [("补充条款", str(value).strip()) for value in (clauses or []) if str(value).strip()]
    bank = [
        ("开户银行", profile.get("bank_name", "")),
        ("账户名", profile.get("bank_account_name", "")),
        ("账号", profile.get("bank_account", "")),
        ("SWIFT / BIC", profile.get("bank_swift", "")),
    ]
    clean = lambda rows: [(k, (v or "").strip()) for k, v in rows
                          if (v or "").strip()]
    return clean(terms), clean(bank)


def _clause_geometry(inner_w: int, terms, bank) -> tuple[int, int]:
    """
    条款区的两栏宽度与栏间距。**测量与绘制必须共用这一个函数。**

    为什么会踩
    ----------
    第一版测量阶段按「内容需要的宽度」算栏宽，绘制阶段用固定的
    半宽 —— 内容长时测量以为能一行放下、绘制却折成三行，
    高度估小了，页脚直接被挤出画布（图不报错，只是少了一行字）。
    量一次、画一次，两边读同一个数才不会分叉。

    返回 (栏宽, 栏间距)。只有一栏时栏宽 = 整宽、间距 = 0。
    """
    both = bool(terms) and bool(bank)
    if not both:
        return inner_w, 0
    gap = 40
    return (inner_w - gap) // 2, gap


def _tw_h(font, s: str) -> int:
    """不依赖 draw 的文本宽度。用于测量阶段（还没有画布）。"""
    return _tw(_tmp_draw(), s, font)


def _sel_clause_height(profile: dict, inner_w: int, clauses=None) -> int:
    """条款区高度。两栏各自折行，取高的那一栏。"""
    terms, bank = _sel_clause_rows(profile, clauses)
    if not terms and not bank:
        return 0
    f_k, f_v = _font(19), _font(19)
    cw, _gap = _clause_geometry(inner_w, terms, bank)

    def col_lines(rows) -> int:
        if not rows:
            return 0
        kw = max(_tw_h(f_k, k) for k, _ in rows) + 14
        avail = max(60, cw - kw)
        return sum(len(_wrap_text(v, f_v, avail)) for _, v in rows)

    lines = max(col_lines(terms), col_lines(bank))
    return 26 + lines * 30 + 14       # 标题行 + 内容 + 下边距


def _wrap_text(s: str, font, max_w: int) -> list[str]:
    """测量阶段用的折行（_wrap 需要 draw 对象，这里只需要宽度）。"""
    return _wrap(_tmp_draw(), s, font, max_w)


def _paint_sel_clauses(canvas, draw, profile, C, y, inner_w, clauses=None) -> int:
    """
    画「条款与收款」两栏。左条款、右账户，一条竖线分开。

    两栏都空时**不画**（返回原 y）—— 空白标题比不画更像出错。
    只有一栏有内容时，该栏占满整宽，不留一个空洞。
    """
    terms, bank = _sel_clause_rows(profile, clauses)
    if not terms and not bank:
        return y

    f_h = _font(18, True)
    f_k, f_v = _font(19), _font(19)
    left = PAD

    colw, gap = _clause_geometry(inner_w, terms, bank)

    def col(rows, x, w, title) -> int:
        """画一栏，返回这一栏的底边 y。"""
        if not rows:
            return y
        draw.text((x, y), title, font=f_h, fill=C["text_3"])
        yy = y + 26
        kw = max(_tw(draw, k, f_k) for k, _ in rows) + 14
        for k, v in rows:
            draw.text((x, yy), k, font=f_k, fill=C["text_3"])
            for ln in _wrap(draw, v, f_v, max(60, w - kw)):
                draw.text((x + kw, yy), ln, font=f_v, fill=C["text_2"])
                yy += 30
        return yy

    bottom_l = col(terms, left, colw, "条款与付款")
    bottom_r = y
    if gap:
        bottom_r = col(bank, left + colw + gap, colw, "收款信息")
        # 竖线按两栏中**较短**那栏的高度收尾。画到最长那栏的底边，
        # 短栏旁边会挂一截空白竖线，看起来像少画了内容。
        top, bot = y - 2, min(bottom_l, bottom_r) - 8
        draw.line([left + colw + gap // 2, top, left + colw + gap // 2, bot],
                  fill=C["line"], width=1)

    elif bank:
        bottom_l = col(bank, left, colw, "收款信息")
    return max(bottom_l, bottom_r)


def _sel_totals_height(t: dict) -> int:
    """合计区高度。按实际会出现的行数算，不能给固定值。

    行折扣**不算**一行：它已经摊进明细单价里，金额块从小计开始。
    按老口径多算一行会让图片底下空出一条白带。
    """
    n = 2                                        # 小计 + 合计
    if t.get("order_discount_cents"):
        n += 1
    if t.get("freight_cents"):
        n += 1
    if t.get("tax_cents"):
        n += 1
    # 分期表有 row 就按 row 数算；只有没分期时才退回「定金 + 尾款」两行。
    inst = t.get("installments") or []
    if inst:
        n += len(inst)
    elif t.get("deposit_cents") or t.get("deposit_percent"):
        n += 2                                   # 定金 + 尾款
    return n * 40 + 28


def _paint_sel_totals(canvas, draw, t, C, y, inner_w, currency) -> int:
    f = _font(22)
    fb = _font(26, True)
    right = PAD + inner_w

    def line(label, cents, bold=False, neg=False, sub=False):
        nonlocal y
        txt = money(cents, currency)
        if neg:
            txt = "−" + txt
        ff = fb if bold else f
        vw = _tw(draw, txt, ff)
        lw = _tw(draw, label, ff)
        col = C["text"] if bold else (C["text_3"] if sub else C["text_2"])
        # 数字右贴边；标签跟着数字左移，而不是钉在「右边 320px」处 ——
        # 钉死的话长标签（「其中税额（含税 12.5%）」247px）会被挤到数字上，
        # 而短标签（「合计」44px）又会离数字老远，看着像两列不相干的东西。
        draw.text((right - vw - lw - 16, y), label, font=ff, fill=col)
        draw.text((right - vw, y), txt, font=ff,
                  fill=C["text"] if bold else C["text_2"])
        y += 40

    # 金额块从「小计」开始，不单列行折扣让利。
    # 明细单价已经是折后数，再加一行减法会让上下两个口径打起来
    # （列的和 = 小计，而块首又是另一个更大的数）。四个出口同一条链：
    # 小计 − 整单减免 + 运费 + 税 = 合计。
    line("小计", t["subtotal_cents"])
    if t.get("order_discount_cents"):
        line("整单减免", t["order_discount_cents"], neg=True)
    if t.get("freight_cents"):
        line("运费", t["freight_cents"])
    if t.get("tax_cents"):
        lab = (f"其中税额（含税 {t['tax_percent']:g}%）"
               if t.get("tax_included") else f"税额（{t['tax_percent']:g}%）")
        line(lab, t["tax_cents"], sub=True)

    # 合计上面一条分隔线：这一行是客户唯一真正要记的数字
    draw.line([right - 520, y - 6, right, y - 6], fill=C["line"], width=2)
    y += 6
    line("合计", t["total_cents"], bold=True)
    # 有分期表就印分期，**不要**退回「定金 / 尾款」两行。
    # 分期时 totals.deposit_cents 只是第一期，尾款把二、三期并成了一个数：
    # 微信里看到「先付 5274.60，尾款 12307.41」，PI 上却是 30/40/30 三期，
    # 客户会问「到底分几次」。同一张单子，两处必须说同一件事。
    inst = t.get("installments") or []
    if inst:
        for row in inst:
            line(f"{row['label']}（{row['percent']:g}%）", row["cents"], sub=True)
    elif t.get("deposit_cents") or t.get("deposit_percent"):
        line(f"定金（{t['deposit_percent']:g}%）", t["deposit_cents"], sub=True)
        line("尾款", t["balance_cents"], sub=True)
    return y + 8


def _measure_selection(data: dict, rows, inner_w,
                       show_profile: bool = True) -> int:
    h = PAD + _header_height(_selection_header_data(data), show_profile, inner_w, _sel_subtitle(data)) + 2 + GAP
    h += _selection_meta_height(data, inner_w)
    h += _sel_table_height(rows)
    h += GAP
    h += _sel_totals_height(data["totals"])
    # 条款块只在这张单真有条款/账户时才占高度。算成固定值时，
    # 大多数单子底下会多出一条空白 —— 长图里那是最刺眼的东西。
    ch = _clause_height_for(data, inner_w, show_profile)
    if ch:
        h += GAP + ch
    h += 8 + 32 + PAD
    return max(400, h)


def _clause_height_for(data: dict, inner_w: int, show_profile: bool) -> int:
    """
    条款块高度，受「显示身份」开关约束。

    为什么跟着开关走
    ----------------
    条款和账户**全部**来自身份记录。用户勾掉「显示身份」是明确表示
    「这张图不要带上我」，而银行账号比姓名更是身份的一部分 ——
    署名藏起来、账号还印着，等于没藏。两处共用同一个开关，
    高度计算也必须共用，否则勾掉之后图底会多出一条空白。
    """
    profile = data.get("profile") or {} if show_profile else {}
    return _sel_clause_height(profile, inner_w, (data.get("order") or {}).get("clauses"))


@localized
def render_selection_card(
    data: dict,
    theme: str = "light",
    show_profile: bool = True,
) -> Image.Image:
    """
    选购单（报价清单）的分享长图。

    data 就是 db.selection_detail() 的返回，不改结构 —— 渲染层只吃数据，
    这样 Android 端拿到同一份 JSON 也能自己出图，不必再写一套取数逻辑。

    与产品卡片的差别：这里的主内容是「一张表」，所以没有主图区，
    表头下面直接就是明细。客户的阅读顺序是「谁报的 → 报了什么 → 多少钱」。
    """
    data = translate_values(selection_view(data))
    C = THEMES.get(theme) or THEMES["light"]
    inner_w = W - PAD * 2

    order = data.get("order") or {}
    items = data.get("items") or []
    currency = data.get("currency") or "CNY"

    # 明细补上画图要用的字段。aid 与 image_stored 属于「渲染细节」，
    # 不该污染 db 的返回结构，所以在这里补。
    aid = int(order.get("album_id") or (data.get("album") or {}).get("id") or 0)
    for it in items:
        it.setdefault("aid", it.get("source_album_id") or aid)
        it.setdefault("currency", currency)

    rows = _sel_rows(items, inner_w)
    total_h = _measure_selection(data, rows, inner_w, show_profile)

    canvas = Image.new("RGB", (W, total_h), C["bg"])
    draw = _draw(canvas)

    # 表头复用产品卡的那一套：LOGO + 画册名 + 身份署名。
    #
    # 选购单额外带客户 LOGO：报价单要「我开给谁」一眼分明，
    # 客户收到时先看见自家 LOGO 在右上角，确认这份文件是给他的。
    head_data = _selection_header_data(data)
    y = _paint_header(canvas, draw, head_data, C, show_profile, inner_w,
                      subtitle=_sel_subtitle(data))

    y = _paint_selection_meta(draw, data, C, y, inner_w)
    y += GAP
    y = _paint_sel_table(canvas, draw, rows, C, y, inner_w)
    y += GAP
    y = _paint_sel_totals(canvas, draw, data.get("totals") or {}, C, y,
                          inner_w, currency)

    # 条款与收款。放在金额之后、页脚之前 —— 客户的顺序是
    # 「多少钱 → 怎么付」，把付款条件提前到价格上面会打断这条线。
    if _clause_height_for(data, inner_w, show_profile):
        y += GAP
        y = _paint_sel_clauses(canvas, draw, (data.get("profile") or {}) if show_profile else {},
                               C, y, inner_w, (data.get("order") or {}).get("clauses"))

    # 页脚：写清「这是报价不是合同」，避免客户拿截图当凭据来扯
    y += 8
    f = _font(18)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    txt = f"{ts} 生成 · 金额以双方确认的正式 PI 为准"
    w = _tw(draw, txt, f)
    draw.text(((W - w) // 2, y), txt, font=f, fill=C["text_3"])

    return canvas


def _sel_subtitle(data: dict) -> str:
    """表头副标题：客户名 + 单号，让客户一眼知道这是给他的哪一张单。"""
    order = data.get("order") or {}
    cust = (order.get("customer") or "").strip()
    no = (order.get("no") or "").strip()
    parts = ["报价清单"]
    if cust:
        parts.append(cust)
    if no:
        parts.append(no)
    return " · ".join(parts)


def _album_logo_stored(album_id: int) -> str:
    """查这本册子的 LOGO 落盘名。查不到就返回空串（表头不画 LOGO）。"""
    return _album_asset_stored(album_id, "logo")


def _album_asset_stored(album_id: int, kind: str) -> str:
    """
    查册级品牌资源的落盘名（logo / custlogo / cover）。

    查不到就返回空串 —— 表头少画一张图，但不能因为「库暂时读不到」
    让整张报价单出不来。客户等的是报价，不是 LOGO。
    """
    if not album_id:
        return ""
    try:
        from . import db as _db
        conn = _db.connect()
        try:
            return _db.album_asset_flag(conn, int(album_id), kind)
        finally:
            conn.close()
    except Exception:                              # noqa: BLE001
        return ""


# ---------------------------------------------------------------- 落盘

def out_dir() -> Path:
    from .paths import data_root
    return data_root() / "cards"


def save_png(img: Image.Image, name: str) -> Path:
    """
    落盘为 PNG。同名覆盖 —— 同一批产品反复点「生成长图」不该在磁盘上
    堆出十个版本。

    optimize=True 会做一次无损再压缩，对这种大片纯色的卡片能省 20–30%，
    代价是几十毫秒，完全值得。
    """
    root = out_dir()
    root.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", (name or "分享图")).strip(" .")
    path = root / f"{safe[:60] or '分享图'}.png"
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    path.write_bytes(buf.getvalue())
    return path

def _draw(*args, **kwargs):
    return Draw(ImageDraw.Draw(*args, **kwargs))


def _prepare_payload(conn, product_id, currency=None):
    from .selection_fx import convert, snapshot
    data = _product_payload(conn, product_id)
    data["album_name"] = tr(data["album"].name)
    source = data["currency"]
    if currency and currency != source and data.get("show_price", True):
        rates = snapshot({}, {source, currency})
        if data["final_cents"] is not None:
            data["final_cents"] = convert(data["final_cents"], source, currency, rates)
        for row in data["variants"]:
            if row["price_cents"] is not None:
                row["price_cents"] = convert(row["price_cents"], source, currency, rates)
        data["currency"] = currency
    return translate_values(data)


def _selection_meta_lines(data, inner_w):
    order = data.get("order") or {}
    entries = [("日期", order.get("order_date") or str(order.get("created_at") or "")[:10])]
    entries += customer_rows(order)
    if order.get("note"):
        entries.append(("备注", order["note"]))
    lines = []
    for label, value in entries:
        lines.extend(_wrap(_tmp_draw(), tr(label) + ": " + tr(value), _font(21), inner_w - 12))
    return lines


def _selection_meta_height(data, inner_w):
    return len(_selection_meta_lines(data, inner_w)) * 32 + 12


def _paint_selection_meta(draw, data, C, y, inner_w):
    for line in _selection_meta_lines(data, inner_w):
        draw.text((PAD, y), line, font=_font(21), fill=C["text_2"])
        y += 32
    return y + 12


def _header_profile_lines(data, show_profile, inner_w):
    if not show_profile:
        return []
    profile = data.get("profile") or {}
    rows = [(profile.get("company", ""), 22, True),
            (" · ".join(str(profile.get(k) or "") for k in ("name", "title") if profile.get(k)), 20, False),
            (profile.get("address", ""), 18, False),
            (_contact_line(profile), 18, False),
            (profile.get("email", ""), 18, False)]
    result = []
    for text, size, bold in rows:
        for line in _wrap(_tmp_draw(), text, _font(size, bold), int(inner_w * .47)):
            result.append((line, size, bold))
    return result


def _header_height(data, show_profile, inner_w, subtitle=""):
    offset = 0
    aid = data.get("aid") or (data.get("album", {}).get("id") if isinstance(data.get("album"), dict) else 0)
    for kind, height, width in (("logo_stored", LOGO_MAX_H, 240), ("custlogo_stored", CLOGO_MAX_H, 200)):
        logo = _load_logo(aid, data.get(kind), height, max_w=width)
        if logo is not None:
            offset += logo.width + 18
    width = max(140, int(inner_w * .47) - offset)
    left = len(_wrap(_tmp_draw(), _db_safe_album_name(data), _font(30, True), width)) * 40
    left += len(_wrap(_tmp_draw(), subtitle or "产品分享", _font(22), width)) * 32
    right = sum(int(size * 1.5) for _, size, _ in _header_profile_lines(data, show_profile, inner_w))
    return max(HEAD_H, left + 16, right + 16)


def _selection_header_data(data):
    album = data.get("album") or {}
    aid = int((data.get("order") or {}).get("album_id") or album.get("id") or 0)
    return {"aid": aid, "album_name": album.get("name") or "", "profile": data.get("profile"),
            "logo_stored": _album_logo_stored(aid), "custlogo_stored": _album_asset_stored(aid, "custlogo")}


def _product_spec_layout(rows, inner_w):
    draw = _tmp_draw()
    label_w = min(int(inner_w * .48), max([SPEC_LABEL_W] + [_tw(draw, tr(k), _font(24)) + 48 for k, _ in rows]))
    layout = []
    for key, value in rows:
        keys = _wrap(draw, tr(key), _font(24), label_w - 32)
        values = _wrap(draw, tr(value), _font(24), inner_w - label_w - 32)
        layout.append((keys, values, max(SPEC_ROW_H, max(len(keys), len(values)) * 30 + 16)))
    return label_w, layout
