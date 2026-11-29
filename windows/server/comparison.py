"""Read-only product comparison; every parameter has its own optional ranking."""
from __future__ import annotations

from math import isfinite

from .param_values import normalize_unit, parse_param_value


def _parsed(value):
    # Displayed ranges may use typographic separators; never rewrite stored text.
    return parse_param_value(str(value).replace("–", "-").replace("—", "-")) if value is not None else None


def compare_rows(rows: list[dict], rank_tag_ids: list[str]) -> list[dict]:
    """Return fresh rows. Ranges use their upper bound; absent values are not zero."""
    selected = set(rank_tag_ids)
    result = []
    for row in rows:
        cells = [dict(cell, winner=False) for cell in row["cells"]]
        candidates = []
        for index, cell in enumerate(cells):
            parsed = _parsed(cell["value"])
            score = (parsed["value_max"] if parsed["value_max"] is not None else parsed["value_num"]) if parsed else None
            if score is not None and isfinite(score):
                # A stored explicit unit takes precedence over a tag's default unit.
                unit = normalize_unit(cell.get("unit") or parsed["unit"] or row.get("unit")).casefold()
                candidates.append((index, score, unit))
        units = {unit for _, _, unit in candidates}
        reason = ""
        if len(candidates) < 2:
            reason = "不足两个有效数值；文本和缺失值只展示"
        elif len(units) != 1:
            reason = "单位不一致，暂不排名"
        comparable = not reason
        enabled = row["tagId"] in selected
        status = "unselected"
        if enabled:
            status = "skipped"
            if comparable:
                best = max(score for _, score, _ in candidates)
                winners = [index for index, score, _ in candidates if score == best]
                status = "tied" if len(winners) > 1 else "ranked"
                for index in winners:
                    cells[index]["winner"] = True
        result.append(dict(row, cells=cells, selected=enabled, comparable=comparable,
                           reason=reason, status=status))
    return result


def product_comparison(conn, product_ids: list[int], rank_tag_ids: list[str]) -> dict:
    if (not isinstance(product_ids, list) or not 1 <= len(product_ids) <= 10
            or any(type(pid) is not int or pid <= 0 for pid in product_ids)
            or len(set(product_ids)) != len(product_ids)):
        raise ValueError("请选择 1–10 个不同的产品")
    if (not isinstance(rank_tag_ids, list) or len(rank_tag_ids) > 1000
            or any(not isinstance(tid, str) for tid in rank_tag_ids)):
        raise ValueError("排名参数必须为标签标识数组")
    marks = ",".join("?" for _ in product_ids)
    products = {r["id"]: dict(r) for r in conn.execute(
        f"SELECT id,sku,name,album_id FROM products WHERE id IN ({marks})", product_ids)}
    if len(products) != len(product_ids):
        raise ValueError("部分产品已被删除，请重新选择")
    records = conn.execute(
        "SELECT p.product_id,p.tag_id,p.value_text,p.unit,t.name,t.unit AS tag_unit,"
        "t.sort_order,t.group_id FROM product_param p JOIN param_tag t ON t.id=p.tag_id "
        f"WHERE p.product_id IN ({marks}) ORDER BY t.sort_order,t.name,t.id", product_ids)
    by_tag = {}
    for record in records:
        row = by_tag.setdefault(record["tag_id"], {
            "tagId": record["tag_id"], "name": record["name"], "unit": record["tag_unit"], "values": {}})
        row["values"][record["product_id"]] = {"value": record["value_text"], "unit": record["unit"]}
    unknown = set(rank_tag_ids) - set(by_tag)
    if unknown:
        raise ValueError("排名标签已变化，请刷新对比表")
    rows = []
    for row in by_tag.values():
        values = row["values"]
        rows.append({key: row[key] for key in ("tagId", "name", "unit")})
        rows[-1]["cells"] = [dict(values.get(pid, {"value": None, "unit": ""}), productId=pid) for pid in product_ids]
    ranked = compare_rows(rows, rank_tag_ids)
    order = list(product_ids)
    # Exactly one selected parameter sorts whole product columns. Multi-row ranking
    # always preserves the caller's original product selection order.
    selected = set(rank_tag_ids)
    sort_tag = next(iter(selected)) if len(selected) == 1 else None
    sort_row = next((row for row in ranked if row["tagId"] == sort_tag), None)
    sorted_columns = bool(sort_row and sort_row["comparable"])
    if sorted_columns:
        def sort_key(cell):
            parsed = _parsed(cell["value"])
            number = (parsed["value_max"] if parsed["value_max"] is not None else parsed["value_num"]) if parsed else None
            return (number is None or not isfinite(number), -number if number is not None and isfinite(number) else 0)
        order = [cell["productId"] for cell in sorted(sort_row["cells"], key=sort_key)]
        for row in ranked:
            cells = {cell["productId"]: cell for cell in row["cells"]}
            row["cells"] = [cells[pid] for pid in order]
    return {"ok": True, "products": [products[pid] for pid in order], "rows": ranked,
            "sortedColumns": sorted_columns, "sortTagId": sort_tag if sorted_columns else None}
