"""Parameterized catalogue search with tag intersections, facets and price parity."""
from __future__ import annotations

import json
import math

from . import db
from .param_values import parse_query


def build_sql(ast: dict, album_id: int) -> tuple[str, list]:
    clauses, args = ["p.album_id=?"], [album_id]
    for item in ast.get("tagFilters", []):
        cond, vals = ["x.product_id=p.id", "x.tag_id=?"], [item["tagId"]]
        if "valueNum" in item:
            cond.append("(x.value_num=? OR (? BETWEEN x.value_min AND x.value_max))")
            vals += [item["valueNum"], item["valueNum"]]
        else:
            if item.get("min") is not None:
                cond.append("COALESCE(x.value_max,x.value_num)>=?")
                vals.append(item["min"])
            if item.get("max") is not None:
                cond.append("COALESCE(x.value_min,x.value_num)<=?")
                vals.append(item["max"])
            if item.get("maxExclusive") is not None:
                cond.append("COALESCE(x.value_min,x.value_num)<?")
                vals.append(item["maxExclusive"])
        clauses.append("EXISTS(SELECT 1 FROM product_param x WHERE " + " AND ".join(cond) + ")")
        args.extend(vals)
    for token in ast.get("textTokens", []):
        # MATCH uses a quoted literal; fallback LIKE also matches Chinese substrings.
        literal = '"' + token.replace('"', '""') + '"'
        clauses.append("(p.id IN (SELECT rowid FROM product_fts WHERE product_fts MATCH ?) "
                       "OR p.sku LIKE ? ESCAPE '^' OR p.name LIKE ? ESCAPE '^' "
                       "OR p.category LIKE ? ESCAPE '^' OR p.lump_note LIKE ? ESCAPE '^' "
                       "OR EXISTS(SELECT 1 FROM product_variants v WHERE v.product_id=p.id AND "
                       "(v.code LIKE ? ESCAPE '^' OR v.name LIKE ? ESCAPE '^' OR v.barcode LIKE ? ESCAPE '^')))" )
        like = '%' + token.replace('^', '^^').replace('%', '^%').replace('_', '^_') + '%'
        args += [literal] + [like] * 7
    price = ast.get("priceFilter")
    if price:
        clauses.append("display_price IS NOT NULL")
        if price.get("min") is not None:
            clauses.append("display_price>=?")
            args.append(round(float(price["min"]) * 100))
        if price.get("max") is not None:
            clauses.append("display_price<=?")
            args.append(round(float(price["max"]) * 100))
    effective = ("CASE WHEN p.pricing_mode='lump_sum' THEN CASE p.lump_type "
                 "WHEN 'fixed' THEN p.lump_price_cents WHEN 'range' THEN p.lump_min_cents END "
                 "ELSE COALESCE((SELECT MIN(COALESCE(v.price_override_cents,v.price_base_cents)) "
                 "FROM product_variants v WHERE v.product_id=p.id),p.price_override_cents,p.price_base_cents) END")
    sql = ("SELECT p.*,CAST(ROUND((" + effective + ")*(1+a.rule_percent/100.0)) AS INTEGER) AS display_price "
           "FROM products p JOIN albums a ON a.id=p.album_id WHERE " + " AND ".join(clauses))
    return sql, args


