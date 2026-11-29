"""
选购单 → 可发给客户的单文件报价页。

为什么是「一个 html 文件」而不是 pdf / 图片 / 链接
------------------------------------------------
客户拿到的必须是一个双击就能看、能转发、不需要装软件、不需要连网的东西。
  - PDF：要装生成库，且改一次数量就得重新导出，客户改了还得回来找我；
  - 链接：本程序是桌面软件，没有公网地址，链接一出本机就失效；
  - 图片：一屏放不下，客户想复制型号出来比价都做不到。
单文件 HTML 兼顾了「能看」「能打印成 PDF」「能转发」，图片用 base64 内联，
整个文件自带全部素材，微信/邮件发过去就是一个附件。

体积控制
--------
明细图统一重编码到 320px、q80 再内联：一张约 15–25 KB，30 行清单也在 1 MB 内。
直接用 420px 缩略图会大一倍，而报价单上的配图只有邮票大小，看不出差别。

价格是快照
----------
这里渲染的是库里存下来的单价（加入选购单那一刻的对外价），不是当前价。
客户手里那份单子必须能被复现，否则「你上次报的不是这个数」无从对证。
"""
from __future__ import annotations

import base64
import html as _html
import io
import json
import re
import sqlite3
from pathlib import Path
from typing import Optional

from PIL import Image

from . import contacts as _contacts
from . import db as _db
from . import images as _images
from .paths import data_root as _data_root

SELECTIONS_DIR = _data_root() / "selections"

#: 内联图的最长边。见模块开头「体积控制」。
INLINE_MAX = 320
INLINE_Q = 80

_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

_SYMBOL = {
    "USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CNY": "¥",
    "HKD": "HK$", "AUD": "A$", "CAD": "C$", "SGD": "S$", "TWD": "NT$",
    "KRW": "₩", "THB": "฿", "CHF": "CHF ",
}


