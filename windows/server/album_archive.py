"""Portable colleague archives. Never replace the legacy customer-ZIP parser."""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import stat
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import branding, db, images
from .param_values import normalize_unit
from .version import __version__

MANIFEST = "album-archive.json"
FORMAT = "jerry-free-album/full"
VERSION = 1
MAX_TOTAL = 2 * 1024**3
MAX_MEMBER = 64 * 1024**2
TABLES = ("customers", "profiles", "albums", "model_tag", "products", "product_variants", "param_tag",
          "product_param", "variant_param", "images", "selection_orders",
          "selection_items", "album_refs", "currency_changes", "price_anchors")
IDENTITIES = {table: "id" for table in TABLES if table not in ("product_param", "variant_param")}


class ArchiveError(ValueError):
    pass


class TagConflicts(ArchiveError):
    def __init__(self, conflicts, fingerprint):
        super().__init__("请先选择标签冲突的处理方式；尚未导入任何数据")
        self.conflicts = conflicts
        self.fingerprint = fingerprint


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def member_name(name):
    if (not isinstance(name, str) or not name or "\\" in name or ":" in name or "\x00" in name
            or PurePosixPath(name).is_absolute() or any(p in ("", ".", "..") for p in name.split("/"))):
        raise ArchiveError("压缩包包含不安全的文件路径")
    return name


