"""
文件名 → 型号 的匹配规则。

为什么单独一个模块
------------------
这是整套导入流程里唯一「猜」的地方。猜错的代价很具体：把 A 产品的图挂到
B 产品上，客户看到的画册是错图，而这件事不会报错、不会崩，只会在发出去
之后被客户指出来。所以规则必须能单独跑测试、能肉眼复核每一条判定理由。

规则（按优先级）
----------------
1. 精确：去掉扩展名后，型号与文件名（都规范化）完全相等
2. 包含：型号的字母数字串是文件名的字母数字串的子串，取最长者
3. 数字边界：命中段之后紧跟数字的候选一律淘汰
       WX-360.jpg  不能命中 WX-3  /  WX-36
       FL-200.jpg  不能命中 FL-20
   这条是整个规则里最关键的一条。没有它，「长型号包含短型号」的产品线
   （FL-20 / FL-200 / FL-2000）会大面积错配。
4. 尾部允许字母：FL200A.jpg 归 FL-200。型号后带版本字母是常见命名习惯，
   而数字连写不是。
5. 短型号（字母数字 ≤ 2 位）只认「文件名开头」的匹配。2 位串在任何
   文件名里几乎必然出现，允许中间命中等于随机分配。

多个候选同长度 → 返回 ambiguous，交给人工认领，绝不赌一个。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, Optional

# 只去最后一层扩展名。产品名里带点的情况（v1.2）不该被吃掉。
_EXT = re.compile(r"\.[A-Za-z0-9]{1,5}$")
_NON_ALNUM = re.compile(r"[^0-9A-Z]")
_DIGIT = re.compile(r"[0-9]")

SHORT_SKU_LEN = 2


def normalize_text(s: str) -> str:
    """
    NFKC 把全角字母数字符号折成半角（ＦＬ－２００ → FL-200），
    再统一大写。中文原样保留，后续按「非字母数字」整段丢弃。
    """
    return unicodedata.normalize("NFKC", s or "").upper()


def basename(path: str) -> str:
    """兼容 Windows 反斜杠和浏览器给的 webkitRelativePath。"""
    return (path or "").replace("\\", "/").rsplit("/", 1)[-1]


def strip_ext(name: str) -> str:
    return _EXT.sub("", basename(name))


def sku_key(sku: str) -> str:
    """型号的字母数字指纹：FL-200 / FL 200 / fl_200 → FL200"""
    return _NON_ALNUM.sub("", normalize_text(sku))


def file_key(filename: str) -> str:
    """文件名的字母数字指纹：'2026画册_FL-200 正面.jpg' → '2026FL200'"""
    return _NON_ALNUM.sub("", normalize_text(strip_ext(filename)))


def exact_key(filename: str) -> str:
    """
    只做大小写/全半角归一、保留分隔符的键，用于「精确相等」判定。
    这样 'FL-200.jpg' == 'FL-200'，但 'FL200.jpg' != 'FL-200'。
    """
    return normalize_text(strip_ext(filename)).strip()


def natural_key(name: str) -> tuple:
    """
    同一产品内多张图的排序键：01 / 02 / 10 按数字大小排，
    而不是按字符串排成 01 / 02 / 10 / 1 的顺序。
    """
    parts = re.split(r"(\d+)", normalize_text(basename(name)))
    return tuple((int(p) if p.isdigit() else p) for p in parts if p != "")


@dataclass
class MatchResult:
    sku: Optional[str] = None
    reason: str = "none"          # exact | contains | ambiguous | none
    candidates: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.sku is not None

    def as_dict(self) -> dict:
        return {"sku": self.sku, "reason": self.reason,
                "candidates": self.candidates}


def _key_with_map(filename: str) -> tuple[str, str, list[int]]:
    """
    返回 (字母数字串, 归一化原串, 位置映射)。

    为什么还要位置映射
    ------------------
    只看字母数字串无法区分这两种文件名：
        SL-60-1.jpg    第 1 张图，应该归 SL-60
        SL-601.jpg     另一个型号，不该归 SL-60
    两者去掉分隔符后都是 SL601。差别只在「那个 1 前面有没有分隔符」，
    所以必须能把指纹位置映射回原串，检查是不是紧挨着。
    """
    norm = normalize_text(strip_ext(filename))
    chars: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(norm):
        if ("0" <= ch <= "9") or ("A" <= ch <= "Z"):
            chars.append(ch)
            idx.append(i)
    return "".join(chars), norm, idx


def _tail_ok(fkey: str, norm: str, idx: list[int], start: int, length: int) -> bool:
    """
    命中段紧挨着的下一个字符若是数字，说明型号其实更长，淘汰。

    只要中间隔了任何分隔符（- _ 空格 中文）就不算紧挨。

        FL-2000.jpg  vs FL-200   → 0 紧邻 0，淘汰
        SL-60-1.jpg  vs SL-60    → 中间有 '-'，放行（这是序号）
        FL200A.jpg   vs FL-200   → 后面是字母，放行（版本后缀）
    """
    nxt = start + length
    if nxt >= len(fkey):
        return True
    if not _DIGIT.match(fkey[nxt]):
        return True
    last_src = idx[nxt - 1]
    nxt_src = idx[nxt]
    return nxt_src != last_src + 1


def _all_starts(fkey: str, needle: str) -> list[int]:
    out, i = [], fkey.find(needle)
    while i >= 0:
        out.append(i)
        i = fkey.find(needle, i + 1)
    return out


# 这些字符出现在短型号前面不算「有前缀」。中文和字母数字才算。
_DECOR = " \t-_.,()[]{}<>（）【】《》·、;:+&'\""


def _head_ok(norm: str, idx: list[int], start: int) -> bool:
    """
    短型号必须出现在文件名开头（前面最多只有分隔符）。

    为什么需要它：'产品A1图.jpg' 去掉中文后指纹也是 'A1'，
    在指纹串上它和 'A1_正面.jpg' 长得一模一样，只有回到原串看位置才分得开。
    """
    pos = idx[start]
    return norm[:pos].strip(_DECOR) == ""


def match_one(filename: str, skus: Iterable[str]) -> MatchResult:
    """单个文件名对一组型号。skus 里的空型号会被忽略。"""
    ek = exact_key(filename)
    fkey, norm, idx = _key_with_map(filename)
    if not fkey:
        return MatchResult()

    table: list[tuple[str, str]] = []       # (原型号, 指纹)
    for s in skus:
        k = sku_key(s)
        if k:
            table.append((s, k))

    # 1) 精确相等。'FL-200.jpg' 与型号 'FL-200' 归一后完全相同。
    exact = [s for s, _ in table if normalize_text(s).strip() == ek]
    if len(exact) == 1:
        return MatchResult(exact[0], "exact", exact)
    if len(exact) > 1:
        # 两个型号只差大小写/全角，是脏数据，不能替用户挑
        return MatchResult(None, "ambiguous", exact)

    # 2) 包含匹配
    hits: list[tuple[str, str, int]] = []       # (指纹, 原型号, 起始位)
    for s, k in table:
        starts = _all_starts(fkey, k)
        # 短型号只认「从文件名开头起算」，否则 2 位串在长文件名里几乎必然出现
        if len(k) <= SHORT_SKU_LEN:
            starts = [st for st in starts if _head_ok(norm, idx, st)]
        for st in starts:
            if _tail_ok(fkey, norm, idx, st, len(k)):
                hits.append((k, s, st))
                break

    if not hits:
        return MatchResult()

    # 3) 谁最长。
    #    最长命中如果完整盖住了其他命中的位置，说明它们只是「同一型号的写法差异」
    #    （HG-400A 里套着 HG-400），取最长的那个是对的。
    #    若命中的位置互不相干，那就是文件名里真的写了两个型号（对比图），
    #    交给人工，绝不赌。
    top = max(len(k) for k, _, _ in hits)
    covering = [
        h for h in hits if len(h[0]) == top
        and all(h[2] <= o[2] and o[2] + len(o[0]) <= h[2] + len(h[0]) for o in hits)
    ]

    names: list[str] = []
    for h in (covering or hits):
        if h[1] not in names:
            names.append(h[1])

    if len(covering) == 1 and len(names) == 1:
        return MatchResult(names[0], "contains", names)
    return MatchResult(None, "ambiguous", names)


# ---------------------------------------------------------------- 路径与文件夹

# 型号长什么样：字母打头，中间可有分隔符，跟着数字，尾部可带一个版本字母。
#   命中：FL-200  GK80  SL 60  HG-400A  WX360
#   不命中：LED投光灯（纯字母）  01（纯数字）  2026画册（数字打头）  E2E（字母段只有 1 位）
#
# 字母段要求 ≥ 2 位，是为了挡住「字母+数字+字母」的三字组合。
# 目录名 _e2e_src / D2 素材 / A1 图 都会被抠出单个字母+数字，
# 而这种短串在英文缩写里到处都是，认成型号就会凭空建出产品。
_SKU_TOKEN = re.compile(
    r"(?<![0-9A-Za-z])[A-Za-z]{2,6}[ _\-]?[0-9]{1,6}[A-Za-z]?(?![0-9A-Za-z])"
)


def split_dirs(path: str) -> list[str]:
    """
    相对路径拆成目录段，去掉文件名。'产品图/FL-200/01.jpg' → ['产品图', 'FL-200']

    浏览器给的是 webkitRelativePath，用 / 分隔；本地路径可能是 \\。
    """
    parts = [p for p in (path or "").replace("\\", "/").split("/") if p]
    return parts[:-1] if len(parts) > 1 else []


def extract_sku(text: str) -> Optional[str]:
    """
    从文件夹名里抠型号。'LED投光灯FL-200' → 'FL-200'，抠不出返回 None。

    为什么取最后一个而不是第一个
    ----------------------------
    'LED投光灯FL-200' 里 LED 只有字母，不会被 _SKU_TOKEN 命中，
    但 'FL200 系列 SL-60' 这类名字两个都可能命中。产品命名习惯是
    「品类 + 型号」，型号在后面，所以取最后一个。
    """
    found = _SKU_TOKEN.findall(normalize_text(text))
    if not found:
        return None
    return found[-1].strip()


# 品类栏位：型号前面那一段去掉装饰符号后的中文/字母描述。
# 只允许这些字符留在品类里，避免把「-」「/」「(」之类的排版符号也塞进去。
_CATEGORY_STRIP = " \t-_.,:;|/\\()[]{}<>（）【】《》·、+&'\""

# 空白（含 NFKC 折过来的全角空格）。品类名里空格不承载语义。
_WS = re.compile(r"\s+")


def normalize_category(text: str) -> str:
    """
    品类归一化：全角折半角，然后去掉首尾与内部全部空白。

    为什么必须去掉内部空白
    ----------------------
    同一个品类有两种常见写法：

        文件夹名  LED投光灯FL-200   → 拆出「LED投光灯」
        产品名    LED 投光灯 FL-200  → 拆出「LED 投光灯」

    中英混排时在拉丁字母和中文之间加空格是排版习惯，不是两个品类。
    但它们在筛选芯片上会显示成两行、各自带一份产品数，用户按品类
    批量调价时只能改到其中一半 —— 而且看不出为什么另一半没动。

    中文品类名里空格不承载语义，所以统一去掉，定一个规范形。
    """
    s = unicodedata.normalize("NFKC", text or "")
    return _WS.sub("", s)


def split_folder_name(text: str) -> tuple[str, str]:
    """
    把文件夹名拆成 (品类, 型号)。'LED投光灯FL-200' → ('LED投光灯', 'FL-200')

    为什么要拆
    ----------
    导入时产品名直接取文件夹名，是「LED投光灯FL-200」这个整体。
    但品类是有用的信息：画册分组、按品类批量套价格规则、客户按品类筛选，
    都要靠它。「LED投光灯」这个前缀丢掉之后，只能靠人再录一遍。

    拆不出来时品类返回空串，型号原样返回 —— 宁可不拆，也不硬切。
    切错的品类（比如把「SL-60 加强版」的「加强版」当品类）
    会在界面上显示成一个假的分类，比留空更糟。
    """
    raw = (text or "").strip()
    if not raw:
        return "", ""

    m = None
    for m in _SKU_TOKEN.finditer(normalize_text(raw)):
        pass                    # 取最后一个，与 extract_sku 一致
    if m is None:
        # 型号都抠不出来，就不能说「型号前面那段」是品类 ——
        # 那等于把整个名字当分类。'老产品' → ('老产品', '') 会让
        # 每个认不出的产品自成一个品类，芯片上排出一串只含一个产品的假分类。
        return "", ""

    # 用归一化串的匹配位置回切原串。NFKC 会让个别字符改变长度
    # （全角字母变半角），所以按比例映射而不是直接用下标。
    norm = normalize_text(raw)
    start_n, end_n = m.start(), m.end()
    if len(norm) == len(raw):
        start, end = start_n, end_n
    else:
        start = min(len(raw), round(start_n * len(raw) / len(norm)))
        end = min(len(raw), round(end_n * len(raw) / len(norm)))

    sku = raw[start:end].strip()
    category = normalize_category(raw[:start].strip(_CATEGORY_STRIP))
    return category, sku


def is_numeric_name(text: str) -> bool:
    """纯数字目录名（01、2026）几乎都是导出工具建的临时层级，不该当成产品。"""
    s = normalize_text(text).strip()
    return bool(s) and s.replace(" ", "").isdigit()


@dataclass
class PathMatch:
    """一张图的归属判定，带上是靠文件夹还是靠文件名认出来的。"""
    product_sku: Optional[str] = None      # 命中已有产品的型号
    folder_sku: Optional[str] = None       # 从文件夹名抠出来的型号（可能要新建）
    folder: str = ""                       # 归属的文件夹名（新建产品时当产品名用）
    matched_by: str = "none"               # folder | file | none
    reason: str = "none"
    candidates: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"product_sku": self.product_sku, "folder_sku": self.folder_sku,
                "folder": self.folder, "matched_by": self.matched_by,
                "reason": self.reason, "candidates": self.candidates}


def match_path(path: str, skus: Iterable[str]) -> PathMatch:
    """
    文件夹名优先，文件名兜底。

    为什么文件夹优先
    ----------------
    'LED投光灯FL-200/01.jpg' 里的 01.jpg 不含任何型号信息，
    型号只在文件夹名上。反过来 'FL-200 正面.jpg' 落在根目录时，
    文件夹名是画册名，只会误伤。

    从最内层目录往外找：'产品图/FL-200/细节/01.jpg' 该归 FL-200，
    而不是归 '细节'（认不出型号就继续往上）。

    「优先」到底优先到什么程度
    --------------------------
    只要文件夹名里能抠出型号，就不再看文件名 —— 即使那个型号库里还没有、
    即使文件名里写的是另一个已有型号。'工矿灯GK-80/FL-200_正面.jpg'
    归 GK-80 而不是 FL-200：图的存放位置是用户整理过的意图，
    文件名常常是搬过来时留下的旧名字。

    代价是文件夹名起错会建出一个多余产品（比挂错图更容易发现和删除），
    而且规则可以一句话说清 —— 一会儿按文件夹、一会儿按文件名的行为，
    用户永远学不会。
    """
    skus = [s for s in skus if (s or "").strip()]
    dirs = split_dirs(path)
    named = [d for d in dirs if not is_numeric_name(d)]

    # 第一轮：文件夹名对上库里已有的型号
    for d in reversed(named):
        m = match_one(d, skus)
        if m.sku:
            return PathMatch(product_sku=m.sku, folder=d, matched_by="folder",
                             reason=m.reason, candidates=m.candidates)
        if m.reason == "ambiguous":
            # 文件夹名能对上两个型号，别再往下猜，交给人工
            return PathMatch(folder=d, matched_by="folder",
                             reason="ambiguous", candidates=m.candidates)

    # 第二轮：文件夹名里抠出一个库里还没有的型号 —— 上层可以据此建产品
    for d in reversed(named):
        s = extract_sku(d)
        if s:
            return PathMatch(folder_sku=s, folder=d, matched_by="folder",
                             reason="none")

    # 第三轮：文件名兜底（根目录的散图、或者文件夹名里压根没型号）
    name = basename(path)
    if name:
        m = match_one(name, skus)
        if m.sku:
            return PathMatch(product_sku=m.sku, folder=dirs[-1] if dirs else "",
                             matched_by="file", reason=m.reason,
                             candidates=m.candidates)
        if m.reason == "ambiguous":
            return PathMatch(folder=dirs[-1] if dirs else "", matched_by="file",
                             reason="ambiguous", candidates=m.candidates)

    # 全都没型号 —— 记下最内层那个有意义的目录名，供「待认领」分组显示。
    # 用 named 而不是 dirs[-1]：'FL-700/01/02.jpg' 的分组应该是 FL-700，
    # 不是那个纯数字的临时目录 01。
    leaf = named[-1] if named else (dirs[-1] if dirs else "")
    return PathMatch(folder=leaf, reason="none")


def pick_product(filename: str, products: list[dict]) -> MatchResult:
    """
    products: [{sku, ...}]。返回 MatchResult，sku 为命中的型号。
    重复型号取第一条 —— 型号在同一个画册里重复属于导入脏数据，
    这里不替用户判断，归到先出现的那条。
    """
    skus: list[str] = []
    for p in products:
        s = (p.get("sku") or "").strip()
        if s and s not in skus:
            skus.append(s)
    return match_one(filename, skus)


def summarize(results: dict[str, MatchResult]) -> dict:
    """批量结果的计数，给上传接口回给前端。"""
    n_ok = sum(1 for r in results.values() if r.ok)
    n_amb = sum(1 for r in results.values() if r.reason == "ambiguous")
    return {
        "matched": n_ok,
        "ambiguous": n_amb,
        "unmatched": len(results) - n_ok - n_amb,
    }
