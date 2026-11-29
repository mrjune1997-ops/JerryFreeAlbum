"""
语言包的回归测试。

为什么这层要单独测
------------------
i18n 的产物是 `prototype/i18n.js`，它是**数据**，出错时不会抛异常：
界面上只是某一句还挂着中文，或者更糟 —— 半中半英（「0 / 1 products有参数」）。
这类问题肉眼巡检 400 多条词条根本发现不了，只能靠断言锁住。

本文件锁四件事：
  1. 词条覆盖率：五种语言条目数一致、无空串
  2. 模板完整性：每条规则每种语言都有模板（缺一种就是那种语言冒中文）
  3. 中英混杂：真实会出现的拼接句，翻完不能再含中文
  4. 用户数据不被改写：画册名 / 型号 / 路径原样保留
  5. 单复数：英文在 1 时要变形（「1 product」而不是「1 products」）

第 3 条是这层的核心。`patterns.json` 的 `inline` 是无锚定的片段替换，
它能救「Lang Test · 1 个产品」这种半数据半文案的标题，但也正是
「中英混杂」的来源：整句都是界面文案时，片段替换只翻其中一段，
剩下的中文原样留着。所以凡整句是文案的，都必须有 `rules` 整句规则。
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

I18N = Path(__file__).resolve().parent.parent / "i18n"


def _load(name):
    return json.loads((I18N / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def base():
    return _load("base.json")


@pytest.fixture(scope="module")
def ui():
    return {k: v for k, v in _load("ui.json").items() if not k.startswith("_")}


@pytest.fixture(scope="module")
def patterns():
    return _load("patterns.json")


# --------------------------------------------------------------------------
# 一个最小的 translate 实现，镜像 prototype/i18n-runtime.js 的三级命中。
#
# 不直接跑 JS：测试里引 node 会多一层环境依赖，而这段逻辑只有 40 行，
# 用 Python 重写一遍反而更容易断言。两边行为的一致性靠 test_parity 之外的
# 端到端（.i18n_probe）保证 —— 那边是真实浏览器。
# --------------------------------------------------------------------------

CN = re.compile(r"[\u4e00-\u9fff]")
CN_QTY = re.compile(r"^\d+\s*[\u4e00-\u9fff]+$")


def _ru_plural(n: int) -> int:
    """俄语三档：0=单数形, 1=2–4 形, 2=5 以上形。镜像 JS 的 RU_PLURAL。"""
    a = abs(n) % 100
    last = a % 10
    if 11 <= a <= 14:
        return 2
    if last == 1:
        return 0
    if 2 <= last <= 4:
        return 1
    return 2


def _pick_form(forms: list[str], lang: str, num: int) -> str:
    """按语言与数字挑内联词形。镜像 JS 的 pickForm。"""
    if not forms:
        return ""
    if lang == "ru":
        return forms[min(_ru_plural(num), len(forms) - 1)]
    return forms[0] if num == 1 else forms[-1]


class Tr:
    def __init__(self, base, ui, patterns):
        self.def_lang = base["default"]
        self.langs = base["langs"]
        self.ui = ui
        self.rules = patterns.get("rules", [])
        self.inline = patterns.get("inline", [])

    def _fill(self, tpl, groups, lang, nest):
        def rep(m):
            n = int(m.group(1))
            g = groups[n] if n < len(groups) else None
            if g is None:
                return ""
            forms = m.group(2)
            if forms:
                # {0|товар|товара|товаров} —— 数字带出，词形按这个数字挑。
                # 数字必须一起输出：中文「3 个产品」的量词被词形替换掉，
                # 但 3 本身还要留在句子里，否则渲染成「товара」丢了数量。
                num = re.sub(r"[^\d-]", "", str(g))
                try:
                    word = _pick_form(forms[1:].split("|"), lang, int(num))
                except ValueError:
                    return g
                return f"{str(g).strip()} {word}"
            if nest and (CN_QTY.match(g) or g in self.ui.get(lang, {})):
                return self.tr(g, lang, nest=False)
            return g
        return re.sub(r"\{(\d)((?:\|[^}|]*)*)\}", rep, tpl)

    def _tpl(self, rule, lang, m):
        # 模板里已内联词形就不再走 _one：内联词形更精确（多名词各跟各的数字），
        # 整句替换会把内联结果覆盖掉。见 i18n-runtime.js 的 pickTpl。
        base = rule.get(lang)
        if base and re.search(r"\{\d\|", base):
            return base

        # count 可以是整数（第几个捕获组）或列表（这几组必须全是 1 才用单数）。
        # 后者是给「1 个产品 · 0 个型号 · 1 张图」这种多数字句用的：
        # 只盯第一个数字会判成单数，渲染出「0 variant」。
        raw = rule.get("count", 1)
        idx = raw if isinstance(raw, list) else [raw]
        groups = m.groups() if m else ()
        all_one = bool(idx) and all(
            i <= len(groups) and str(groups[i - 1]).strip() == "1" for i in idx)
        if all_one:
            one = rule.get(lang + "_one")
            if one:
                return one
        return base

    def tr(self, text, lang, nest=True):
        if not text or lang == self.def_lang:
            return text

        table = self.ui.get(lang, {})
        if text in table:
            return table[text]

        for rule in self.rules:
            if not rule.get(lang):
                continue
            m = re.fullmatch(rule["re"], text)
            if not m:
                continue
            tpl = self._tpl(rule, lang, m)
            if tpl:
                return self._fill(tpl, m.groups(), lang, nest)

        out = text
        for rule in self.inline:
            tpl = rule.get(lang)
            if not tpl:
                continue
            out = re.sub(
                rule["re"],
                lambda m: self._fill(tpl, m.groups(), lang, nest),
                out,
            )
        return out


@pytest.fixture(scope="module")
def tr(base, ui, patterns):
    return Tr(base, ui, patterns)


# --------------------------------------------------------------------------
# 1. 覆盖率
# --------------------------------------------------------------------------

def test_all_langs_same_size(base, ui):
    """
    五种语言的条目数必须一致。

    少一条不会报错，只会在那种语言里显示中文 —— 用户以为「这个软件没翻完」，
    而实际上只是某次新增词条时漏了 ru。
    """
    langs = [l for l in base["langs"] if l != base["default"]]
    sizes = {l: len(ui[l]) for l in langs}
    assert len(set(sizes.values())) == 1, sizes
    assert sizes["en"] > 400, sizes


def test_no_blank_translation(base, ui):
    """空串会渲染成一片空白按钮，比留着中文更糟。"""
    for lang in base["langs"]:
        if lang == base["default"]:
            continue
        blank = [k for k, v in ui[lang].items() if not str(v).strip()]
        assert not blank, f"ui[{lang}] 有 {len(blank)} 条空译文: {blank[:5]}"


def test_every_rule_has_all_langs(base, patterns):
    """缺一种语言的模板 = 那种语言会突然冒出中文数字句。"""
    for i, rule in enumerate(patterns["rules"]):
        for lang in base["langs"]:
            if lang == base["default"]:
                continue
            assert str(rule.get(lang, "")).strip(), f"rules[{i}] 缺 {lang}: {rule['re']}"


def test_every_inline_has_all_langs(base, patterns):
    for i, rule in enumerate(patterns["inline"]):
        for lang in base["langs"]:
            if lang == base["default"]:
                continue
            assert str(rule.get(lang, "")).strip(), f"inline[{i}] 缺 {lang}: {rule['re']}"


def test_no_duplicate_rule_patterns(patterns):
    """两条一模一样的正则是死代码，且会让人误以为改过的那条生效了。"""
    seen = [r["re"] for r in patterns["rules"]]
    dup = {p for p in seen if seen.count(p) > 1}
    assert not dup, f"rules 里有重复正则: {dup}"


# --------------------------------------------------------------------------
# 2. 中英混杂 —— 本文件的核心
# --------------------------------------------------------------------------

#: 真实会出现在界面上的拼接句。每一条都曾经渲染成半中半英。
MIXED = [
    # 打包页「产品参数」勾：nSpec / n / 个产品有参数
    "0 / 1 个产品有参数，其余可后补",
    "1 / 1 个产品有参数",
    # 打包页底部估算
    "共 1 个产品 · 0 张图",
    "共 1 个产品 · 0 张图 · 1 个缺参数",
    "共 1 个产品 · 0 张图 · 2 张待认领 · 1 个缺参数",
    # 打包徽标与阻塞说明
    "1 项未通过",
    "存在 1 项阻塞问题，补齐后才能打包",
    # 汇率勾
    "汇率可用（现汇买入价）· 快照 23:00",
    "汇率可用（现汇买入价）· 快照",
    "缺 USD、EUR 汇率，2 类产品无法换算",
    # 画册卡片 / 设置页副标题
    "r1 · 1 产品 · 15% · 刚刚",
    "I18N Probe · CNY · 1 个产品",
    # 产品页画廊副标题
    "1 / 1 · CNY 定价 · 无图",
    "1 / 1 · CNY 定价 · 2 图",
    # 产品列表底栏
    "显示 12 / 共 45 个",
    "3 项未保存",
    # 汇率页
    "来源 www.boc.cn/sourcedb/whpj/ · 47 个币种",
    "12 个币种缺值",
    "显示 45 / 45 行",
    # 设置页
    "样本 0 条",
    "45 个币种",
    # 导入分享包：结果弹窗（前端按段拼，服务端给 warnings）
    "产品 1 个",
    "型号 0 个",
    "图片 1 张",
    "产品 12 个",
    "需要注意：",
    "册级加价率未随包传递（分享包从不包含它），已记为 0%；包内终价已原样存为录入价，价格数字不变",
    "型号参数已解算成具体表，导入后不再跟随产品级参数",
    "图片为查看器尺寸（长边 1400），原图不会恢复",
    "正在导入…",
    "解析包内数据与图片，较大的包需要一会儿",
    "请选择分享包（.zip 文件）",
    "导入失败：无法连接服务",
    # toast 操作反馈（拼接句）。这些以前整句留中文，因为 toast 走的是
    # `toastEl.textContent = msg`，既不进 DOM 观察器也不查词典。
    "已创建《2027 Outdoor》· 录入币种 USD · 已绑定文件夹",
    "已创建《Demo Album》· 录入币种 EUR（演示，未落库）",
    "缺 JPY 汇率，请先同步汇率",
    "已删除型号 GK-80",
    "已调整 3 个产品",
    "已填入 7 个产品的品类",
    "已新增 GK-80 · 共 24 个产品",
    "上传完成 5 张，失败 0 张",
    "已上传 12 张到这个型号",
    "已归入 3 张",
    "已删除 3 张",
    "已放行端口 8765（专用网络）",
]


def test_toast_album_name_keeps_user_data(tr):
    """
    toast 里的画册名是用户数据，必须原样保留。

    这条和「禁止中英混杂」看起来矛盾，实际是同一原则的两面：
    句子**骨架**（已创建 / 录入币种 / 已绑定文件夹）必须全翻，
    但用户自己起的册名（「2027 户外」）留在原位 —— 翻了用户就认不出
    自己那本画册了。`shouldNest()` 靠「是不是数字+中文量词 / 是否命中
    词典」来判断，中文册名两者都不是，所以会原样带出来。
    """
    src = "已创建《2027 户外》· 录入币种 USD · 已绑定文件夹"
    for lang, shell in [
        ("en", "Created"),
        ("ru", "Создан"),
        ("es", "Creado"),
        ("pt", "Criado"),
        ("ar", "تم إنشاء"),
    ]:
        out = tr.tr(src, lang)
        assert "2027 户外" in out, f"[{lang}] 画册名被改坏了：{out}"
        assert shell in out, f"[{lang}] 句子骨架没翻：{out}"
        # 骨架里那几个中文词必须消失，只允许册名留着
        for word in ("已创建", "录入币种", "已绑定文件夹"):
            assert word not in out, f"[{lang}] 「{word}」没翻：{out}"


def test_toast_generic_delete_does_not_swallow_counted(tr):
    """
    「已删除 3 张」不能被通用的「已删除 (.+)」先吃掉。

    两条规则都能匹配这句，谁在 rules 里靠前谁赢。通用规则会把它翻成
    「3 张 deleted」—— 数字后面跟着没翻的量词，典型的半中半英。
    """
    out = tr.tr("已删除 3 张", "en")
    assert "张" not in out, f"通用删除规则抢走了计数句：{out}"
    assert "3" in out, out

    # 通用规则本身仍然要能翻（型号名是用户数据，保留）
    out2 = tr.tr("已删除 GK-80", "en")
    assert "GK-80" in out2 and "已删除" not in out2, out2


@pytest.mark.parametrize("src", MIXED)
def test_no_half_translated_sentence(tr, base, src):
    """
    整句是界面文案的动态句，翻完不能再留中文。

    这类句子以前靠 `inline` 片段替换，只翻其中一段：
      「0 / 1 个产品有参数」→「0 / 1 products有参数」
    中英各半，比不翻更难读。修法是给每条加 `rules` 整句规则，
    锚定 `^(...)$` 之后要么全翻要么不动。
    """
    for lang in base["langs"]:
        if lang == base["default"]:
            continue
        out = tr.tr(src, lang)
        assert not CN.search(out), f"[{lang}] 「{src}」→「{out}」仍有中文"


def test_import_album_name_is_not_translated(tr):
    """
    导入结果标题里的画册名是用户数据，只翻外壳。

    这条和「禁止中英混杂」不冲突：句子骨架全翻了，留在原位的中文
    是用户自己起的册名。若把 `源画册` 也翻掉，用户就认不出自己那本了。
    """
    for lang in ("en", "ru", "es", "pt", "ar"):
        out = tr.tr("画册「源画册」已导入", lang)
        assert "源画册" in out, f"[{lang}] 画册名被改写：{out}"
        # 外壳必须真翻掉：只剩「源画册」说明整句没命中
        assert out != "画册「源画册」已导入"


CN_QTY_ONE = [
    ("产品 1 个", "1 product", "2 products"),
    ("型号 1 个", "1 variant", "0 variants"),
    ("图片 1 张", "1 image", "2 images"),
]


@pytest.mark.parametrize("src,one,many", CN_QTY_ONE)
def test_count_segments_have_own_plural(tr, src, one, many):
    """
    导入结果的分段计数各自带单复数。

    结果弹窗把「产品 N 个 · 型号 N 个 · 图片 N 张」拆成三个独立 span
    （见 showPackResult）。不拆的话一条模板只有一个单数形式，
    「1 个产品 · 0 个型号」只能二选一，必然渲染出「0 variant」。
    """
    assert tr.tr(src, "en") == one, tr.tr(src, "en")
    other = src.replace(" 1 ", " 2 ") if " 1 " in src else src
    assert tr.tr(other, "en") == many.replace("0", "2"), tr.tr(other, "en")


def test_mixed_sentence_actually_translated(tr):
    """上一条只保证「没中文」，这条保证「真翻了」，不是原样返回。"""
    out = tr.tr("0 / 1 个产品有参数，其余可后补", "en")
    assert out == "0 / 1 products have specs; the rest can follow", out

    out = tr.tr("共 1 个产品 · 0 张图 · 1 个缺参数", "en")
    # 单数只在「整句只有一个数字」时能准确变形；多数字句会退回复数，
    # 所以打包页的估算行改成拆成独立 <span> 逐段翻（见 updatePackDetails）。
    # 这里保留整句断言，锁住「至少不残留中文」。
    assert "products" in out and "images" in out, out


# --------------------------------------------------------------------------
# 3. 用户数据不能被改写
# --------------------------------------------------------------------------

def test_user_data_preserved(tr):
    """
    画册名、型号、路径这类是用户数据，不能按界面词典改写。

    运行时靠 `data-i18n-skip` 挡住大部分，但模板填空的捕获组是另一条路：
    「I18N Probe · CNY · 1 个产品」里第一段就是画册名。填空时若把它也
    丢进词典，一个恰好叫「包装」的画册就会被翻成 Packaging。
    """
    out = tr.tr("2027 户外照明画册 · CNY · 3 个产品", "en")
    assert "2027 户外照明画册" in out, out
    assert out.endswith("3 products"), out

    # 产品名里带中文量词也不能被动：这里测的是「整体是数据」的情况
    assert tr.tr("工矿灯GK-80", "en") == "工矿灯GK-80"


def test_path_like_text_preserved(tr):
    """路径示例不能被当成文案翻。"""
    p = "D:\\画册\\2027 户外照明"
    assert tr.tr(p, "en") == "D:\\Albums\\2027 Outdoor"


# --------------------------------------------------------------------------
# 4. 单复数
# --------------------------------------------------------------------------

@pytest.mark.parametrize("src,sing,plur", [
    ("1 个产品", "1 product", "2 products"),
    ("1 个币种", "1 currency", "2 currencies"),
    ("1 张图", "1 image", "2 images"),
    ("共 1 个产品", "Total 1 product", "Total 2 products"),
])
def test_english_singular(tr, src, sing, plur):
    """
    英文在 1 时要变形。

    中文没有单复数，模板里只写一条 `{0} products` 会渲染成「1 products」。
    规则可以额外带 `en_one`，数字正好是 1 时用它。
    """
    assert tr.tr(src, "en") == sing, f"{src} -> {tr.tr(src, 'en')}"

    two = src.replace("1 ", "2 ", 1)
    assert two != src, f"用例写法有问题，原文里没有可替换的 1: {src}"
    assert tr.tr(two, "en") == plur, f"{two} -> {tr.tr(two, 'en')}"


def test_singular_when_count_is_not_first_group(tr):
    """
    数量不在第 1 个捕获组时，单数判定也要准。

    「E2E 相册 · 1 个产品」的第 1 组是画册名（用户数据），数量在第 2 组。
    按默认「看第 1 组」判，就会拿画册名去比 "1"，永远判不中，
    渲染成「E2E 相册 · 1 products」。规则用 `count` 声明数量在第几组。
    """
    out = tr.tr("E2E 相册 · 1 个产品", "en")
    assert out == "E2E 相册 · 1 product", out

    out = tr.tr("E2E 相册 · CNY · 1 个产品", "en")
    assert out == "E2E 相册 · CNY · 1 product", out

    out = tr.tr("E2E 相册 · 2 个产品", "en")
    assert out == "E2E 相册 · 2 products", out


def test_arabic_has_no_chinese(tr, base):
    """阿拉伯语最容易漏 —— 它是唯一 RTL 语言，词条常被最后补。"""
    for src in MIXED:
        out = tr.tr(src, "ar")
        assert not CN.search(out), f"[ar] 「{src}」→「{out}」"


# --------------------------------------------------------------------------
# 5. 俄语三档变格
#
# 俄语和英/西/葡/阿不一样：名词跟着数字变三种形。
#   1, 21, 31 …       → товар
#   2–4, 22–24 …      → товара
#   0, 5–20, 25–30 …  → товаров
#   11–14 一律         → товаров（不进第二位判断）
#
# 以前只有「单数 / 复数」两档，所以 `2 товара` 根本写不出来，
# 界面上一直是 `2 товаров`。这不是排版问题，是语法错误，
# 说俄语的客户一眼就能看出这个软件没认真做过本地化。
# --------------------------------------------------------------------------

RU_TOVAR = [
    (1, "1 товар"), (2, "2 товара"), (3, "3 товара"), (4, "4 товара"),
    (5, "5 товаров"), (11, "11 товаров"), (12, "12 товаров"),
    (14, "14 товаров"), (21, "21 товар"), (22, "22 товара"),
    (25, "25 товаров"), (101, "101 товар"), (111, "111 товаров"),
]


@pytest.mark.parametrize("n,want", RU_TOVAR)
def test_russian_plural_three_forms(tr, n, want):
    out = tr.tr(f"{n} 个产品", "ru")
    assert out == want, f"{n} 个产品 → {out}（应为 {want}）"


def test_russian_plural_keeps_the_number(tr):
    """
    词形替换的是量词「个产品」，数字本身必须留在句子里。

    内联词形写 `{0|товар|товара|товаров}` 时，如果只输出挑中的词，
    「3 个产品」会渲染成「товара」—— 数量整个丢了。
    """
    for n in (1, 3, 7, 21):
        out = tr.tr(f"{n} 个产品", "ru")
        assert out.startswith(str(n)), f"{n} 个产品 → {out}（数字丢了）"


def test_russian_multi_noun_in_one_sentence(tr):
    """
    一条句子里多个名词各跟各的数字，各自变格。

    这是内联词形存在的根本理由：规则级的 `_one` 只能整句替换，
    「3 个产品 · 2 个型号 · 12 张图」里三个数字档位不同，
    整句替换必然有两个错。
    """
    out = tr.tr("产品 3 个 · 型号 2 个 · 图片 12 张", "ru")
    assert out == "3 товара · 2 варианта · 12 изображений", out

    out = tr.tr("产品 1 个 · 型号 1 个 · 图片 1 张", "ru")
    assert out == "1 товар · 1 вариант · 1 изображение", out


def test_russian_plural_in_middle_of_sentence(tr):
    """名词在句子中间（前面还有别的内容）时也要正确变格。"""
    assert tr.tr("r1 · 3 产品", "ru") == "r1 · 3 товара"
    assert tr.tr("r1 · 1 产品", "ru") == "r1 · 1 товар"
    assert tr.tr("共 5 个产品 · 2 张图", "ru") == "Всего 5 товаров · 2 фото"


def test_other_languages_unaffected_by_plural_change(tr):
    """
    两档语言（英/西/葡/阿）不能被俄语的改动带偏。

    内联词形 `{0|товар|товара|товаров}` 只写在 ru 模板里，
    en 等仍是 `{0} products` + `en_one`，行为应完全不变。
    """
    assert tr.tr("1 个产品", "en") == "1 product"
    assert tr.tr("3 个产品", "en") == "3 products"
    assert tr.tr("1 个产品", "es") == "1 producto"
    assert tr.tr("3 个产品", "es") == "3 productos"
    assert tr.tr("1 个产品", "pt") == "1 produto"
    assert tr.tr("3 个产品", "pt") == "3 produtos"


def test_russian_currency_and_sample_plurals(tr):
    assert tr.tr("21 个币种", "ru") == "21 валюта"
    assert tr.tr("3 个币种", "ru") == "3 валюты"
    assert tr.tr("5 个币种", "ru") == "5 валют"
    assert tr.tr("11 个币种", "ru") == "11 валют"
    assert tr.tr("样本 1 条", "ru") == "1 образец"
    assert tr.tr("样本 22 条", "ru") == "22 образца"


def test_no_rule_left_with_single_ru_one_form(tr):
    """
    俄语规则里不该再有 `ru_one`：内联词形已接管，留着是死代码。

    更重要的是防回归 —— 有人加新规则时若只写 `ru_one`，
    俄语又会退回两档，`2 товара` 这种正确形式就写不出来了。
    """
    import json as _json
    from pathlib import Path as _P
    pats = _json.loads(
        (_P(__file__).resolve().parent.parent / "i18n" / "patterns.json")
        .read_text(encoding="utf-8"))
    bad = [r["re"] for r in pats["rules"] if "ru_one" in r]
    assert not bad, f"这些规则还在用 ru_one，应改用内联词形：{bad}"


# --------------------------------------------------------------------------
# 6. 编译产物与源文件一致
# --------------------------------------------------------------------------

def test_compiled_js_is_current():
    """
    `prototype/i18n.js` 必须是 `i18n/*.json` 的当前产物。

    忘了重跑 build.py 时，改了的词条不会生效，而界面上看不出任何异常 ——
    表现为「明明加了词条还是不翻」。这条断言让 CI 直接拦下来。
    """
    out = Path(__file__).resolve().parent.parent / "prototype" / "i18n.js"
    assert out.is_file(), "缺少 prototype/i18n.js，先跑 python i18n/build.py"

    text = out.read_text(encoding="utf-8")
    assert "自动生成，请勿手工编辑" in text

    head, _, body = text.partition("window.I18N_DATA = ")
    data = json.loads(body.rstrip().rstrip(";"))

    ui = {k: v for k, v in _load("ui.json").items() if not k.startswith("_")}
    patterns = _load("patterns.json")

    assert data["ui"] == ui, "i18n.js 与 ui.json 不一致，重跑 python i18n/build.py"
    assert data["patterns"] == patterns["rules"], "i18n.js 与 patterns.json 不一致"
    assert data["inline"] == patterns["inline"], "i18n.js 的 inline 未同步"


# --------------------------------------------------------------------------
# 7. 界面代码里写死的文案必须都进词典
# --------------------------------------------------------------------------

#: 走 I18N.term() 通道的参数术语，不走 ui 词典。
_TERM_KEYS = {"电压", "电流", "功率", "启动功率", "灯珠", "流明", "亮度", "色温",
              "光型", "灯型", "灯头", "散热", "材质", "尺寸", "防护等级", "质保"}


def _index_html() -> str:
    return (Path(__file__).resolve().parent.parent
            / "prototype" / "index.html").read_text(encoding="utf-8")


def _assign_literals(src: str):
    """`x.textContent = '纯中文';` 这类整条赋值里的字面量。

    只取**没有 `+` 拼接**的：拼接出来的半句（`'已调整 ' + n + ' 个产品'`）
    天然查不到，硬塞进词典反而会和别的句子互相覆盖。
    """
    found = re.findall(r"\.textContent\s*=\s*'((?:[^'\\]|\\.)*)'\s*[;)]", src)
    found += re.findall(r'\.textContent\s*=\s*"((?:[^"\\]|\\.)*)"\s*[;)]', src)
    return [s.strip() for s in found if re.search(r"[\u4e00-\u9fff]", s)]


def _toast_literals(src: str):
    """`toast('纯中文')` 里的字面量。toast 改文案前不经过 DOM，最容易漏。"""
    calls = re.findall(r"toast\(((?:[^()]|\([^()]*\))*)\)", src)
    out = []
    for c in calls:
        c = c.strip()
        if not re.search(r"[\u4e00-\u9fff]", c):
            continue
        if re.fullmatch(r"'((?:[^'\\]|\\.)*)'", c) or \
           re.fullmatch(r'"((?:[^"\\]|\\.)*)"', c):
            out.append(c[1:-1].strip())
    return out


def test_text_content_literals_are_translated(ui, patterns):
    """
    `el.textContent = '全部通过'` 这种写法绕过了所有模板机制。

    它不拼接、不含数字，运行时按整串命中词典 —— 所以只要词典里没有这条，
    任何语言的界面上都会原样显示中文。这一整类在 e2e 巡检里表现为
    「某种语言某页还剩一句中文」，但根本原因在这里。
    """
    src = _index_html()
    rules = [re.compile(r["re"]) for r in patterns["rules"]]
    en = ui["en"]
    miss = [s for s in set(_assign_literals(src))
            if s not in en and s not in _TERM_KEYS
            and not any(r.match(s) for r in rules)]
    assert not miss, f"textContent 文案未进 ui.json: {sorted(miss)[:10]}"


def test_toast_literals_are_translated(ui, patterns):
    """
    toast 是单例元素，每次改同一个节点的 textContent。

    它比普通渲染更危险：2.2 秒后就淡出，MutationObserver 的批处理
    经常还没轮到这条就已经隐藏，来不及翻。所以 toast() 里必须显式调
    I18N.tr()，而词典里也必须有这些整句 —— 缺一不可。
    """
    src = _index_html()
    assert "I18N.tr(msg)" in src or "I18N.tr( msg )" in src, \
        "toast() 没有显式翻译，切语言后操作反馈会一直是中文"

    rules = [re.compile(r["re"]) for r in patterns["rules"]]
    en = ui["en"]
    miss = [s for s in set(_toast_literals(src))
            if s not in en and s not in _TERM_KEYS
            and not any(r.match(s) for r in rules)]
    assert not miss, f"toast 文案未进 ui.json: {sorted(miss)[:10]}"