def _rows(conn, table, column, ids):
    if not ids:
        return []
    # Keep each SQL below SQLite's parameter limit, including large albums.
    ids = sorted(ids)
    result = []
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        marks = ",".join("?" for _ in chunk)
        result.extend(dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE {column} IN ({marks})", chunk))
    return result


def collect(conn, album_id):
    db.get_album(conn, album_id)
    albums, visited = {album_id}, set()
    while albums - visited:
        batch = albums - visited
        visited.update(batch)
        refs = _rows(conn, "album_refs", "album_id", batch)
        orders = _rows(conn, "selection_orders", "album_id", batch)
        items = _rows(conn, "selection_items", "order_id", {o["id"] for o in orders})
        referenced = {r["product_id"] for r in refs + items}
        albums.update(p["album_id"] for p in _rows(conn, "products", "id", referenced))
    data = {table: [] for table in TABLES}
    data["albums"] = _rows(conn, "albums", "id", albums)
    data["model_tag"] = _rows(conn, "model_tag", "album_id", albums)
    data["products"] = _rows(conn, "products", "album_id", albums)
    pids = {p["id"] for p in data["products"]}
    data["product_variants"] = _rows(conn, "product_variants", "product_id", pids)
    vids = {v["id"] for v in data["product_variants"]}
    data["product_param"] = _rows(conn, "product_param", "product_id", pids)
    data["variant_param"] = _rows(conn, "variant_param", "variant_id", vids)
    tids = {p["tag_id"] for table in ("product_param", "variant_param") for p in data[table]}
    done = set()
    while tids - done:
        tags = _rows(conn, "param_tag", "id", tids - done)
        done.update(tids)
        data["param_tag"].extend(tags)
        tids.update(t["merged_to"] for t in tags if t["merged_to"])
    for table in ("images", "selection_orders", "album_refs", "currency_changes", "price_anchors"):
        data[table] = _rows(conn, table, "album_id", albums)
    data["selection_items"] = _rows(conn, "selection_items", "order_id", {o["id"] for o in data["selection_orders"]})
    data["customers"] = _rows(conn, "customers", "id", {o["customer_id"] for o in data["selection_orders"] if o.get("customer_id")})
    default = db.default_profile(conn)
    for order in data["selection_orders"]:
        if order["profile_id"] is None:
            order["profile_id"] = default["id"] if default else None
    data["profiles"] = _rows(conn, "profiles", "id", {o["profile_id"] for o in data["selection_orders"] if o["profile_id"] is not None})
    if any(o["profile_id"] is None for o in data["selection_orders"]):
        # An empty source identity must not silently become the recipient's identity.
        empty = {r["name"]: "" if r["type"] == "TEXT" else 0 for r in conn.execute("PRAGMA table_info(profiles)")}
        empty.update(id=1, created_at=db._ts(), updated_at=db._ts())
        data["profiles"].append(empty)
        for order in data["selection_orders"]:
            if order["profile_id"] is None:
                order["profile_id"] = empty["id"]
    return data


def _resources(data):
    """Derive every expected resource path from validated records, never ZIP paths."""
    resources = {}
    for row in data["images"]:
        stored = row["stored"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", stored):
            raise ArchiveError("图片落盘名无效")
        for kind in ("v", "t"):
            member = f"images/{row['album_id']}/{stored}_{kind}.jpg"
            resources[member] = ("images", row["album_id"], stored, kind)
    for album in data["albums"]:
        for kind in ("cover", "logo", "custlogo"):
            stored = album[kind + "_stored"]
            if not stored:
                continue
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}\.(?:png|jpg|jpeg)", stored, re.I):
                raise ArchiveError("封面或 Logo 落盘名无效")
            resources[f"branding/{album['id']}/{stored}"] = ("branding", album["id"], stored, "")
    return resources


def resource_path(resource, album_id=None, image_root=None):
    kind, aid, stored, size = resource
    aid = aid if album_id is None else album_id
    return images.path_of(aid, stored, size, root=image_root) if kind == "images" else branding.path_of(aid, stored)


def archive_summary(conn, album_id):
    data = collect(conn, album_id)
    return {"ok": True, "albums": [{"id": a["id"], "name": a["name"]} for a in data["albums"]],
            "counts": {table: len(rows) for table, rows in data.items()},
            "includesInternalPrices": True, "includesQuotationProfiles": bool(data["profiles"])}


def export_archive(conn, album_id, out_dir):
    from .pack import safe_name
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    export_id = uuid.uuid4().hex
    target = out_dir / f"{safe_name(db.get_album(conn, album_id).name)}_完整画册_{export_id[:10]}.zip"
    temporary = target.with_suffix(".tmp")
    try:
        with db.transaction(conn):
            data = collect(conn, album_id)
            raw = encoded(data)
            if len(raw) > MAX_MEMBER:
                raise ArchiveError("画册记录超过完整包大小限制")
            manifest = {"format": FORMAT, "formatVersion": VERSION, "databaseSchema": db.SCHEMA_VERSION,
                        "appVersion": __version__, "exportId": export_id, "albumId": album_id,
                        "exportedAt": datetime.now().astimezone().isoformat(),
                        "counts": {table: len(rows) for table, rows in data.items()},
                        "records": {"path": "records.json", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)},
                        "resources": []}
            total = len(raw)
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("records.json", raw)
                for member, resource in sorted(_resources(data).items()):
                    path = resource_path(resource)
                    if not path.is_file():
                        raise ArchiveError(f"完整包缺少资源，导出已停止：{member}")
                    payload = path.read_bytes()
                    total += len(payload)
                    if len(payload) > MAX_MEMBER or total > MAX_TOTAL:
                        raise ArchiveError("完整画册包超过大小限制")
                    z.writestr(member, payload)
                    manifest["resources"].append({"path": member, "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()})
                z.writestr(MANIFEST, encoded(manifest))
        temporary.replace(target)
        return {"ok": True, "path": str(target), "filename": target.name, "manifest": manifest}
    finally:
        temporary.unlink(missing_ok=True)


def is_archive(path):
    try:
        with zipfile.ZipFile(path) as z:
            return MANIFEST in z.namelist()
    except (OSError, zipfile.BadZipFile):
        return False  # Legacy parser retains its existing error codes.


def _checked_json(z, descriptor):
    path = member_name(descriptor["path"])
    payload = z.read(path)
    if len(payload) != descriptor["bytes"] or hashlib.sha256(payload).hexdigest() != descriptor["sha256"]:
        raise ArchiveError(f"完整包文件校验失败：{path}")
    return json.loads(payload)


def read_archive(path):
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > 200000 or sum(i.file_size for i in infos) > MAX_TOTAL:
                raise ArchiveError("完整包解压后超过大小限制")
            names = set()
            for info in infos:
                name = member_name(info.filename)
                if name.casefold() in names or info.file_size > MAX_MEMBER or stat.S_ISLNK(info.external_attr >> 16):
                    raise ArchiveError("完整包有重复文件、符号链接或超大文件")
                names.add(name.casefold())
            manifest = json.loads(z.read(MANIFEST))
            if (not isinstance(manifest, dict) or not isinstance(manifest.get("counts"), dict)
                    or not isinstance(manifest.get("records"), dict) or not isinstance(manifest.get("resources"), list)
                    or type(manifest.get("albumId")) is not int or manifest["albumId"] <= 0):
                raise ArchiveError("完整包索引格式无效")
            if manifest.get("format") != FORMAT or manifest.get("formatVersion") != VERSION:
                raise ArchiveError("不支持此完整包格式，请升级软件；原包不会更改")
            if type(manifest.get("databaseSchema")) is not int or manifest["databaseSchema"] > db.SCHEMA_VERSION:
                raise ArchiveError("完整包来自更新的软件版本，请先升级")
            if manifest["records"]["path"] != "records.json":
                raise ArchiveError("完整包缺少标准记录文件")
            data = _checked_json(z, manifest["records"])
            expected = {MANIFEST.casefold(), "records.json"}
            for resource in manifest["resources"]:
                member = member_name(resource["path"])
                if member.casefold() in expected:
                    raise ArchiveError("资源索引重复")
                expected.add(member.casefold())
                # Stream checksums instead of holding the whole archive in memory.
                hasher, size = hashlib.sha256(), 0
                with z.open(member) as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        size += len(chunk)
                        hasher.update(chunk)
                if size != resource["bytes"] or hasher.hexdigest() != resource["sha256"]:
                    raise ArchiveError(f"完整包资源校验失败：{member}")
            if expected != names:
                raise ArchiveError("完整包资源索引与文件不一致")
            # Complete archives predating customer management have no customer
            # table. Normalize only after checksum validation; never alter ZIPs.
            if manifest["databaseSchema"] < 14 and isinstance(data, dict) and "customers" not in data:
                data["customers"] = []
                manifest["counts"]["customers"] = 0
            if manifest["databaseSchema"] < 15 and isinstance(data, dict) and "model_tag" not in data:
                data["model_tag"] = []
                manifest["counts"]["model_tag"] = 0
            if manifest["databaseSchema"] < 16 and isinstance(data, dict) and "price_anchors" not in data:
                data["price_anchors"] = []
                manifest["counts"]["price_anchors"] = 0
            return manifest, data
    except ArchiveError:
        raise
    except (OSError, KeyError, TypeError, ValueError, AttributeError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ArchiveError(f"完整包不完整或已损坏：{exc}") from exc


FOREIGN = {
    "model_tag": {"album_id": "albums"},
    "products": {"album_id": "albums"}, "product_variants": {"product_id": "products"},
    "param_tag": {"merged_to": "param_tag"},
    "product_param": {"product_id": "products", "tag_id": "param_tag"},
    "variant_param": {"variant_id": "product_variants", "tag_id": "param_tag"},
    "images": {"album_id": "albums", "product_id": "products", "variant_id": "product_variants"},
    "selection_orders": {"album_id": "albums", "profile_id": "profiles", "customer_id": "customers"},
    "selection_items": {"order_id": "selection_orders", "product_id": "products", "variant_id": "product_variants"},
    "album_refs": {"album_id": "albums", "product_id": "products"},
    "currency_changes": {"album_id": "albums"},
    "price_anchors": {"album_id": "albums"},
}


def validate_records(conn, manifest, data):
    if not isinstance(data, dict) or set(data) != set(TABLES):
        raise ArchiveError("完整包记录表不完整")
    lookups = {}
    for table, rows in data.items():
        if not isinstance(rows, list) or len(rows) != manifest["counts"].get(table):
            raise ArchiveError(f"记录数量不一致：{table}")
        columns = {r["name"]: dict(r) for r in conn.execute(f"PRAGMA table_info({table})")}
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or set(row) - set(columns):
                raise ArchiveError(f"未知字段或记录格式错误：{table}")
            for field, col in columns.items():
                if field not in row:
                    if col["pk"] or (col["notnull"] and col["dflt_value"] is None):
                        raise ArchiveError(f"缺少字段：{table}.{field}")
                    continue
                value = row[field]
                kind = col["type"].upper()
                if value is None:
                    if col["notnull"] or col["pk"]:
                        raise ArchiveError(f"必填字段为空：{table}.{field}")
                elif ((kind == "TEXT" and not isinstance(value, str))
                      or (kind == "INTEGER" and type(value) is not int)
                      or (kind == "REAL" and (type(value) not in (int, float) or not math.isfinite(value)))):
                    raise ArchiveError(f"字段类型错误：{table}.{field}")
            key = row.get("id") if table in IDENTITIES else (row.get("product_id", row.get("variant_id")), row.get("tag_id"))
            if (table in IDENTITIES and table != "param_tag" and (type(key) is not int or key <= 0)) or key in seen:
                raise ArchiveError(f"标识重复或无效：{table}")
            seen.add(key)
        lookups[table] = {row["id"]: row for row in rows} if table in IDENTITIES else {}
    if manifest["albumId"] not in lookups["albums"]:
        raise ArchiveError("完整包找不到主画册")
    for table, fields in FOREIGN.items():
        for row in data[table]:
            for field, parent in fields.items():
                value = row.get(field)
                if value is not None and value != "" and value not in lookups[parent]:
                    raise ArchiveError(f"关联记录缺失：{table}.{field}")
    for row in data["images"]:
        if row["product_id"] is not None and lookups["products"][row["product_id"]]["album_id"] != row["album_id"]:
            raise ArchiveError("图片与产品所属画册不一致")
        if row["variant_id"] is not None and lookups["product_variants"][row["variant_id"]]["product_id"] != row["product_id"]:
            raise ArchiveError("型号图片与产品不一致")
    for row in data["selection_items"]:
        if row["variant_id"] is not None and lookups["product_variants"][row["variant_id"]]["product_id"] != row["product_id"]:
            raise ArchiveError("单据型号与产品不一致")
    for row in data["price_anchors"]:
        if row["owner_kind"] not in ("product", "variant"):
            raise ArchiveError("价格人民币锚点的归属类型无效")
        owners = lookups["products"] if row["owner_kind"] == "product" else lookups["product_variants"]
        owner = owners.get(row["owner_id"])
        if owner is None:
            raise ArchiveError("价格人民币锚点找不到对应产品或型号")
        owner_album = owner["album_id"] if row["owner_kind"] == "product" else lookups["products"][owner["product_id"]]["album_id"]
        if owner_album != row["album_id"]:
            raise ArchiveError("价格人民币锚点与画册不一致")
    model_keys = set()
    for tag in data["model_tag"]:
        key = (tag["album_id"], tag["code"].casefold())
        if not tag["code"].strip() or key in model_keys:
            raise ArchiveError("型号标签为空或重复")
        model_keys.add(key)
    if any(row.get("profile_id") is None for row in data["selection_orders"]):
        raise ArchiveError("完整包单据缺少导出身份，不能替换为本机默认身份")
    for tag in data["param_tag"]:
        aliases = json.loads(tag["aliases"])
        if (not isinstance(aliases, list) or any(not isinstance(alias, str) for alias in aliases)
                or not tag["id"] or not tag["name"].strip() or tag["data_type"] not in ("text", "number", "enum")
                or tag["status"] not in ("active", "inactive", "merged") or not math.isfinite(tag["step"]) or tag["step"] <= 0):
            raise ArchiveError("完整包标签定义无效")
    expected_resources = set(_resources(data))
    if expected_resources != {r["path"] for r in manifest["resources"]}:
        raise ArchiveError("图片或品牌资源未被完整索引")


def _definition(tag):
    return {"name": tag["name"].casefold(), "unit": normalize_unit(tag["unit"]).casefold(),
            "data_type": tag["data_type"], "step": tag["step"], "group_id": tag["group_id"],
            "sort_order": tag["sort_order"], "status": tag["status"],
            "aliases": sorted(alias.casefold() for alias in json.loads(tag["aliases"]))}


def _compatible(source, target):
    return (source["data_type"] == target["data_type"]
            and normalize_unit(source["unit"]).casefold() == normalize_unit(target["unit"]).casefold())


def plan_tags(conn, manifest, data, resolutions=None, expected_fingerprint=None):
    if resolutions is None:
        resolutions = {}
    if not isinstance(resolutions, dict):
        raise ArchiveError("标签处理选项格式不正确")
    local = [dict(r) for r in conn.execute("SELECT * FROM param_tag ORDER BY id")]
    fingerprint = digest([manifest["records"]["sha256"], local])
    if resolutions and expected_fingerprint != fingerprint:
        raise ArchiveError("本机标签库已经变化，请重新导入并选择冲突处理方式")
    conflicts, plans = [], {}
    for source in data["param_tag"]:
        matches = {}
        for name in [source["name"], *json.loads(source["aliases"])]:
            found = db.resolve_tag(conn, name)
            if found:
                matches[found["id"]] = dict(found)
        if not matches:
            plans[source["id"]] = None
            continue
        if len(matches) == 1 and _definition(source) == _definition(next(iter(matches.values()))):
            plans[source["id"]] = next(iter(matches))
            continue
        compatible = [tag for tag in matches.values() if _compatible(source, tag)]
        conflicts.append({"tagId": source["id"], "incoming": source, "desktop": list(matches.values()),
                          "localChoices": [{"id": tag["id"], "name": tag["name"]} for tag in compatible]})
        choice = resolutions.get(source["id"])
        if choice == "separate":
            plans[source["id"]] = None
        elif isinstance(choice, str) and choice.startswith("local:") and choice[6:] in {t["id"] for t in compatible}:
            plans[source["id"]] = choice[6:]
        elif choice is not None or source["id"] in resolutions:
            raise ArchiveError("标签处理选项无效；不同单位或类型的标签应另建名称")
    if any(c["tagId"] not in resolutions for c in conflicts):
        raise TagConflicts(conflicts, fingerprint)
    if set(resolutions) - {c["tagId"] for c in conflicts}:
        raise ArchiveError("标签冲突已变化，请重新预览")
    return plans


def _insert(conn, table, row):
    fields = list(row)
    marks = ",".join("?" for _ in fields)
    return conn.execute(f"INSERT INTO {table}({','.join(fields)}) VALUES({marks})", [row[f] for f in fields]).lastrowid


def _copy_resource(z, member, target, created, descriptor):
    target.parent.mkdir(parents=True, exist_ok=True)
    hasher, size = hashlib.sha256(), 0
    with target.open("xb") as dest:
        created.append(target)
        with z.open(member) as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                size += len(chunk)
                if size > MAX_MEMBER:
                    raise ArchiveError("资源超过大小限制")
                hasher.update(chunk)
                dest.write(chunk)
    if size != descriptor["bytes"] or hasher.hexdigest() != descriptor["sha256"]:
        raise ArchiveError("资源在导入过程中发生变化")


def restore_archive(conn, path, name_override="", image_root=None, resolutions=None, expected_fingerprint=None):
    manifest, data = read_archive(path)
    try:
        validate_records(conn, manifest, data)
        created, directories, maps = [], set(), {table: {} for table in IDENTITIES}
        renamed, alias_skipped = [], []
        with db.transaction(conn):
            try:
                plans = plan_tags(conn, manifest, data, resolutions, expected_fingerprint)
                reserved = set()
                for tag in conn.execute("SELECT name,aliases FROM param_tag"):
                    reserved.update(name.casefold() for name in [tag["name"], *json.loads(tag["aliases"])])
                for source in data["param_tag"]:
                    old = source["id"]
                    if plans[old] is not None:
                        maps["param_tag"][old] = plans[old]
                        continue
                    row = dict(source)
                    base, name, number = row["name"], row["name"], 1
                    while name.casefold() in reserved:
                        name = f"{base}（导入{number if number > 1 else ''}）"
                        number += 1
                    aliases = []
                    for alias in json.loads(row["aliases"]):
                        if alias.casefold() in reserved or alias.casefold() == name.casefold():
                            alias_skipped.append(alias)
                        else:
                            aliases.append(alias)
                    row.update(id="tag_" + uuid.uuid4().hex, name=name, aliases=json.dumps(aliases, ensure_ascii=False), merged_to=None, use_count=0)
                    _insert(conn, "param_tag", row)
                    maps["param_tag"][old] = row["id"]
                    reserved.update(n.casefold() for n in [name, *aliases])
                    if name != base:
                        renamed.append({"from": base, "to": name})
                for source in data["param_tag"]:
                    if source["merged_to"] and plans[source["id"]] is None:
                        conn.execute("UPDATE param_tag SET merged_to=? WHERE id=?", (maps["param_tag"][source["merged_to"]], maps["param_tag"][source["id"]]))
                for table, owner in (("product_param", "product_id"), ("variant_param", "variant_id")):
                    mapped = set()
                    for row in data[table]:
                        key = (row[owner], maps["param_tag"][row["tag_id"]])
                        if key in mapped:
                            raise ArchiveError("同一产品或型号的两个导入标签不能合并到同一本机标签，请另建导入标签")
                        mapped.add(key)
                for table in TABLES:
                    if table == "param_tag":
                        continue
                    for source in data[table]:
                        row = dict(source)
                        old = row.pop("id", None) if table in IDENTITIES else None
                        for field, parent in FOREIGN.get(table, {}).items():
                            if row.get(field) is not None:
                                row[field] = maps[parent][row[field]]
                        if table == "price_anchors":
                            owner_table = "products" if row["owner_kind"] == "product" else "product_variants"
                            row["owner_id"] = maps[owner_table][row["owner_id"]]
                        if table == "profiles":
                            row["is_default"] = 0
                        elif table == "albums":
                            if old == manifest["albumId"] and name_override.strip():
                                row["name"] = name_override.strip()
                            row.update(folder_path="", packed_revision=-1, packed_at=None)
                        elif table in ("products", "product_variants"):
                            row["dirty"] = 1
                        inserted = _insert(conn, table, row)
                        if table in IDENTITIES:
                            maps[table][old] = inserted
                if manifest["databaseSchema"] < 15:
                    db._seed_model_tags(conn, set(maps["albums"].values()))
                if manifest["databaseSchema"] < 16:
                    db._seed_cny_price_anchors(conn)
                conn.execute("UPDATE param_tag SET use_count=(SELECT COUNT(*) FROM product_param p WHERE p.tag_id=param_tag.id)+(SELECT COUNT(*) FROM variant_param v WHERE v.tag_id=param_tag.id)")
                with zipfile.ZipFile(path) as z:
                    descriptors = {r["path"]: r for r in manifest["resources"]}
                    for member, resource in _resources(data).items():
                        target = resource_path(resource, maps["albums"][resource[1]], image_root)
                        if not target.parent.exists():
                            directories.add(target.parent)
                        _copy_resource(z, member, target, created, descriptors[member])
                if conn.execute("PRAGMA foreign_key_check").fetchone():
                    raise ArchiveError("导入后的数据关系校验未通过")
            except Exception:
                # Clean only files we created, while the database write lock is held.
                for file in reversed(created):
                    file.unlink(missing_ok=True)
                for directory in directories:
                    if directory.is_dir() and not any(directory.iterdir()):
                        directory.rmdir()
                raise
        main = maps["albums"][manifest["albumId"]]
        return {"album_id": main, "album_name": db.get_album(conn, main).name,
                "products": len(data["products"]), "variants": len(data["product_variants"]), "images": len(data["images"]),
                "images_missing": 0, "archiveFormat": FORMAT, "importedAlbums": [{"id": maps["albums"][a["id"]], "name": db.get_album(conn, maps["albums"][a["id"]]).name} for a in data["albums"]],
                "tagRenames": renamed, "idMap": maps,
                "warnings": [{"code": "FULL_ARCHIVE", "message": "完整画册已恢复：录入价、覆盖价、加价规则、参数、图片、封面和 Logo 均保留。"},
                             {"code": "LOCAL_PATH_RESET", "message": "原电脑文件夹路径、客户端配对、全局设置和历史导出文件未搬移；新画册显示为待打包。已有单据沿用导出时的身份，未替换本机默认身份。"}]
                            + ([{"code": "DEPENDENCIES", "message": f"包含 {len(data['albums']) - 1} 本引用来源画册，已新建并恢复关联。"}] if len(data["albums"]) > 1 else [])
                            + ([{"code": "TAG_RENAMES", "message": "为保留两套标签，已另建：" + "、".join(r["from"] + " → " + r["to"] for r in renamed)}] if renamed else [])
                            + ([{"code": "TAG_ALIASES", "message": "为避免与本机标签冲突，导入标签未启用以下别名：" + "、".join(alias_skipped)}] if alias_skipped else [])}
    except (TagConflicts, ArchiveError):
        raise
    except (KeyError, TypeError, ValueError, OSError, sqlite3.DatabaseError) as exc:
        raise ArchiveError(f"完整包导入失败，数据库已回滚：{exc}") from exc