class QuoteError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def safe_name(name: str, fallback: str = "选购单") -> str:
    s = _BAD_NAME.sub("_", (name or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:60] or fallback


def money(cents: int, currency: str = "CNY") -> str:
    """分 → 「¥1,234.00」。与前端 fmtMoney 同一套写法（千分位 + 两位小数）。"""
    v = int(cents) / 100.0
    body = f"{v:,.2f}"
    return f"{_SYMBOL.get(currency, currency + ' ')}{body}"


def _inline_branding(conn: sqlite3.Connection, album_id: int,
                     kind: str = "logo") -> str:
    """
    把册级 LOGO 内联成 data URI。没有就返回空串 —— 表头少一个 logo
    是完全可以接受的，不该让整份报价单生成失败。

    只在内存里重编码，不落盘、不改原图：这张图还要给打包产物和界面用，
    按 320px 压一次会把界面上那个 96px 的 logo 弄糊。
    """
    stored = _db.album_asset_flag(conn, album_id, kind)
    if not stored:
        return ""
    try:
        from . import branding as _branding
        p = _branding.path_of(album_id, stored)
    except Exception:                              # noqa: BLE001
        return ""
    if not p.is_file():
        return ""
    try:
        with Image.open(p) as im:
            im.load()
            work = im.copy()
            # LOGO 表头按 44px 高渲染，160px 足够 3 倍屏；再大只是撑体积。
            if max(work.size) > 160:
                work.thumbnail((160, 160), Image.LANCZOS)
            buf = io.BytesIO()
            if work.mode in ("RGBA", "LA", "P"):
                work.convert("RGBA").save(buf, "PNG", optimize=True)
                mime = "image/png"
            else:
                work.convert("RGB").save(buf, "JPEG", quality=88)
                mime = "image/jpeg"
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:{mime};base64,{b64}"
    except Exception:                              # noqa: BLE001
        return ""


def _inline_image(conn: sqlite3.Connection, album_id: int,
                  image_id: Optional[int]) -> str:
    """
    取一张图重编码成 base64 data URI。取不到就返回空串 —— 缺图不该让整份报价
    生成失败，客户看到的是缺一张配图，而不是「文件打不开」。
    """
    if image_id is None:
        return ""
    img = _db.image_by_id(conn, int(image_id))
    if img is None:
        return ""
    stored = img.get("stored") or ""
    if not stored or not all(c in "0123456789abcdef" for c in stored):
        return ""
    # Cross-album selection rows keep their image in the source album's folder.
    image_album_id = int(img.get("album_id") or album_id)
    p = _images.path_of(image_album_id, stored, "v")
    if not p.is_file():
        return ""
    try:
        with Image.open(p) as im:
            im = im.convert("RGB")
            im.thumbnail((INLINE_MAX, INLINE_MAX), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=INLINE_Q, optimize=True, progressive=True)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except (OSError, ValueError):
        return ""


def _esc(s) -> str:
    return _html.escape(str(s or ""), quote=True)


def _profile_lines(profile: Optional[dict]) -> str:
    """
    表头右下角的「谁在卖」。返回带前导 <br> 的若干行，缺项整行不出现。

    WhatsApp 单独一行并带标识：它和电话在跨境询盘里是两个用途
    （电话打不通时客户会走 WhatsApp 发文字），合并成一行会少一个联系方式。
    """
    if not profile:
        return ""
    rows: list[str] = []

    def add(label: str, val: str) -> None:
        v = (val or "").strip()
        if v:
            rows.append(f'{label} <b>{_esc(v)}</b>')

    # 姓名与职位拼一行：「潘俊杰 · 销售总监」比两行省一行高度，
    # 而表头右侧被单号/日期/币种占了三行，再多会挤出纸面。
    name = (profile.get("name") or "").strip()
    title = (profile.get("title") or "").strip()
    if name or title:
        head = " · ".join(x for x in (name, title) if x)
        rows.append(f'<span class="who">{_esc(head)}</span>')
    add("公司", profile.get("company", ""))
    add("地址", profile.get("address", ""))
    phone = (profile.get("phone") or "").strip()
    wa = (profile.get("whatsapp") or "").strip()
    # 手机与 WhatsApp 是同一串时只留一行。
    # 否则纸面上会出现「电话 +86 138… / WhatsApp +86 138…」，
    # 客户会以为这是两个号，甚至怀疑自己拨错了。
    same = _contacts.same_number(phone, wa)
    add("电话", (phone + "（WhatsApp）") if same else phone)
    if not same:
        add("WhatsApp", wa)
    add("邮箱", profile.get("email", ""))

    if not rows:
        return ""
    return "<br>" + "<br>".join(rows)


def _clause_block(profile: Optional[dict], clauses: Optional[list[str]] = None) -> str:
    """
    表尾的「条款与收款」两栏，与 PI（Excel）里的同名板块同源。

    为什么 HTML 报价单也要有
    ------------------------
    Excel 的 PI 已经印了付款方式/交期/有效期/银行信息，而客户更常收到的是
    这个 html（直接转发、手机点开就能看）。同一笔生意，一个版本写清了
    「怎么付、付到哪个账户」，另一个版本只有一张价目表 —— 客户只能回头再问，
    业务员就得重打一遍字。两边取的是同一份 profiles 记录，不会分叉。

    为什么两栏而不是四行
    --------------------
    条款和银行是两种不同的问题（「什么时候付」vs「付到哪」），竖排四行会读成
    一串并列的备注。分两栏后左栏是条件、右栏是账户，客户扫一眼就知道哪块
    是给自己看的、哪块是给财务看的。窄屏（手机）自动堆成一栏。

    一栏全空时**整栏不出现**：只剩「Terms & payment」标题下面一片空白，
    看起来像渲染失败。两栏都空则整个板块不出现。
    """
    profile = profile or {}
    terms = [
        ("付款方式", profile.get("pay_terms", "")),
        ("交期", profile.get("lead_time", "")),
        ("报价有效期", profile.get("validity", "")),
    ]
    bank = [
        ("开户银行", profile.get("bank_name", "")),
        ("账户名", profile.get("bank_account_name", "")),
        ("账号", profile.get("bank_account", "")),
        ("SWIFT / BIC", profile.get("bank_swift", "")),
    ]
    terms = [(k, v.strip()) for k, v in terms if (v or "").strip()]
    bank = [(k, v.strip()) for k, v in bank if (v or "").strip()]
    free = [str(v).strip() for v in (clauses or []) if str(v).strip()]
    if not terms and not bank and not free:
        return ""

    def col(title: str, rows: list[tuple[str, str]]) -> str:
        if not rows:
            return ""
        body = "".join(
            f'<div class="cl-row"><span class="cl-k">{_esc(k)}</span>'
            f'<span class="cl-v">{_esc(v)}</span></div>'
            for k, v in rows
        )
        return f'<div class="clause"><h3>{_esc(title)}</h3>{body}</div>'

    free_html = ''.join(f'<div class="free-clause">{_esc(v)}</div>' for v in free)
    return ('<div class="clauses">'
            + col("条款与付款", terms)
            + col("收款信息", bank)
            + "</div>"
            + (f'<div class="free-clauses"><h3>补充条款</h3>{free_html}</div>' if free else ''))


def _totals_rows(data: dict, cur: str) -> str:
    """
    表尾的金额分解。返回若干 <tr>，从「小计」一路到「合计」/「尾款」。

    为什么逐行列出而不是只给一个合计
    --------------------------------
    客户收到报价单第一件事是按计算器。只给合计时，他会用「单价 × 数量」
    自己算一遍，发现对不上就认定报错 —— 因为单据上没有任何地方告诉他
    「这里还减了 500、那里加了 8% 的税」。把让利和附加费摊开写，
    这张单子才经得起对。

    一个数字都没有的中间行**不出现**：没有减免的单子上写「整单减免 ¥0.00」
    只会让客户以为哪里点错了。
    """
    t = data.get("totals") or {}
    rows: list[str] = []

    def add(label: str, cents: int, *, neg: bool = False,
            cls: str = "", hint: str = "") -> None:
        amt = money(cents, cur)
        body = f"−{amt}" if neg else amt
        tip = f'<span class="tip">{_esc(hint)}</span>' if hint else ""
        rows.append(
            f'<tr class="{cls}">'
            f'<td colspan="6" class="lab">{_esc(label)}{tip}</td>'
            f'<td class="c-sub">{body}</td></tr>'
        )

    # 行折扣与整单减免要分开看：前者作用在**单价**上（客户在「单价」列
    # 能自己乘一遍验证，原价还划着横线在旁边），后者是整单谈下来的。
    #
    # 但金额块里**不再单列「行折扣」一行**：明细的小计列已经是折后数，
    # 再加上一行减法，客户从列求和会多减一次 —— 纸上就出现了两个小计。
    # 这里只落一个「小计」，它等于那一列的和，往下才是整单减免/运费/税。
    add("小计", t["subtotal_cents"])
    if t.get("order_discount_cents"):
        hint = ("已减至小计上限" if t.get("discount_capped") else "")
        add("整单减免", t["order_discount_cents"], neg=True, hint=hint)
    if t.get("freight_cents"):
        add("运费", t["freight_cents"])
    if t.get("tax_cents"):
        # 含税报价时税额不是「加项」，标注一下，否则客户会以为合计少了这笔。
        label = (f"其中税额（含税 {t['tax_percent']:g}%）"
                 if t.get("tax_included")
                 else f"税额（{t['tax_percent']:g}%）")
        add(label, t["tax_cents"], cls="sub")

    total = t.get("total_cents", data.get("total_cents") or 0)
    rows.append(
        f'<tr class="grand">'
        f'<td colspan="6" class="lab">合计金额（{_esc(cur)}）</td>'
        f'<td class="amt">{money(total, cur)}</td></tr>'
    )

    # 定金/尾款只在设了比例时出现。不给比例时写「定金 ¥0.00 / 尾款 = 合计」
    # 等于在单子上宣布「我们不收定金」，反而误导。
    #
    # 有分期表时只渲染分期表，不再出定金/尾款两行 —— 那两行是
    # 「分两次」这个特例的可读性写法，和分期表并列会出现同一个数字两遍，
    # 客户会以为要付两次定金。
    inst = t.get("installments") or []
    if inst:
        if t.get("installment_capped"):
            rows.append(
                '<tr class="sub"><td colspan="7" class="lab">'
                '<span class="tip">分期比例合计超过 100%，已按 100% 分配</span>'
                '</td></tr>'
            )
        for r in inst:
            label = r.get("label") or f"第 {r['index']} 期"
            # 标签与百分比之间留一个空格：中文标签接数字时
            # 「定金30%」看着像粘在一起，而「定金 30%」才是排版正确的。
            rows.append(
                f'<tr class="sub inst">'
                f'<td colspan="6" class="lab">{_esc(label)}'
                f'<span class="tip">{r["percent"]:g}%</span></td>'
                f'<td class="c-sub">{money(r["cents"], cur)}</td></tr>'
            )
    elif t.get("deposit_cents") or t.get("deposit_percent"):
        add(f"定金（{t['deposit_percent']:g}%）", t["deposit_cents"], cls="sub dep")
        add("尾款", t["balance_cents"], cls="sub bal")
    return "".join(rows)


CSS = """
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",
  "Segoe UI",sans-serif;color:#1d1d1f;background:#f2f2f5;
  background-image:
    radial-gradient(900px 420px at 12% -8%,#e6efff 0%,rgba(230,239,255,0) 60%),
    radial-gradient(760px 380px at 92% 4%,#ffeede 0%,rgba(255,238,222,0) 58%),
    radial-gradient(700px 420px at 60% 108%,#eee8ff 0%,rgba(238,232,255,0) 55%);
  background-attachment:fixed;
  -webkit-font-smoothing:antialiased;padding:26px 16px 60px}
/* 纸面：白底 + 一圈发丝边 + 两层阴影（近距离的锐影 + 远处的柔影）。
   单层大阴影会显得像贴图；两层叠起来才有「浮在桌面上」的深度。
   圆角 18 与程序里的卡片同一档，客户截图发回来时能看出是同一套东西。 */
.sheet{max-width:940px;margin:0 auto;background:#fff;border-radius:18px;
  border:1px solid rgba(0,0,0,.05);
  box-shadow:inset 0 1px 0 #fff,0 1px 2px rgba(0,0,0,.045),
    0 18px 48px rgba(0,0,0,.075);
  padding:36px 40px 32px}
.hd{display:flex;align-items:flex-start;justify-content:space-between;gap:20px;
  padding-bottom:16px;border-bottom:2px solid #1d1d1f}
/* 左块独立成列：LOGO 出来之后「logo 在上、标题在下」需要自己是一条流，
   否则 flex 会把 logo 和标题并排放，标题被挤到中途折行。 */
.hd-l{min-width:0;flex:1}
/* 品牌 LOGO。max-height 而不是定高：一家的 logo 是横长、另一家是方形，
   定高会把方形 logo 拉成怪比例。宽度自适应，交给 object-fit 保比例。 */
.hd .brand{display:block;max-height:44px;max-width:210px;width:auto;
  margin-bottom:10px;object-fit:contain}
/* 双 LOGO 并排：主品牌在左、客户在右，中间一条发丝竖线分开。
   用 flex + align-items:center 而不是 absolute 定位 —— 客户 logo 尺寸
   未知，绝对定位会让「高一点的客户 logo」溢出表头。 */
.logos{display:flex;align-items:center;gap:14px;margin-bottom:10px;
  flex-wrap:wrap}
.logos .brand{margin-bottom:0}
.logos .cust{max-height:44px;max-width:170px;width:auto;object-fit:contain;
  padding-left:14px;border-left:1px solid #e5e5ea}
/* 只有一个 logo 时不要竖线：那条线在没有右侧内容时看起来像渲染错误。 */
.logos .cust:first-child{padding-left:0;border-left:0}
.hd h1{font-size:21px;font-weight:600;letter-spacing:-.3px}
.hd .sub{font-size:12px;color:#6e6e73;margin-top:5px;line-height:1.6}
.hd .right{text-align:right;font-size:12px;color:#6e6e73;line-height:1.8;white-space:normal;max-width:46%;overflow-wrap:anywhere}
.hd .right b{color:#1d1d1f;font-weight:600}
/* 抬头上的姓名/职位比单号更「人」，字号抬半档并加深，让客户一眼看到在跟谁谈。 */
.hd .right .who{color:#1d1d1f;font-weight:600;font-size:12.5px}
.meta{display:flex;gap:26px;flex-wrap:wrap;font-size:12px;color:#6e6e73;
  padding:14px 0 18px}
.meta i{font-style:normal;color:#a1a1a6;margin-right:5px}
.meta b{color:#1d1d1f;font-weight:500}
table{width:100%;border-collapse:collapse;font-size:12.5px}
thead th{text-align:left;font-size:11px;font-weight:500;color:#6e6e73;
  padding:8px 10px;background:#f5f5f7;border-top:1px solid #e5e5ea;
  border-bottom:1px solid #e5e5ea;white-space:nowrap}
tbody td{padding:9px 10px;border-bottom:1px solid #f0f0f3;vertical-align:middle}
tbody tr:last-child td{border-bottom:1px solid #e5e5ea}
.c-n{width:34px;color:#a1a1a6;font-variant-numeric:tabular-nums}
.c-img{width:66px}
.c-img img{width:54px;height:54px;object-fit:cover;border-radius:6px;display:block;
  border:1px solid #e5e5ea;background:#f5f5f7}
.c-img .no{width:54px;height:54px;border-radius:6px;border:1px dashed #d2d2d7;
  display:flex;align-items:center;justify-content:center;color:#c7c7cc;font-size:11px}
.pname{font-weight:500}
.psku{font-size:10.5px;color:#a1a1a6;font-family:ui-monospace,Menlo,monospace;
  margin-top:2px}
.c-v{color:#3a3a3c;font-size:12px}
.c-price,.c-sub{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
/* 折扣前的原价：划掉 + 缩一号，视觉上退到背景，但客户要核价时找得到。 */
.c-price .was{font-size:10.5px;color:#a1a1a6;margin-top:2px}
.c-price .was s{text-decoration:line-through}
.c-qty{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.c-qty em{font-style:normal;color:#a1a1a6;font-size:10.5px;margin-left:2px}
tfoot td{padding:7px 10px;font-size:13px;border-top:1px solid #e5e5ea}
tfoot .lab{text-align:right;color:#6e6e73;font-size:12px}
tfoot .amt{text-align:right;font-size:17px;font-weight:600;
  font-variant-numeric:tabular-nums;white-space:nowrap}
/* 分解行（减免/运费/税/定金）：细线分隔、去掉大边框，让它们读起来是
   「合计的组成部分」而不是几张并列的报表。最后一行的 2px 粗线留在合计上。 */
tfoot tr.sub td{padding:6px 10px;border-top:0;font-size:12px;color:#6e6e73}
tfoot tr.sub .c-sub{font-size:12px;color:#3a3a3c}
tfoot tr.sub .lab .tip{color:#a1a1a6;font-size:11px;margin-left:6px}
/* 合计行把 2px 粗线挂在上面，分解行都不带线 —— 否则中间会出现好几条
   「结束线」，纸面被切碎。 */
tfoot tr.grand td{border-top:2px solid #1d1d1f}
tfoot tr.grand .lab{font-size:12px;color:#6e6e73}
/* 合计之后的定金/尾款是一组：定金先给个数，尾款是「还要付多少」，
   后者才是客户真正在看的数字，所以只有它加到 13px 并变黑。
   但整组不能比合计更抢眼 —— 合计仍是主数字。 */
tfoot tr.sub.dep td{padding-top:12px;border-top:1px solid #f0f0f3}
tfoot tr.sub.dep .c-sub{color:#6e6e73}
tfoot tr.sub.bal .lab{color:#3a3a3c;font-weight:500}
tfoot tr.sub.bal .c-sub{font-weight:600;font-size:13px;color:#1d1d1f}
.note{margin-top:18px;padding:13px 15px;background:#f5f5f7;border-radius:9px;
  font-size:12px;color:#3a3a3c;line-height:1.75;white-space:pre-wrap}
.note b{font-weight:600}
/* 条款/收款两栏：与备注块同一档留白，但用竖线分开而不是灰底 ——
   灰底会读成「又一段备注」，而这里是要客户照着办的事。 */
.clauses{break-inside:avoid;page-break-inside:avoid;margin-top:18px;display:flex;gap:26px;align-items:flex-start}
.clause{flex:1;min-width:0;padding-top:11px;border-top:1px solid #e5e5ea}
.clause+.clause{padding-left:26px;border-left:1px solid #e5e5ea}
.free-clauses{margin-top:18px;border-top:1px solid #e5e5ea;padding-top:10px;break-inside:auto}
.free-clause{white-space:pre-wrap;overflow-wrap:anywhere;margin:4px 0;color:#444}
.company-confirm{margin-top:20px;min-height:80px;display:flex;align-items:center;gap:18px;break-inside:avoid;color:#666}
.company-confirm img{width:80px;height:80px;object-fit:contain}
.clause h3{font-size:11px;font-weight:600;color:#6e6e73;letter-spacing:.2px;
  margin-bottom:8px}
.cl-row{display:flex;gap:10px;font-size:12px;line-height:1.7}
/* 标签定宽而不是 flex:1：两栏里「付款方式」和「SWIFT / BIC」宽度差一倍，
   不定宽时右边的值会对成锯齿。4.8em 刚好放下「SWIFT / BIC」。 */
.cl-k{flex:0 0 4.8em;color:#8a8a8e}
.cl-v{flex:1;min-width:0;color:#1d1d1f;word-break:break-word}
@media (max-width:640px){
  /* 手机上两栏会挤成每行四五个字，宁可堆起来读。 */
  .clauses{flex-direction:column;gap:16px}
  .clause+.clause{padding-left:0;border-left:0}
}
.ft{margin-top:20px;display:flex;justify-content:space-between;gap:16px;
  font-size:11px;color:#a1a1a6;line-height:1.7}
.toolbar{max-width:940px;margin:0 auto 12px;display:flex;justify-content:flex-end;
  gap:8px}
/* 按钮也走玻璃：屏幕上它是唯一可点的东西，给它一点「浮起」的层次，
   打印时整条工具栏都会隐藏，不会污染纸面。 */
.toolbar button{font:inherit;font-size:12px;padding:7px 15px;border-radius:9px;
  border:.5px solid rgba(0,0,0,.10);background:rgba(255,255,255,.62);
  -webkit-backdrop-filter:blur(20px) saturate(180%);
  backdrop-filter:blur(20px) saturate(180%);
  box-shadow:inset 0 .5px 0 rgba(255,255,255,.9),0 2px 8px rgba(0,0,0,.06);
  color:#1d1d1f;cursor:pointer;
  transition:background .16s,transform .18s cubic-bezier(.22,1,.36,1)}
.toolbar button:hover{background:rgba(255,255,255,.85)}
.toolbar button:active{transform:scale(.98)}
.hint{max-width:940px;margin:0 auto 10px;font-size:11.5px;color:#8a8a8e;
  text-align:right}
.empty{padding:40px 0;text-align:center;color:#a1a1a6;font-size:12.5px}
@media print{
  body{background:#fff;background-image:none;padding:0}
  .toolbar,.hint{display:none}
  .sheet{box-shadow:none;border:0;border-radius:0;max-width:none;padding:0}
  thead th{-webkit-print-color-adjust:exact;print-color-adjust:exact}
  tbody tr{page-break-inside:avoid}
  @page{size:A4;margin:14mm 12mm}
}
"""


def render_detail(data: dict, images: dict[int, str], lang=None, missing=None) -> str:
    from .export_locale import scope, translate_html
    from .export_view import selection
    with scope(lang or (data.get("order") or {}).get("language"), missing=missing):
        return translate_html(_render_detail(selection(data), images))


def _render_detail(data: dict, images: dict[int, str]) -> str:
    """
    生成整页 HTML。images 是 {item_id: dataURI}，由 build() 预处理好 ——
    render 保持纯函数，便于单测直接喂数据断言。
    """
    order = data["order"]
    album = data["album"]
    cur = data["currency"]
    items = data["items"]

    rows = []
    seen_bindings = set()
    for i, it in enumerate(items, 1):
        binding = it.get("binding_group_label")
        if binding and binding not in seen_bindings:
            seen_bindings.add(binding)
            rows.append(f'<tr class="binding-row"><td colspan="7">{_esc(binding)}</td></tr>')
        src = images.get(int(it["id"])) or ""
        pic = (f'<img src="{src}" alt="">' if src
               else '<div class="no">无图</div>')
        variant = it.get("variant_label") or "—"

        # 单价列显示**折后**价，有折扣时把小字原价划掉放在下面 ——
        # 客户拿「单价 × 数量」一按就等于小计；同时能看见「原价多少、
        # 给我打了多少」，谈价过程留了痕。
        eff = it.get("effective_unit_cents")
        if eff is None:
            eff = it["unit_price_cents"]
        pct = it.get("discount_percent") or 0
        reduction = int(it.get("unit_reduction_cents") or 0)
        if reduction:
            price_cell = (f'{money(eff, cur)}'
                          f'<div class="was"><s>{money(it["unit_price_cents"], cur)}</s>'
                          f' 每件减免 {money(reduction, cur)}</div>')
        elif pct:
            price_cell = (f'{money(eff, cur)}'
                          f'<div class="was"><s>{money(it["unit_price_cents"], cur)}</s>'
                          f' −{pct:g}%</div>')
        else:
            price_cell = money(eff, cur)
        source_album = (
            f'<div class="psku">{_esc(it.get("source_album_name"))}</div>'
            if it.get("source_album_id") != int(album.get("id") or 0)
            and it.get("source_album_name") else "")

        bound = it.get("binding_group_id") is not None
        last_in_group = bound and (i == len(items) or items[i].get("binding_group_id") != it["binding_group_id"])
        row_class = "bound-item" if bound else ""
        if last_in_group and not it.get("spec_text"):
            row_class += " bound-last"
        rows.append(
            f'<tr class="{row_class}">'
            f'<td class="c-n">{i}</td>'
            f'<td class="c-img">{pic}</td>'
            f'<td><div class="pname">{_esc(it["product_name"])}</div>'
            f'<div class="psku">{_esc(it["product_sku"])}</div>'
            f'{source_album}</td>'
            f'<td class="c-v">{_esc(variant)}</td>'
            f'<td class="c-price">{price_cell}</td>'
            f'<td class="c-qty">{it["qty"]}<em>{_esc(it["unit"])}</em></td>'
            f'<td class="c-sub">{money(it["subtotal_cents"], cur)}</td>'
            f'</tr>'
        )
        if it.get("spec_text"):
            classes = "param-row" + (" bound-item" if bound else "") + (" bound-last" if last_in_group else "")
            rows.append(f'<tr class="{classes}"><td colspan="7">{_esc(it["spec_text"])}</td></tr>')

    body = ("<tbody>" + "".join(rows) + "</tbody>") if rows else (
        '<tbody><tr><td colspan="7" class="empty">这张选购单还没有项目</td></tr></tbody>')

    totals_html = _totals_rows(data, cur)

    note = (f'<div class="note"><b>备注</b><br>{_esc(order.get("note"))}</div>'
            if (order.get("note") or "").strip() else "")

    customer_line = (
        f'<span><i>客户</i><b>{_esc(order.get("customer"))}</b></span>'
        if (order.get("customer") or "").strip() else ""
    )
    created = order.get("order_date") or (order.get("created_at") or "")[:10]
    from .export_view import customer_rows
    customer_details = "".join(f'<div class="customer-row"><b>{_esc(k)}</b><span>{_esc(v)}</span></div>' for k, v in customer_rows(order))
    customer_block = f'<section class="customer-info"><h3>客户资料</h3>{customer_details}</section>' if customer_details else ""
    seller_company = (data.get("profile") or {}).get("company") or ""
    stamp_data = order.get("stamp_data") or ""
    stamp_html = (f'<div class="company-confirm"><span>公司确认</span><img src="{_esc(stamp_data)}" alt="电子章"></div>'
                  if stamp_data.startswith("data:image/") else '<div class="company-confirm"><span>公司确认</span></div>')

    # ---- 表头左块：品牌 LOGO + 标题 ----
    # LOGO 是客户第一眼看到的东西，放在标题上方而不是挤在标题右边：
    # 右边已经给了单号/日期/币种，再塞一个 logo 会挤成一条。
    #
    # 需求：「主 logo 在左，客户 logo 在右」。两个都可能有、也可能都没有，
    # 所以按实际存在的拼 —— 一个 <img> 都没有时整块不出现，不留空行。
    logo_src = images.get("logo") or ""
    cust_src = images.get("custlogo") or ""
    parts = []
    if logo_src:
        parts.append(f'<img class="brand" src="{logo_src}" alt="">')
    if cust_src:
        parts.append(f'<img class="cust" src="{cust_src}" alt="">')
    logo_html = f'<div class="logos">{"".join(parts)}</div>' if parts else ""

    # ---- 表头右块：「谁在卖」----
    # 名片信息不是每张都有，逐行判断，缺哪行就整行不出现，
    # 而不是渲染一个「职位：（空）」。空标签比不显示更像故障。
    prof = _profile_lines(data.get("profile"))

    # 条款与收款。放在金额之后、页脚之前 —— 客户先看价、再看怎么付。
    raw_clauses = order.get("clauses_json") or order.get("clauses") or []
    if isinstance(raw_clauses, str):
        try:
            raw_clauses = json.loads(raw_clauses)
        except (TypeError, ValueError):
            raw_clauses = []
    clauses = _clause_block(data.get("profile"), raw_clauses)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(order.get("title") or "选购单")}</title>
