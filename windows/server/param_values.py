"""Pure parsing helpers for product parameters and catalogue queries."""
from __future__ import annotations

import re
from math import floor

_NUM = re.compile(r"^\s*(?:≈|~)?\s*(-?\d+(?:\.\d+)?)\s*([a-zA-Z%℃℉/伏瓦特流明开毫米克]+)?\s*$", re.I)
_RANGE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[-~至到]\s*(\d+(?:\.\d+)?)\s*([a-zA-Z%℃℉/伏瓦特流明开毫米克]+)?\s*$", re.I)
_UNIT_ALIASES = {
    "伏": "V", "伏特": "V", "v": "V",
    "瓦": "W", "瓦特": "W", "w": "W",
    "流明": "lm", "lm": "lm",
    "开": "K", "k": "K",
    "毫米": "mm", "mm": "mm",
    "克": "g", "g": "g",
}


def normalize_unit(unit: str | None) -> str:
    raw = (unit or "").strip()
    return _UNIT_ALIASES.get(raw.lower(), raw)


def parse_param_value(text: object) -> dict | None:
    raw = "" if text is None else str(text)
    match = _RANGE.match(raw)
    if match:
        low, high = float(match.group(1)), float(match.group(2))
        if low > high:
            low, high = high, low
        return {"value_text": raw, "value_num": None,
                "value_min": low, "value_max": high,
                "unit": normalize_unit(match.group(3))}
    match = _NUM.match(raw)
    if match:
        return {"value_text": raw, "value_num": float(match.group(1)),
                "value_min": None, "value_max": None,
                "unit": normalize_unit(match.group(2))}
    if re.search(r"面议|待定|NA", raw, re.I):
        return {"value_text": raw, "value_num": None,
                "value_min": None, "value_max": None, "unit": ""}
    return None


def bucket_values(values: list[float], step: float, unit: str = "", include_empty: bool = False) -> list[dict]:
    """Group numeric values into fixed-width bins anchored at zero."""
    width = float(step or 1)
    if width <= 0:
        width = 1
    buckets: dict[int, list[float]] = {}
    for value in values:
        buckets.setdefault(floor(float(value) / width), []).append(float(value))
    result = []
    indices = range(min(buckets), max(buckets) + 1) if buckets and include_empty else sorted(buckets)
    for index in indices:
        items = buckets.get(index, [])
        low, high = index * width, (index + 1) * width
        label = f"{_number(low)}{unit}" if low == high else f"{_number(low)}–{_number(high)}{unit}"
        result.append({"label": label, "min": low, "max": high, "count": len(items)})
    return result


def parse_query(query: str, tags: list[dict]) -> dict:
    """Parse tag, unit, price and free-text tokens without raising on bad input."""
    ast = {"tagFilters": [], "textTokens": [], "aggregateTags": []}
    by_name = {}
    by_unit = {}
    for tag in tags:
        names = [tag.get("name", "")] + list(tag.get("aliases") or [])
        for name in names:
            if name:
                by_name[str(name).casefold()] = tag
        unit = normalize_unit(tag.get("unit"))
        if unit:
            by_unit.setdefault(unit.casefold(), []).append(tag)
    tokens = (query or "").split()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        key = token.casefold()
        tag = by_name.get(key)
        if tag:
            item = {"tagId": tag["id"]}
            if i + 1 < len(tokens) and re.fullmatch(r"-?[0-9]+(?:[.][0-9]+)?", tokens[i + 1]):
                item["valueNum"] = float(tokens[i + 1])
                i += 1
            else:
                ast["aggregateTags"].append(tag["id"])
            ast["tagFilters"].append(item)
            i += 1
            continue
        price = re.fullmatch(r"([0-9]+(?:[.][0-9]+)?)-([0-9]+(?:[.][0-9]+)?)元?", token)
        if price:
            ast["priceFilter"] = {"min": float(price.group(1)), "max": float(price.group(2))}
            i += 1
            continue
        price = re.fullmatch(r"([0-9]+(?:[.][0-9]+)?)(以下|以上|元以下|元以上)", token)
        if price:
            ast["priceFilter"] = ({"max": float(price.group(1))} if "以下" in price.group(2)
                                   else {"min": float(price.group(1))})
            i += 1
            continue
        price = re.fullmatch(r"([≤≥])([0-9]+(?:[.][0-9]+)?)", token)
        if price:
            ast["priceFilter"] = ({"max": float(price.group(2))} if price.group(1) == "≤"
                                   else {"min": float(price.group(2))})
            i += 1
            continue
        numeric = re.fullmatch(r"([0-9]+(?:[.][0-9]+)?)(?:-([0-9]+(?:[.][0-9]+)?))?([a-zA-Z%℃℉/伏瓦特流明开毫米克]+)", token, re.I)
        if numeric:
            unit = normalize_unit(numeric.group(3)).casefold()
            matches = by_unit.get(unit, [])
            if matches:
                chosen = sorted(matches, key=lambda x: (-int(x.get("use_count", 0)),
                                                         int(x.get("sort_order", 0))))[0]
                item = {"tagId": chosen["id"]}
                if numeric.group(2) is not None:
                    item.update({"min": float(numeric.group(1)), "max": float(numeric.group(2))})
                else:
                    item["valueNum"] = float(numeric.group(1))
                ast["tagFilters"].append(item)
                i += 1
                continue
        if re.fullmatch(r"[0-9]+(?:[.][0-9]+)?", token) and i + 1 < len(tokens):
            unit = normalize_unit(tokens[i + 1]).casefold()
            matches = by_unit.get(unit, [])
            if matches:
                chosen = sorted(matches, key=lambda x: (-int(x.get("use_count", 0)),
                                                         int(x.get("sort_order", 0))))[0]
                ast["tagFilters"].append({"tagId": chosen["id"], "valueNum": float(token)})
                i += 2
                continue
        ast["textTokens"].append(token)
        i += 1
    return ast


def _number(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)
