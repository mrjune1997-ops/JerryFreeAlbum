"""Versioned offline catalogue export and price-only, reversible report merge."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from . import branding, db, images
from .version import __version__

DATA_SCHEMA_VERSION = 2
AUTHOR = {"name": "潘俊杰", "contact": "1172972274", "email": "jerrypaul@qq.com"}
PRODUCT_FIELDS = ("pricing_mode", "lump_type", "lump_price_cents", "lump_min_cents", "lump_max_cents", "lump_note")


def now():
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put_setting(conn, key, value):
    conn.execute("INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value, ensure_ascii=False)))


def backup(conn, reason):
    path = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
    target = path.with_name(f"{path.name}.bak-{reason}-{stamp}")
    with sqlite3.connect(str(target)) as dest:
        conn.backup(dest)
    return str(target)


def snapshot(conn, album_id):
    result = {}
    for row in conn.execute("SELECT * FROM products WHERE album_id=?", (album_id,)):
        pid = int(row["id"])
        result[str(pid)] = {"product": {k: row[k] for k in PRODUCT_FIELDS},
                            "updatedAt": row["updated_at"], "variants": {}}
        for variant in conn.execute("SELECT id,price_base_cents,price_override_cents,updated_at FROM product_variants WHERE product_id=?", (pid,)):
            result[str(pid)]["variants"][str(variant["id"])] = {
                "price_cents": variant["price_override_cents"] if variant["price_override_cents"] is not None else variant["price_base_cents"],
                "price_base_cents": variant["price_base_cents"],
                "price_override_cents": variant["price_override_cents"],
                "updatedAt": variant["updated_at"]}
    return result


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def export_catalogue(conn, album_id, out_dir):
    from .pack import safe_name
    album = db.album_summary(conn, album_id)
    products = db.list_prices(conn, album_id)
    tags = [{**dict(r), "aliases": json.loads(r["aliases"])} for r in conn.execute("SELECT * FROM param_tag ORDER BY sort_order,name")]
    for tag in tags:
        tag.update(dataType=tag["data_type"], groupId=tag["group_id"], sortOrder=tag["sort_order"])
    export_id = uuid.uuid4().hex
    baseline = snapshot(conn, album_id)
    warnings = []
    for product in products:
        product["params"] = [dict(r) for r in conn.execute("SELECT * FROM product_param WHERE product_id=? ORDER BY sort_order", (product["id"],))]
        product["productId"] = product["id"]
        product["pricingMode"] = product["pricing_mode"]
        product["lumpSum"] = {k: product.get(k) for k in PRODUCT_FIELDS if k != "pricing_mode"}
        for variant in product["variants"]:
            variant["params"] = [dict(r) for r in conn.execute("SELECT * FROM variant_param WHERE variant_id=? ORDER BY sort_order", (variant["id"],))]
            variant["price_cents"] = baseline[str(product["id"])]["variants"][str(variant["id"])]["price_cents"]
            if product["pricing_mode"] == "per_variant" and variant["price_cents"] is None:
                warnings.append({"productId": product["id"], "variantId": variant["id"], "code": "MISSING_PRICE"})
    album_assets = db.get_album_assets(conn, album_id)
    asset_paths = {}
    asset_files = []
    for kind in ("cover", "logo", "custlogo"):
        asset = album_assets[kind]
        if not asset["stored"]:
            continue
        path = branding.path_of(album_id, asset["stored"])
        if not path.is_file():
            raise ValueError(f"画册 {kind} 文件不存在，未导出 .catalogue")
        ext = path.suffix.lower()
        if ext not in (".png", ".jpg", ".jpeg"):
            raise ValueError(f"画册 {kind} 文件格式无效，未导出 .catalogue")
        member = f"assets/{kind}{ext}"
        asset_paths[kind] = member
        asset_files.append((member, path))
    manifest = {"schemaVersion": DATA_SCHEMA_VERSION, "appVersion": __version__, "exportedAt": now(),
                "importId": export_id, "albumId": album_id, "currency": album["base_currency"],
                "albumName": album["name"],
                "album": {"id": album_id, "name": album["name"],
                          "base_currency": album["base_currency"], "show_price": bool(album.get("show_price", True))},
                "assets": asset_paths,
                "rulePercent": album["rule_percent"], "productCount": len(products),
                "tagCount": len(tags), "author": AUTHOR, "warnings": warnings}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    profile = db.default_profile(conn) or {}
    name = safe_name(profile.get("name") or album["name"])
    target = out_dir / f"图册_{name}_{__version__}_{datetime.now():%Y%m%d}.catalogue"
    temporary = target.with_suffix(".tmp")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as z:
            for member, path in asset_files:
                z.write(path, member)
            for product in products:
                product["images"] = []
                product_images = db.list_images(conn, album_id, product_id=product["id"])
                for index, image in enumerate(product_images):
                    path = images.path_of(album_id, image["stored"], "v")
                    if path.is_file():
                        member = f"images/{product['id']}_{index}.jpg"
                        z.write(path, member)
                        product["images"].append(member)
                for variant in product["variants"]:
                    variant["images"] = []
                    for index, image in enumerate(db.list_images(conn, album_id, variant_id=variant["id"])):
                        path = images.path_of(album_id, image["stored"], "v")
                        if path.is_file():
                            member = f"images/{product['id']}_v{variant['id']}_{index}.jpg"
                            z.write(path, member)
                            variant["images"].append(member)
            for member, data in (("manifest.json", manifest), ("tags.json", tags), ("data.json", products)):
                z.writestr(member, json.dumps(data, ensure_ascii=False, indent=2))
            z.writestr("price_report.json", json.dumps(price_report(conn, album_id, export_id), ensure_ascii=False, indent=2))
        temporary.replace(target)
        with db.transaction(conn):
            put_setting(conn, f"export.{export_id}", {"albumId": album_id, "currency": album["base_currency"], "prices": baseline})
            put_setting(conn, f"currentImportId.{album_id}", export_id)
        return {"ok": True, "path": str(target), "filename": target.name, "manifest": manifest}
    finally:
        temporary.unlink(missing_ok=True)


def preview_report(conn, report):
    if report.get("schemaVersion") != 1:
        raise ValueError("价格报告 schemaVersion 必须为 1")
    if not isinstance(report.get("baseImportId"), str) or not report["baseImportId"] or not report.get("exportedAt"):
        raise ValueError("报告必须包含 baseImportId 和 exportedAt")
    try:
        datetime.fromisoformat(str(report["exportedAt"]).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("exportedAt 必须为 ISO8601 时间") from exc
    if not isinstance(report.get("products"), list):
        raise ValueError("products 必须为数组")
    album_id = int(report["albumId"])
    album = db.get_album(conn, album_id)
    if report.get("currency") != album.base_currency:
        raise ValueError("价格报告币种与画册不同，请先在手机端同步当前币种")
    current = snapshot(conn, album_id)
    baseline = setting(conn, "export." + str(report.get("baseImportId")), {})
    if baseline and (baseline["albumId"] != album_id or baseline["currency"] != album.base_currency):
        raise ValueError("报告基准不属于此画册或币种已变化")
    base_prices = baseline.get("prices", {})
    changes, skipped, seen = [], [], set()
    for item in report.get("products", []):
        pid = str(int(item["productId"]))
        if pid in seen:
            raise ValueError("报告包含重复产品")
        seen.add(pid)
        if pid not in current:
            skipped.append({"productId": pid, "reason": "产品不存在"})
            continue
        for field in PRODUCT_FIELDS:
            if field in item:
                remote, local = item[field], current[pid]["product"][field]
                if field.endswith("_cents") and remote is not None and (type(remote) is not int or remote < 0):
                    raise ValueError("价格必须为非负整数分")
                if field == "pricing_mode" and remote not in ("per_variant", "lump_sum"):
                    raise ValueError("未知报价模式")
                if field == "lump_type" and remote not in (None, "fixed", "range", "negotiable"):
                    raise ValueError("未知总报价类型")
                if field == "lump_note" and not isinstance(remote, str):
                    raise ValueError("报价说明必须为文本")
                base = base_prices.get(pid, {}).get("product", {}).get(field)
                if local != remote and (pid not in base_prices or remote != base):
                    changes.append({"key": f"{pid}:{field}", "productId": int(pid), "field": field,
                                    "desktop": local, "mobile": remote, "base": base,
                                    "conflict": pid not in base_prices or local != base,
                                    "desktopTime": current[pid]["updatedAt"], "mobileTime": item.get("updatedAt", report.get("exportedAt"))})
        variant_seen = set()
        for variant in item.get("variants", []):
            vid = str(int(variant["variantId"]))
            if vid in variant_seen:
                raise ValueError("报告包含重复型号")
            variant_seen.add(vid)
            if "price_cents" not in variant:
                continue
            if vid not in current[pid]["variants"]:
                skipped.append({"variantId": vid, "reason": "型号不存在或不属于该产品"})
                continue
            remote = variant.get("price_cents")
            if remote is not None and (type(remote) is not int or remote < 0):
                raise ValueError("型号价格必须为非负整数分")
            local = current[pid]["variants"][vid]["price_cents"]
            base_variant = base_prices.get(pid, {}).get("variants", {}).get(vid)
            base = base_variant["price_cents"] if base_variant else None
            if remote != local and (not base_variant or remote != base):
                changes.append({"key": f"{pid}:v{vid}", "productId": int(pid), "variantId": int(vid),
                                "field": "price_cents", "desktop": local, "mobile": remote, "base": base,
                                "conflict": not base_variant or local != base,
                                "desktopTime": current[pid]["variants"][vid]["updatedAt"],
                                "mobileTime": variant.get("updatedAt", report.get("exportedAt"))})
    return {"ok": True, "albumId": album_id, "changes": changes, "skipped": skipped,
            "staleBase": report.get("baseImportId") != setting(conn, f"currentImportId.{album_id}"),
            "expectedFingerprint": digest(current)}


def apply_report(conn, report, resolutions, expected):
    review = preview_report(conn, report)
    db.require_price_edit(conn, review["albumId"])
    if review["expectedFingerprint"] != expected:
        raise ValueError("桌面价格已变化，请重新预览")
    if not isinstance(resolutions, dict):
        raise ValueError("冲突选择必须为对象")
    if any(choice not in ("desktop", "mobile") for choice in resolutions.values()):
        raise ValueError("冲突选择只能为 desktop 或 mobile")
    for change in review["changes"]:
        if change["conflict"] and resolutions.get(change["key"]) not in ("desktop", "mobile"):
            raise ValueError("请逐项选择冲突字段使用桌面值或手机值")
    if not any(resolutions.get(c["key"], "mobile") != "desktop" for c in review["changes"]):
        return {"ok": True, "changes": 0, "backup": None}
    backup_path = backup(conn, "price-merge")
    album_id = review["albumId"]
    with db.transaction(conn):
        before = snapshot(conn, album_id)
        if digest(before) != expected:
            raise ValueError("桌面价格已变化，请重新预览")
        patches, applied = {}, 0
        for change in review["changes"]:
            if resolutions.get(change["key"], "mobile") == "desktop":
                continue
            applied += 1
            if "variantId" in change:
                # The report price is an explicit customer quote, so use the existing override column.
                db.update_variant(conn, change["variantId"], price_override_cents=change["mobile"],
                                  clear_override=change["mobile"] is None,
                                  clear_price=change["mobile"] is None)
            else:
                patches.setdefault(change["productId"], {})[change["field"]] = change["mobile"]
        for pid, patch in patches.items():
            db.update_product_pricing(conn, pid, patch)
        after = snapshot(conn, album_id)
        changed_ids = {str(c["productId"]) for c in review["changes"] if resolutions.get(c["key"], "mobile") != "desktop"}
        history = {"albumId": album_id, "currency": db.get_album(conn, album_id).base_currency,
                   "before": {p: before[p] for p in changed_ids}, "after": {p: after[p] for p in changed_ids},
                   "backup": backup_path, "time": now(), "undone": False}
        put_setting(conn, "lastPriceMerge", history)
        put_setting(conn, "lastImportTime", history["time"])
    return {"ok": True, "backup": backup_path, "changes": applied}


def undo_merge(conn):
    history = setting(conn, "lastPriceMerge")
    if not history or history.get("undone"):
        raise ValueError("没有可撤销的价格合并")
    with db.transaction(conn):
        db.require_price_edit(conn, history["albumId"])
        if db.get_album(conn, history["albumId"]).base_currency != history["currency"]:
            raise ValueError("画册币种已变化，不能自动撤销")
        current = snapshot(conn, history["albumId"])
        # Check changed prices only; unrelated text/image edits and other products survive undo.
        for pid, before in history["before"].items():
            after = history["after"].get(pid)
            local = current.get(pid)
            if not after or not local:
                raise ValueError("合并涉及的产品已被删除，不能自动撤销")
            patch = {}
            for field in PRODUCT_FIELDS:
                if before["product"][field] != after["product"][field]:
                    if local["product"][field] != after["product"][field]:
                        raise ValueError("合并后的价格又被编辑，请手工恢复或使用数据库备份")
                    patch[field] = before["product"][field]
            if patch:
                db.update_product_pricing(conn, int(pid), patch)
            for vid, old in before["variants"].items():
                new = after["variants"].get(vid)
                if new and any(old[k] != new[k] for k in ("price_base_cents", "price_override_cents")):
                    latest = local["variants"].get(vid)
                    if not latest or any(latest[k] != new[k] for k in ("price_base_cents", "price_override_cents")):
                        raise ValueError("型号价格已被再次编辑，不能自动撤销")
                    db.update_variant(conn, int(vid), price_base_cents=old["price_base_cents"],
                                      clear_price=old["price_base_cents"] is None,
                                      price_override_cents=old["price_override_cents"],
                                      clear_override=old["price_override_cents"] is None)
        history["undone"] = True
        put_setting(conn, "lastPriceMerge", history)
    return {"ok": True}


def price_report(conn, album_id, base_import_id=None):
    album = db.get_album(conn, album_id)
    current = snapshot(conn, album_id)
    return {"schemaVersion": 1, "baseImportId": base_import_id or setting(conn, f"currentImportId.{album_id}", ""),
            "albumId": album_id, "currency": album.base_currency, "exportedAt": now(),
            "products": [{"productId": int(pid), **p["product"], "updatedAt": p["updatedAt"],
                          "variants": [{"variantId": int(vid), "price_cents": v["price_cents"], "updatedAt": v["updatedAt"]}
                                       for vid, v in p["variants"].items()]} for pid, p in current.items()]}