def search(conn, album_id: int, q: str = "", filters: list | None = None,
           sort: str = "relevance") -> dict:
    db.get_album(conn, album_id)
    tags = [{**dict(r), "aliases": json.loads(r["aliases"])} for r in conn.execute(
        "SELECT * FROM param_tag WHERE status='active' ORDER BY use_count DESC,sort_order,id")]
    ast = parse_query(q, tags)
    if not isinstance(filters or [], list) or any(not isinstance(f, dict) or 'tagId' not in f for f in filters or []):
        raise ValueError("筛选条件必须为标签条件数组")
    if len(filters or []) > 40:
        raise ValueError("筛选条件过多")
    for f in filters or []:
        for key in ('valueNum', 'min', 'max', 'maxExclusive'):
            if f.get(key) is not None and (type(f[key]) not in (int, float) or not math.isfinite(f[key])):
                raise ValueError("数值筛选必须为有限数字")
    ast["tagFilters"].extend(filters or [])
    sql, args = build_sql(ast, album_id)
    order = {"price_asc": "display_price IS NULL,display_price,p.id",
             "price_desc": "display_price IS NULL,display_price DESC,p.id",
             "updated_at": "p.updated_at DESC,p.id DESC"}.get(sort, "p.sort_order,p.id")
    order_args = []
    if sort == "relevance" and ast["textTokens"]:
        term = " ".join(ast["textTokens"])
        order = "CASE WHEN p.sku=? THEN 0 WHEN EXISTS(SELECT 1 FROM product_variants v WHERE v.product_id=p.id AND (v.code=? OR v.barcode=?)) THEN 1 WHEN p.name=? THEN 2 ELSE 3 END,p.sort_order,p.id"
        order_args = [term, term, term, term]
    rows = conn.execute(sql + " ORDER BY " + order, args + order_args).fetchall()
    ids = {int(r["id"]) for r in rows}
    products = {int(p["id"]): p for p in db.list_prices(conn, album_id) if int(p["id"]) in ids}
    facets = [dict(r) for r in conn.execute(
        "SELECT x.tag_id,COUNT(DISTINCT x.product_id) AS count FROM product_param x "
        "WHERE x.product_id IN (SELECT id FROM (" + sql + ")) GROUP BY x.tag_id", args)]
    suggestions = []
    if not rows:
        for index, item in enumerate(ast["tagFilters"]):
            alt = {**ast, "tagFilters": ast["tagFilters"][:index] + ast["tagFilters"][index + 1:]}
            alt_sql, alt_args = build_sql(alt, album_id)
            n = conn.execute("SELECT COUNT(*) FROM (" + alt_sql + ")", alt_args).fetchone()[0]
            if n:
                suggestions.append({"tagIndex": index, "tagId": item["tagId"], "count": n})
        if ast.get("priceFilter"):
            alt_sql, alt_args = build_sql({**ast, "priceFilter": None}, album_id)
            n = conn.execute("SELECT COUNT(*) FROM (" + alt_sql + ")", alt_args).fetchone()[0]
            if n:
                suggestions.append({"price": True, "count": n})
        for index in range(len(ast["textTokens"])):
            alt = {**ast, "textTokens": ast["textTokens"][:index] + ast["textTokens"][index + 1:]}
            alt_sql, alt_args = build_sql(alt, album_id)
            n = conn.execute("SELECT COUNT(*) FROM (" + alt_sql + ")", alt_args).fetchone()[0]
            if n:
                suggestions.append({"textIndex": index, "count": n})
    for suggestion in suggestions:
        alt = {**ast, "tagFilters": list(ast["tagFilters"]), "textTokens": list(ast["textTokens"])}
        if "tagIndex" in suggestion:
            alt["tagFilters"].pop(suggestion["tagIndex"])
        elif "textIndex" in suggestion:
            alt["textTokens"].pop(suggestion["textIndex"])
        else:
            alt["priceFilter"] = None
        words = list(alt["textTokens"])
        price = alt.get("priceFilter")
        if price:
            if price.get("min") is not None and price.get("max") is not None:
                words.append(f"{price['min']}-{price['max']}元")
            elif price.get("min") is not None:
                words.append(f"{price['min']}以上")
            else:
                words.append(f"{price['max']}以下")
        suggestion["next"] = {"q": " ".join(words), "filters": alt["tagFilters"]}
    return {"ok": True, "query": ast, "count": len(rows),
            "products": [products[int(r["id"])] for r in rows],
            "facets": facets, "suggestions": suggestions}


def init_fts(conn):
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS product_fts USING fts5(sku,name,category,note,variants)")
    payload = ("SELECT p.id,p.sku,p.name,p.category,p.lump_note,"
               "COALESCE((SELECT group_concat(v.code||' '||v.name||' '||v.barcode,' ') "
               "FROM product_variants v WHERE v.product_id=p.id),'') FROM products p")
    conn.execute("DELETE FROM product_fts")
    conn.execute("INSERT INTO product_fts(rowid,sku,name,category,note,variants) " + payload)
    for table, owner in (("products", "id"), ("product_variants", "product_id")):
        for action in ("INSERT", "UPDATE", "DELETE"):
            ref = "old" if action == "DELETE" else "new"
            target = f"{ref}.{owner}"
            trigger = f"fts_{table}_{action.lower()}"
            conn.execute(f"CREATE TRIGGER IF NOT EXISTS {trigger} AFTER {action} ON {table} BEGIN "
                         f"DELETE FROM product_fts WHERE rowid={target}; "
                         "INSERT INTO product_fts(rowid,sku,name,category,note,variants) "
                         + payload + f" WHERE p.id={target}; END")
