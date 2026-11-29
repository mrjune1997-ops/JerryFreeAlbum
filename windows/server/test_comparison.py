"""Row-level ranking and whole-column ordering, using normalized parameter data."""
from copy import deepcopy

import pytest

from server import comparison, db, catalogue_api
from fastapi import HTTPException


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", tmp_path / "comparison.db")
    conn = db.connect()
    with db.transaction(conn):
        aid = db.create_album(conn, "对比验收", "CNY", 0)
        first = db.create_product(conn, aid, "产品1", spec={"功率": "2W", "流明": "16000LM", "范围": "10–100V", "Chip": "4687Chip", "材质": "Aluminum Alloy"})
        second = db.create_product(conn, aid, "产品2", spec={"功率": "10W", "流明": "10000lm", "范围": "50–120V", "Chip": "4575Chip", "材质": "Zinc Alloy"})
        third = db.create_product(conn, aid, "产品3", spec={"功率": "10w", "流明": "12000lm"})
        fourth = db.create_product(conn, aid, "产品4", spec={"功率": "待定"})
        db.create_variant(conn, first, "H7", spec={"型号独有": "999999W"})
    yield conn, [first, second, third, fourth]
    conn.close()


def tag(conn, name):
    return db.resolve_tag(conn, name)["id"]


def row(result, name):
    return next(item for item in result["rows"] if item["name"] == name)


def test_default_no_ranking_and_no_database_writes(sample):
    conn, ids = sample
    before = list(conn.iterdump())
    result = comparison.product_comparison(conn, ids, [])
    assert [p["id"] for p in result["products"]] == ids
    assert not result["sortedColumns"]
    assert all(not cell["winner"] for item in result["rows"] for cell in item["cells"])
    assert row(result, "Chip")["status"] == "unselected"
    assert "型号独有" not in {item["name"] for item in result["rows"]}
    assert list(conn.iterdump()) == before


def test_one_parameter_sorts_columns_numeric_descending_and_keeps_ties_stable(sample):
    conn, ids = sample
    result = comparison.product_comparison(conn, ids, [tag(conn, "功率")])
    expected = [ids[1], ids[2], ids[0], ids[3]]
    assert [p["id"] for p in result["products"]] == expected
    assert result["sortedColumns"]
    assert row(result, "功率")["status"] == "tied"
    assert [c["winner"] for c in row(result, "功率")["cells"]] == [True, True, False, False]
    # Every other row moves with its product, including missing parameters.
    assert [c["value"] for c in row(result, "流明")["cells"]] == ["10000lm", "12000lm", "16000LM", None]
    assert all([cell["productId"] for cell in item["cells"]] == expected for item in result["rows"])
    assert ids[0] == result["products"][2]["id"]  # Caller list was not mutated.


def test_two_parameters_preserve_original_order_each_has_its_own_winners(sample):
    conn, ids = sample
    selected = [tag(conn, name) for name in ("功率", "流明")]
    result = comparison.product_comparison(conn, ids, selected)
    assert [p["id"] for p in result["products"]] == ids
    assert not result["sortedColumns"]
    assert [c["winner"] for c in row(result, "功率")["cells"]] == [False, True, True, False]
    assert [c["winner"] for c in row(result, "流明")["cells"]] == [True, False, False, False]
    assert not any(c["winner"] for c in row(result, "Chip")["cells"])


def test_range_sorts_by_upper_bound_and_missing_is_last(sample):
    conn, ids = sample
    result = comparison.product_comparison(conn, ids, [tag(conn, "范围")])
    assert [p["id"] for p in result["products"]] == [ids[1], ids[0], ids[2], ids[3]]
    assert row(result, "范围")["cells"][0]["winner"]


def test_unknown_or_deleted_tag_cannot_be_ranked(sample):
    conn, ids = sample
    with pytest.raises(ValueError, match="标签已变化"):
        comparison.product_comparison(conn, ids, ["missing-tag"])


@pytest.mark.parametrize("ids", [None, [], [1] * 11, [1, 1], [True], ["1"], [-1], {"id": 1}])
def test_invalid_product_selection(sample, ids):
    with pytest.raises(ValueError, match="不同的产品"):
        comparison.product_comparison(sample[0], ids, [])


@pytest.mark.parametrize("tags", [None, "power", [12], ["x"] * 1001])
def test_invalid_rank_tag_selection(sample, tags):
    with pytest.raises(ValueError, match="标识数组"):
        comparison.product_comparison(sample[0], sample[1], tags)


def test_maximum_ten_and_deleted_products(sample):
    conn, ids = sample
    aid = db.get_product(conn, ids[0])["album_id"]
    with db.transaction(conn):
        ids += [db.create_product(conn, aid, "extra" + str(index)) for index in range(6)]
    assert len(comparison.product_comparison(conn, ids, [])["products"]) == 10
    with pytest.raises(ValueError, match="已被删除"):
        comparison.product_comparison(conn, [ids[0], 999999], [])


@pytest.mark.parametrize("values,expected,reason", [
    (["10W", "20V"], [], "单位不一致"),
    (["text", None], [], "不足两个"),
    (["10W", None], [], "不足两个"),
    (["-1W", "-2W", None], [0], ""),
    (["0W", "-2W", None], [0], ""),
    (["10A", "20a"], [1], ""),
    (["10V", "10V"], [0, 1], ""),
    (["1000000000000W", "1000000000001W"], [1], ""),
])
def test_pure_row_comparison(values, expected, reason):
    source = [{"tagId": "power", "name": "power", "unit": "", "cells": [{"productId": index, "value": value} for index, value in enumerate(values)]}]
    before = deepcopy(source)
    result = comparison.compare_rows(source, ["power"])[0]
    assert [index for index, cell in enumerate(result["cells"]) if cell["winner"]] == expected
    assert reason in result["reason"]
    assert source == before


def test_missing_unit_uses_tag_default_and_explicit_unit_is_not_overwritten():
    source = [{"tagId": "x", "name": "power", "unit": "W", "cells": [{"value": "10"}, {"value": "20W"}]}]
    assert comparison.compare_rows(source, ["x"])[0]["cells"][1]["winner"]
    source[0]["cells"][0]["unit"] = "kW"
    assert not comparison.compare_rows(source, ["x"])[0]["comparable"]


def test_http_endpoint_validation_and_readback(sample):
    conn, ids = sample
    got = catalogue_api.compare_products({"productIds": ids, "rankTagIds": [tag(conn, "功率")]})
    assert got["ok"] and got["products"][0]["id"] == ids[1]
    with pytest.raises(HTTPException) as exc:
        catalogue_api.compare_products({"productIds": []})
    assert exc.value.status_code == 400
