"""
文件名匹配规则的测试。

这里刻意全用真人的命名习惯，不用 FL-200.jpg 这种理想样本：
带中文描述、带序号、带全角、带空格、带括号副本号、几个型号写在同一张图上。
"""

import pytest

from server.image_match import (
    match_one, pick_product, natural_key, sku_key, file_key, exact_key,
    strip_ext, basename,
)

LIB = ["FL-200", "FL-100", "FL-20", "GK-80", "SL-60", "CY-25",
       "HG-400", "WL-12", "GL-08", "TN-150", "WX-36", "LX-90"]


def m(name, skus=None):
    return match_one(name, skus or LIB)


# ---------------------------------------------------------------- 基本

def test_exact_name():
    r = m("FL-200.jpg")
    assert r.sku == "FL-200" and r.reason == "exact"


def test_exact_with_spaces_and_case():
    assert m(" fl-200 .jpg").sku == "FL-200"


def test_strip_only_last_ext():
    # v1.2 这种点不该被吃掉
    assert strip_ext("FL-200 v1.2.jpg") == "FL-200 v1.2"


def test_basename_handles_windows_path():
    assert basename(r"C:\图\FL-200\正面.jpg") == "正面.jpg"
    assert basename("a/b/FL-200.jpg") == "FL-200.jpg"


def test_sku_key():
    assert sku_key("FL-200") == sku_key("fl 200") == sku_key("ＦＬ＿２００") == "FL200"


def test_file_key_drops_chinese():
    assert file_key("2026画册_FL-200 正面.jpg") == "2026FL200"


def test_exact_key_keeps_separators():
    assert exact_key("FL-200.jpg") == "FL-200"
    assert exact_key("FL200.jpg") == "FL200"


# ---------------------------------------------------------------- 包含匹配

def test_prefix_garbage():
    assert m("2026画册_FL-100 正面.jpg").sku == "FL-100"


def test_sequence_suffix():
    # 序号是独立分隔出来的，不能因为后面有数字就判成别的型号
    assert m("SL-60-1.jpg").sku == "SL-60"
    assert m("SL-60_02.jpg").sku == "SL-60"


def test_copy_number_in_parens():
    assert m("TN-150 (2).jpg").sku == "TN-150"


def test_version_letter_suffix():
    # FL200A 归 FL-200：型号后带版本字母是常见习惯
    assert m("FL200A.jpg").sku == "FL-200"


# ---------------------------------------------------------------- 数字边界

def test_longer_number_not_matched():
    # 库里只有 FL-200 / FL-20，FL-2000 是另一个东西，不许猜
    assert m("FL-2000.jpg").sku is None
    r = m("FL-2000.jpg", ["FL-20", "FL-200", "FL-2000"])
    assert r.sku == "FL-2000"


def test_fl20_not_matched_from_fl200():
    r = m("FL-200.jpg", ["FL-20"])
    assert r.sku is None, "FL-200 的图绝不能挂到 FL-20 上"


def test_wx360_not_wx36():
    assert m("WX-360.jpg").sku is None
    assert m("WX-36.jpg").sku == "WX-36"


def test_glued_digits_rejected():
    # 没有分隔符的连写就是另一个型号
    assert m("SL-601.jpg").sku is None
    # 有分隔符的是序号
    assert m("SL-60-1.jpg").sku == "SL-60"


# ---------------------------------------------------------------- 歧义与未命中

def test_two_skus_same_length_is_ambiguous():
    r = m("FL-200 与 GK-80 对比.jpg")
    assert r.sku is None and r.reason == "ambiguous"
    assert set(r.candidates) == {"FL-200", "GK-80"}


def test_two_skus_different_length_still_ambiguous():
    """
    文件名里真的写了两个型号（对比图），哪怕长度不同也不要替用户挑。
    取最长会得到一个「看起来很有道理」的错答案。
    """
    r = m("FL-1000 vs FL-100.jpg", ["FL-100", "FL-1000"])
    assert r.sku is None and r.reason == "ambiguous"


