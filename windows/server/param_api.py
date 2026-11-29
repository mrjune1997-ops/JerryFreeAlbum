"""Validated tag library and normalized parameter editing endpoints."""
from __future__ import annotations
import json
import math
import sqlite3
from contextlib import contextmanager
from fastapi import APIRouter, HTTPException
from . import db
from .param_values import bucket_values, normalize_unit, parse_param_value
router = APIRouter()


@contextmanager
def database():
    conn = db.connect()
    try:
        yield conn
    except (ValueError, KeyError, TypeError, db.MigrateError, sqlite3.IntegrityError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        conn.close()


def touch(conn, ids):
    albums = set()
    for pid in set(ids):
        row = conn.execute("SELECT album_id FROM products WHERE id=?", (pid,)).fetchone()
        if row:
            albums.add(row[0])
            conn.execute("UPDATE products SET dirty=1,updated_at=? WHERE id=?", (db._ts(), pid))
    for aid in albums:
        db.bump_revision(conn, aid)
    conn.execute("UPDATE param_tag SET use_count=(SELECT COUNT(*) FROM product_param p WHERE p.tag_id=param_tag.id)+"
                 "(SELECT COUNT(*) FROM variant_param v WHERE v.tag_id=param_tag.id)")


def affected(conn, tid):
    return [r[0] for r in conn.execute("SELECT product_id FROM product_param WHERE tag_id=? UNION SELECT v.product_id "
        "FROM variant_param x JOIN product_variants v ON v.id=x.variant_id WHERE x.tag_id=?", (tid, tid))]


def tag_data(conn, body, current=None):
    data = dict(current) if current else dict(name="", aliases="[]", data_type="number", unit="", step=1, group_id="", sort_order=0, status="active")
    data.update({k: v for k, v in body.items() if k in data})
    data["name"] = str(data["name"]).strip()
    if not data["name"] or len(data["name"]) > 120:
        raise ValueError("标签名需为 1–120 个字符")
    aliases = json.loads(data["aliases"]) if isinstance(data["aliases"], str) else data["aliases"]
    if not isinstance(aliases, list) or any(not isinstance(a, str) for a in aliases):
        raise ValueError("别名必须是文本数组")
    if current and data["name"] != current["name"]:
        aliases.append(current["name"])
    aliases = list(dict.fromkeys(a.strip() for a in aliases if a.strip() and a.strip() != data["name"]))
    for name in [data["name"], *aliases]:
        other = db.resolve_tag(conn, name)
        if other and (not current or other["id"] != current["id"]):
            raise ValueError(f"名称或别名「{name}」已属于标签「{other['name']}」，请使用合并")
    data["aliases"] = json.dumps(aliases, ensure_ascii=False)
    if data["data_type"] not in ("number", "text", "enum") or data["status"] not in ("active", "inactive"):
        raise ValueError("标签类型或状态无效")
    data["step"] = float(data["step"])
    if not math.isfinite(data["step"]) or data["step"] <= 0:
        raise ValueError("分档步长必须为正数")
    if type(data["sort_order"]) is not int:
        raise ValueError("排序必须为整数")
    data["unit"] = normalize_unit(str(data["unit"]))
    data["group_id"] = str(data["group_id"] or "")[:120]
    return data


TAG_FIELDS = ("name", "aliases", "data_type", "unit", "step", "group_id", "sort_order", "status")


def insert_tag(conn, body):
    data = tag_data(conn, body)
    tid = db._tag_id(data["name"])
    if conn.execute("SELECT 1 FROM param_tag WHERE id=?", (tid,)).fetchone():
        import uuid
        tid = "t_" + uuid.uuid4().hex[:16]
    conn.execute(f"INSERT INTO param_tag(id,{','.join(TAG_FIELDS)}) VALUES(?,?,?,?,?,?,?,?,?)", [tid, *[data[k] for k in TAG_FIELDS]])
    return tid


def parsed_value(tag, value):
    raw = str(value)
    if not raw.strip():
        raise ValueError("参数值不能为空；删除请使用删除按钮")
    result = parse_param_value(raw)
    if result is None:
        if tag["data_type"] == "number":
            raise ValueError(f"「{tag['name']}」数值无效，请填写数字、区间或面议/待定/NA")
        result = dict(value_text=raw, value_num=None, value_min=None, value_max=None, unit="")
    if result["unit"] and tag["unit"] and result["unit"] != tag["unit"]:
        raise ValueError(f"「{tag['name']}」单位应为 {tag['unit']}")
    result["unit"] = result["unit"] or tag["unit"]
    if any(not math.isfinite(result[k]) for k in ("value_num", "value_min", "value_max") if result[k] is not None):
        raise ValueError("数值超出有效范围")
    return result


def put_param(conn, table, owner, oid, tag, value):
    v = parsed_value(tag, value)
    if v["unit"] and not tag["unit"]:
        conn.execute("UPDATE param_tag SET unit=? WHERE id=?", (v["unit"], tag["id"]))
    order = conn.execute(f"SELECT COALESCE(MAX(sort_order),-1)+1 FROM {table} WHERE {owner}=?", (oid,)).fetchone()[0]
    conn.execute(f"INSERT INTO {table}({owner},tag_id,value_text,value_num,value_min,value_max,unit,sort_order) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT DO UPDATE SET value_text=excluded.value_text,value_num=excluded.value_num,value_min=excluded.value_min,value_max=excluded.value_max,unit=excluded.unit",
        (oid, tag["id"], v["value_text"], v["value_num"], v["value_min"], v["value_max"], v["unit"], order))


@router.get("/api/albums/{album_id}/search")
def search_products(album_id: int, q: str = "", filters: str = "[]", sort: str = "relevance"):
    with database() as conn:
        from .catalogue_search import search
        return search(conn, album_id, q, json.loads(filters), sort)


@router.get("/api/param-tags/{tag_id}/buckets")
def tag_buckets(tag_id: str, album_id: int | None = None):
    with database() as conn:
        tag = conn.execute("SELECT * FROM param_tag WHERE id=?", (tag_id,)).fetchone()
        if not tag:
            raise ValueError("标签不存在")
        values = [r[0] for r in conn.execute("SELECT x.value_num FROM product_param x JOIN products p ON p.id=x.product_id "
            "WHERE x.tag_id=? AND x.value_num IS NOT NULL AND (? IS NULL OR p.album_id=?)", (tag_id, album_id, album_id))]
        width = float(tag["step"])
        if values:
            while math.floor(max(values)/width)-math.floor(min(values)/width)+1 > 60:
                width *= 2
        return {"ok": True, "step": width, "buckets": bucket_values(values, width, tag["unit"], include_empty=True),
                "values": [{"value": v, "count": values.count(v)} for v in sorted(set(values))]}


@router.get("/api/param-tags")
def list_tags(q: str = "", include_merged: bool = False):
    with database() as conn:
        where = "status<>'merged'" if include_merged else "status='active'"
        data = [{**dict(r), "aliases": json.loads(r["aliases"])} for r in conn.execute(f"SELECT * FROM param_tag WHERE {where} ORDER BY use_count DESC,sort_order,name")]
        key = q.strip().casefold()
        return {"ok": True, "tags": [t for t in data if not key or any(key in n.casefold() for n in [t["name"], *t["aliases"]])]}


@router.post("/api/param-tags")
def create_tag(body: dict):
    with database() as conn:
        with db.transaction(conn):
            tid = insert_tag(conn, body)
        return {"ok": True, "tag_id": tid}


@router.patch("/api/param-tags/{tag_id}")
def update_tag(tag_id: str, body: dict):
    with database() as conn:
        with db.transaction(conn):
            row = conn.execute("SELECT * FROM param_tag WHERE id=? AND status<>'merged'", (tag_id,)).fetchone()
            if not row:
                raise ValueError("标签不存在或已合并")
            data = tag_data(conn, body, row)
            conn.execute(f"UPDATE param_tag SET {','.join(k+'=?' for k in TAG_FIELDS)} WHERE id=?", [*[data[k] for k in TAG_FIELDS], tag_id])
            touch(conn, affected(conn, tag_id))
        return {"ok": True}


@router.post("/api/param-tags/{source_id}/merge/{target_id}")
def merge_tags(source_id: str, target_id: str):
    with database() as conn:
        from .catalogue_transfer import backup
        path = backup(conn, "tag-merge")
        with db.transaction(conn):
            source = conn.execute("SELECT * FROM param_tag WHERE id=? AND status<>'merged'", (source_id,)).fetchone()
            target = conn.execute("SELECT * FROM param_tag WHERE id=? AND status='active'", (target_id,)).fetchone()
            if not source or not target or source_id == target_id:
                raise ValueError("合并标签无效")
            ids = affected(conn, source_id)
            for table, owner in (("product_param", "product_id"), ("variant_param", "variant_id")):
                conflicts = conn.execute(f"SELECT a.{owner} FROM {table} a JOIN {table} b ON a.{owner}=b.{owner} "
                    "WHERE a.tag_id=? AND b.tag_id=? AND a.value_text<>b.value_text", (source_id, target_id)).fetchall()
                if conflicts:
                    raise ValueError(f"{table} 中 {len(conflicts)} 项已有不同值（ID：{','.join(str(r[0]) for r in conflicts[:10])}），请先人工处理")
                conn.execute(f"DELETE FROM {table} WHERE tag_id=? AND {owner} IN (SELECT {owner} FROM {table} WHERE tag_id=?)", (source_id, target_id))
                conn.execute(f"UPDATE {table} SET tag_id=? WHERE tag_id=?", (target_id, source_id))
            aliases = list(dict.fromkeys([*json.loads(target["aliases"]), source["name"], *json.loads(source["aliases"])]))
            conn.execute("UPDATE param_tag SET aliases=? WHERE id=?", (json.dumps(aliases, ensure_ascii=False), target_id))
            conn.execute("UPDATE param_tag SET status='merged',merged_to=? WHERE id=?", (target_id, source_id))
            touch(conn, ids)
        return {"ok": True, "merged_to": target_id, "backup": path}


@router.get("/api/products/{product_id}/params")
def product_params(product_id: int):
    with database() as conn:
        db.get_product(conn, product_id)
        return {"ok": True, "params": [dict(r) for r in conn.execute("SELECT x.*,t.name,t.data_type,t.unit AS tag_unit FROM product_param x JOIN param_tag t ON t.id=x.tag_id WHERE product_id=? ORDER BY x.sort_order", (product_id,))]}


@router.post("/api/products/{product_id}/params")
def save_param(product_id: int, body: dict):
    with database() as conn:
        with db.transaction(conn):
            db.get_product(conn, product_id)
            tag = conn.execute("SELECT * FROM param_tag WHERE id=? AND status<>'merged'", (body["tag_id"],)).fetchone()
            if not tag:
                raise ValueError("标签不存在")
            vid = body.get("variant_id")
            table, owner, oid = "product_param", "product_id", product_id
            if vid is not None:
                if not conn.execute("SELECT 1 FROM product_variants WHERE id=? AND product_id=?", (vid, product_id)).fetchone():
                    raise ValueError("型号不属于当前产品")
                table, owner, oid = "variant_param", "variant_id", vid
            current = conn.execute(f"SELECT 1 FROM {table} WHERE {owner}=? AND tag_id=?", (oid, tag["id"])).fetchone()
            if current and not body.get("replace") and not body.get("delete"):
                return {"ok": True, "duplicate": True, "tag_id": tag["id"]}
            if body.get("delete"):
                conn.execute(f"DELETE FROM {table} WHERE {owner}=? AND tag_id=?", (oid, tag["id"]))
            else:
                put_param(conn, table, owner, oid, tag, body["value"])
            if vid is not None:
                conn.execute("UPDATE product_variants SET spec_mode='overlay',dirty=1,updated_at=? WHERE id=?", (db._ts(), vid))
            touch(conn, [product_id])
        return {"ok": True, "product": db.get_product(conn, product_id)}


@router.post("/api/products/{product_id}/params/copy")
def copy_params(product_id: int, body: dict):
    with database() as conn:
        with db.transaction(conn):
            db.get_product(conn, product_id)
            db.get_product(conn, int(body["source_product_id"]))
            rows = conn.execute("SELECT * FROM product_param WHERE product_id=?", (body["source_product_id"],)).fetchall()
            count = 0
            for r in rows:
                if "tag_ids" in body and r["tag_id"] not in body["tag_ids"]:
                    continue
                count += conn.execute("INSERT OR IGNORE INTO product_param(product_id,tag_id,value_text,value_num,value_min,value_max,unit,sort_order) VALUES(?,?,?,?,?,?,?,?)", (product_id, r["tag_id"], r["value_text"], r["value_num"], r["value_min"], r["value_max"], r["unit"], r["sort_order"])).rowcount
            if count:
                touch(conn, [product_id])
        return {"ok": True, "copied": count, "spec": db.product_spec(conn, product_id)}


@router.post("/api/products/{product_id}/params/paste")
def paste_params(product_id: int, body: dict):
    with database() as conn:
        db.get_product(conn, product_id)
        preview, seen = [], set()
        for line in str(body.get("text", "")).splitlines():
            if not line.strip():
                continue
            pair = line.split("\t")
            if len(pair) != 2 or not pair[0].strip():
                raise ValueError("请粘贴 Excel 的标签名、值两列")
            name, value = pair[0].strip(), pair[1].strip()
            tag = db.resolve_tag(conn, name)
            key = tag["id"] if tag else name.casefold()
            duplicate = key in seen or bool(tag and conn.execute("SELECT 1 FROM product_param WHERE product_id=? AND tag_id=?", (product_id, tag["id"])).fetchone())
            seen.add(key)
            error = None
            try:
                parsed_value(tag or {"name": name, "data_type": "number", "unit": ""}, value)
            except ValueError as exc:
                error = str(exc)
            preview.append(dict(name=name, value=value, tag_id=tag["id"] if tag else None, missing=not bool(tag), duplicate=duplicate, error=error))
        if not body.get("commit"):
            return {"ok": True, "rows": preview}
        if any(r["error"] and not r["duplicate"] for r in preview):
            raise ValueError("存在非法参数值；文本参数请先在标签库创建文本类型标签")
        if any(r["missing"] for r in preview) and not body.get("create_missing"):
            raise ValueError("存在未创建标签，请选择一键新建")
        count = 0
        with db.transaction(conn):
            for row in preview:
                if row["duplicate"]:
                    continue
                tid = row["tag_id"] or insert_tag(conn, {"name": row["name"]})
                tag = conn.execute("SELECT * FROM param_tag WHERE id=?", (tid,)).fetchone()
                put_param(conn, "product_param", "product_id", product_id, tag, row["value"])
                count += 1
            if count:
                touch(conn, [product_id])
        return {"ok": True, "inserted": count, "spec": db.product_spec(conn, product_id)}
