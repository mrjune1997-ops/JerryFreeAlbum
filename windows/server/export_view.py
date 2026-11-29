"""The common, immutable customer-facing order view for every export format."""
from copy import deepcopy

from .export_locale import tr

CUSTOMER_LABELS = {"company": "公司", "address": "地址", "phone": "电话", "email": "邮箱",
                   "trade_terms": "成交方式", "payment_terms": "付款方式", "bank_info": "银行信息"}


def customer_rows(order):
    info = order.get("customer_info") or {}
    return [(label, info[key]) for key, label in CUSTOMER_LABELS.items() if info.get(key)]


def selection(data):
    data = deepcopy(data)
    order = data["order"]
    info = order.get("customer_info") or {}
    profile = data.get("profile") or {}
    if info.get("payment_terms"):
        profile["pay_terms"] = info["payment_terms"]
    data["profile"] = profile or None
    # Keep each bound set contiguous in customer outputs while preserving the
    # order in which standalone products and groups first appeared.
    items = data.get("items", [])
    blocks = []
    positions = {}
    for index, it in enumerate(items):
        group_id = it.get("binding_group_id")
        key = ("group", group_id) if group_id is not None else ("item", index)
        if key not in positions:
            positions[key] = len(blocks)
            blocks.append([])
        blocks[positions[key]].append(it)
    data["items"] = [it for block in blocks for it in block]
    label_by_group = {}
    for it in data.get("items", []):
        group_id = it.get("binding_group_id")
        if group_id is not None:
            if group_id not in label_by_group:
                label_by_group[group_id] = tr("绑定组合") + f" {len(label_by_group) + 1}"
            it["binding_group_label"] = label_by_group[group_id]
        else:
            it["binding_group_label"] = ""
        it["spec_text"] = "  |  ".join(f"{tr(key)}: {tr(value)}" for key, value in (it.get("spec") or {}).items())
    return data


def translate_values(data):
    """Only visible text, never paths, SKU, identifiers, prices or raw backups."""
    data = deepcopy(data)
    order = data.get("order") or {}
    for key in ("title", "customer", "note"):
        if key in order:
            order[key] = tr(order[key])
    order["clauses"] = [tr(value) for value in order.get("clauses", [])]
    # All renderers consume the same translated, ordered entries.
    import json
    order["clauses_json"] = json.dumps(order["clauses"], ensure_ascii=False)
    order["customer_info"] = {k: tr(v) for k, v in (order.get("customer_info") or {}).items()}
    album = data.get("album")
    if isinstance(album, dict):
        album["name"] = tr(album.get("name", ""))
    for key in ("album_name",):
        if key in data:
            data[key] = tr(data[key])
    profile = data.get("profile") or {}
    for key in ("name", "title", "company", "address", "pay_terms", "lead_time", "validity", "bank_name", "bank_account_name"):
        if key in profile:
            profile[key] = tr(profile[key])
    for it in data.get("items", []):
        for key in ("product_name", "variant_label", "variant_name", "unit", "spec_text", "source_album_name"):
            if key in it:
                it[key] = tr(it[key])
    for row in (data.get("totals") or {}).get("installments", []):
        row["label"] = tr(row.get("label", ""))
    product = data.get("product") or {}
    for key in ("name", "category", "note", "description"):
        if key in product:
            product[key] = tr(product[key])
    if product.get("spec"):
        product["spec"] = {tr(k): tr(v) for k, v in product["spec"].items()}
    for row in data.get("variants", []):
        row["name"] = tr(row.get("name", ""))
    return data