def test_suffix_variant_covered_by_longer():
    """
    但 HG-400A 里套着 HG-400，这是同一型号的不同写法，取长的才对。
    两者的命中位置是重叠的，和「两个型号写在名字两头」完全不同。
    """
    lib = ["HG-400", "HG-400A"]
    assert match_one("HG-400A_01.jpg", lib).sku == "HG-400A"
    assert match_one("HG-400_01.jpg", lib).sku == "HG-400"


def test_cover_has_no_match():
    r = m("封面.jpg")
    assert r.sku is None and r.reason == "none"


def test_empty_lib():
    assert match_one("FL-200.jpg", []).sku is None


def test_pure_number_filename():
    assert m("01.jpg").sku is None


# ---------------------------------------------------------------- 短型号

def test_short_sku_exact():
    assert match_one("A1.jpg", ["A1"]).sku == "A1"


def test_short_sku_at_start_ok():
    assert match_one("A1_正面.jpg", ["A1"]).sku == "A1"


def test_short_sku_mid_string_rejected():
    # A1 出现在名字中间，不能认
    assert match_one("产品A1图.jpg", ["A1"]).sku is None


def test_short_sku_glued_digit_rejected():
    assert match_one("A10.jpg", ["A1", "A10"]).sku == "A10"


# ---------------------------------------------------------------- 全角

def test_fullwidth_filename():
    assert m("ＦＬ－２００.jpg").sku == "FL-200"


def test_fullwidth_with_chinese():
    assert m("ＦＬ－２００正面.jpg").sku == "FL-200"


# ---------------------------------------------------------------- 排序

def test_natural_sort_order():
    names = ["FL-200_10.jpg", "FL-200_2.jpg", "FL-200_1.jpg"]
    got = sorted(names, key=natural_key)
    assert got == ["FL-200_1.jpg", "FL-200_2.jpg", "FL-200_10.jpg"]


def test_pick_product_uses_first_duplicate():
    prods = [{"sku": "FL-200"}, {"sku": "FL-200"}, {"sku": "GK-80"}]
    r = pick_product("FL-200.jpg", prods)
    assert r.sku == "FL-200"


# ---------------------------------------------------------------- 整批

def test_realistic_batch():
    """一次真实的导入：混合了各种命名，统计命中率。"""
    files = [
        "FL-200_01.jpg", "FL-200_02.jpg", "FL-200 侧面.png",
        "2026画册_FL-100.jpg", "sl-60-3.jpg", "TN-150 (1).jpg",
        "封面.jpg", "WX-360.jpg", "FL-200 与 GK-80.jpg",
    ]
    got = {f: m(f).sku for f in files}
    assert got["FL-200_01.jpg"] == "FL-200"
    assert got["FL-200_02.jpg"] == "FL-200"
    assert got["FL-200 侧面.png"] == "FL-200"
    assert got["2026画册_FL-100.jpg"] == "FL-100"
    assert got["sl-60-3.jpg"] == "SL-60"
    assert got["TN-150 (1).jpg"] == "TN-150"
    assert got["封面.jpg"] is None
    assert got["WX-360.jpg"] is None
    assert got["FL-200 与 GK-80.jpg"] is None

    assert sum(1 for v in got.values() if v) == 6
    assert sum(1 for v in got.values() if v == "FL-200") == 3


def test_no_cross_assignment_in_library():
    """
    最要命的一类错误：把 A 的图挂到 B 上。
    对每个型号单独造一个「标准文件名」，必须严格命中自己。
    """
    for sku in LIB:
        r = match_one(f"{sku}.jpg", LIB)
        assert r.sku == sku, f"{sku} 没命中自己，反而命中 {r.sku}"

        r2 = match_one(f"{sku}_01.jpg", LIB)
        assert r2.sku == sku, f"{sku}_01 错配成 {r2.sku}"

        r3 = match_one(f"画册_{sku}_正面.jpg", LIB)
        assert r3.sku == sku, f"画册_{sku}_正面 错配成 {r3.sku}"