<style>{CSS}
.param-row td{{font-size:11px;color:#555;background:#fafafa;padding:8px 12px;white-space:normal;overflow-wrap:anywhere;text-align:left}}
.binding-row td{{font-size:11px;font-weight:600;color:#245a88;background:#edf5ff;padding:7px 10px;border:1px solid #cfe2f7}}
.bound-item td:first-child{{border-left:1px solid #cfe2f7}}
.bound-item td:last-child{{border-right:1px solid #cfe2f7}}
.bound-last td{{border-bottom:1px solid #cfe2f7}}
.customer-info{{margin:12px 0 18px;font-size:12px;break-inside:avoid}}
.customer-info h3{{font-size:12px;margin-bottom:6px}}
.hd{{gap:18px}}
.customer-row{{display:flex;gap:14px;padding:3px 0;white-space:pre-wrap;overflow-wrap:anywhere}}
.customer-row b{{min-width:95px;flex-shrink:0;font-weight:500;color:#666}}
.seller-name{{font-size:17px;font-weight:600;margin-bottom:6px}}
tbody tr:has(+.param-row){{break-after:avoid}}
.param-row{{break-before:avoid}}
@media print{{thead{{display:table-header-group}}tfoot{{display:table-row-group}}tr{{break-inside:avoid}}}}
</style>
</head>
<body>
<div class="toolbar">
  <button onclick="window.print()">打印 / 另存为 PDF</button>
</div>
<div class="hint">按 Ctrl+P 可另存为 PDF；图片已随文件打包，转发这个 html 即可。</div>

<div class="sheet">
  <div class="hd">
    <div class="hd-l">
      {logo_html}
      <div class="seller-name">{_esc(seller_company)}</div>
      <h1>形式发票</h1><div class="sub">{_esc(order.get("title") or "选购单")}</div>
      <div class="sub">{_esc(album["name"])} · 共 {data["count"]} 项 · 合计 {data["qty_total"]} 件</div>
    </div>
    <div class="right">
      单号 <b>{_esc(order.get("no") or _db.selection_no(order["id"]))}</b><br>
      日期 <b>{_esc(created)}</b><br>
      币种 <b>{_esc(cur)}</b>
      {prof}
    </div>
  </div>

  <div class="meta">
    {customer_line}
    <span><i>数量合计</i><b>{data["qty_total"]}</b></span>
  </div>

  {customer_block}
  <table>
    <thead>
      <tr>
        <th class="c-n">#</th>
        <th class="c-img">图片</th>
        <th>产品名称</th>
        <th>型号</th>
        <th class="c-price">单价</th>
        <th class="c-qty">数量</th>
        <th class="c-sub">小计</th>
      </tr>
    </thead>
    {body}
    <tfoot>
      {totals_html}
    </tfoot>
  </table>

  {note}

  {clauses}

  {stamp_html}

  <div class="ft">
    <span>{_esc(order.get("no") or _db.selection_no(order["id"]))} · {_esc(created)}</span>
  </div>
</div>
</body>
</html>
"""


def build(
    conn: sqlite3.Connection,
    selection_id: int,
    out_root: Optional[Path] = None,
    lang: str | None = None,
) -> dict:
    """
    生成并落盘，返回文件信息。同名文件覆盖 —— 同一张单反复点「分享」
    不该在磁盘上堆出十个版本，客户手上的永远是最新导出的那一份。
    """
    data = _db.selection_detail(conn, selection_id)
    album_id = int(data["album"]["id"])

    images: dict[int, str] = {}
    for it in data["items"]:
        images[int(it["id"])] = _inline_image(
            conn, int(it.get("source_album_id") or album_id), it.get("image_id"))

    # 品牌 LOGO 也内联。键用字符串 "logo" 而不是 int：
    # images 的主键是明细 id（int），塞一个哨兵整数进去迟早撞上。
    # render_detail 只按 images.get("logo") 取，混用不会互相干扰。
    logo_src = _inline_branding(conn, album_id, "logo")
    if logo_src:
        images["logo"] = logo_src

    # 客户 LOGO 同一条路。它是「这次发给谁」而不是「这本画册的品牌」，
    # 但仍然挂在册上存 —— 一张单一个客户，同一本册对不同客户要换图的话，
    # 用户在发单前换一次即可，不必为每个客户各建一本画册。
    cust_src = _inline_branding(conn, album_id, "custlogo")
    if cust_src:
        images["custlogo"] = cust_src

    html = render_detail(data, images, lang=lang)

    root = Path(out_root) if out_root else SELECTIONS_DIR
    root.mkdir(parents=True, exist_ok=True)
    base = safe_name(f"{data['order'].get('title') or '选购单'}"
                     f"_{data['order'].get('customer') or ''}")
    name = f"{base}_{_db.selection_no(selection_id)}.html"
    path = root / name
    path.write_text(html, encoding="utf-8")

    return {
        "ok": True,
        "selection_id": selection_id,
        "path": str(path),
        "filename": name,
        "size_bytes": path.stat().st_size,
        "count": data["count"],
        "total_cents": data["total_cents"],
        "currency": data["currency"],
        "images": sum(1 for v in images.values() if v),
    }
