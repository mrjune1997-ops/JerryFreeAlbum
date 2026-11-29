"""
批量导入：把一堆 (相对路径, 字节) 变成库里的产品与图片记录。

为什么和 HTTP 分开
------------------
「拖 500 张图进来」是这套软件里最重的一次操作，也是最容易出错的地方。
把编排逻辑留在纯函数里，测试可以造几百个假文件跑完整流程，不用起浏览器。

两阶段刻意分开
--------------
阶段 A（无事务）：解码、缩放、落盘、判定归属
阶段 B（单事务）：建产品、查重、插库、重排顺序、置脏、版本号 +1

落盘放在事务外，是因为写 500 个文件要几秒，把这几秒包在 BEGIN IMMEDIATE 里
会把整个库锁住，其他窗口读价格都会卡。代价是事务失败时磁盘上留下几张没有
库记录的图 —— 无害，下次导入同一张图会被 sha1 认出来直接复用。

归属规则：文件夹名优先，文件名兜底
---------------------------------
'LED投光灯FL-200/01.jpg' 里的 01.jpg 不含型号，型号只在文件夹名上。
认出了文件夹名里的型号之后：
  * 库里已有该型号 → 直接归位
  * 库里没有，且允许新建 → 按文件夹建产品（产品名 = 文件夹名，型号 = 抠出的型号）
  * 库里有，但该文件夹名下已经有别的型号 → 归位，不重复建

预览与执行共用同一套判定
------------------------
plan() 只做「读文件名 + 查库」，不解码不落盘，用来在导入前给用户看一眼。
它和 import_files() 必须走同一个 resolve()，否则预览说「新建 12 个产品」、
真正导入却建了 13 个 —— 用户会以为软件算错了。
"""

from __future__ import annotations

import sqlite3
from typing import Callable, Iterable, Optional
from pathlib import Path

from . import db as _db
from . import images as _images
from .image_match import (
    basename, match_one, match_path, natural_key, extract_sku, split_dirs,
    split_folder_name, is_numeric_name, sku_key, PathMatch,
)


class _Ctx:
    """一次导入的上下文：库里已有的型号 + 本批将要新建的型号。"""

    def __init__(self, conn: sqlite3.Connection, album_id: int):
        self.conn = conn
        self.album_id = album_id
        self.sku2pid: dict[str, int] = _db.sku_index(conn, album_id)
        self.skus: list[str] = list(self.sku2pid.keys())
        self.by_key: dict[str, str] = {}      # 型号指纹 -> 库里的写法
        for s in self.skus:
            self.by_key.setdefault(sku_key(s), s)
        # 型号 -> 库里已有的品类。归位的老产品也要能显示品类，
        # 否则预览里新导入的文件夹有品类、老文件夹一片空白，看着像坏了。
        self.cat_by_sku: dict[str, str] = {}
        for row in conn.execute(
            "SELECT sku, category FROM products WHERE album_id = ?", (album_id,)
        ).fetchall():
            s = (row["sku"] or "").strip()
            if s:
                self.cat_by_sku.setdefault(s, row["category"] or "")
        # key -> {sku, name, folder, count}：本批要新建的产品。
        # 用指纹做键，'FL-200' 与 'FL200' 两个文件夹合并成一个产品 ——
        # 它们是同一个型号的两种写法，建成两个产品会让客户看到重复条目。
        self.new: dict[str, dict] = {}

    def canonical(self, sku: str) -> str:
        """
        把文件夹里抠出的型号归一到一个写法。

        优先级：本批已决定新建的写法 > 库里的写法 > 原样。
        第一层不能少：'FL-200/' 与 'FL200/' 在同一批里时，前者决定了产品型号，
        后者必须跟着用 'FL-200'，否则阶段 B 按型号查不到刚建的产品 id，
        图会被挂成待认领（而预览说"归入"）。
        """
        k = sku_key(sku)
        if k in self.new:
            return self.new[k]["sku"]
        return self.by_key.get(k, sku)

    def resolve(self, path: str, allow_new: bool) -> dict:
        """
        判定一张图归谁。返回
        {product_id, sku, folder, matched_by, reason, action, candidates}

        action:  link 归已有产品 / new 本批新建 / claim 待认领
        """
        pm: PathMatch = match_path(path, self.skus)

        if pm.product_sku:
            pid = self.sku2pid.get(pm.product_sku)
            if pid is not None:
                return {"product_id": pid, "sku": pm.product_sku,
                        "folder": pm.folder, "matched_by": pm.matched_by,
                        "category": self.cat_by_sku.get(pm.product_sku, ""),
                        "reason": pm.reason, "action": "link",
                        "candidates": pm.candidates}

        # 文件夹名里抠出了型号，库里还没有 —— 可以新建
        if allow_new and pm.folder_sku:
            sku = self.canonical(pm.folder_sku)
            k = sku_key(sku)
            if k not in self.new:
                # 品类从文件夹名拆：「LED投光灯FL-200」→「LED投光灯」。
                # 拆不出就留空，不硬编一个假分类。
                cat, _ = split_folder_name(pm.folder or "")
                self.new[k] = {"sku": sku, "name": pm.folder or sku,
                               "category": cat, "folder": pm.folder, "count": 0}
            self.new[k]["count"] += 1
            return {"product_id": None, "sku": sku, "folder": pm.folder,
                    "category": self.new[k]["category"],
                    "matched_by": pm.matched_by or "folder",
                    "reason": "new", "action": "new",
                    "candidates": pm.candidates}

        return {"product_id": None, "sku": pm.folder_sku or "",
                "folder": pm.folder, "category": "",
                "matched_by": pm.matched_by,
                "reason": pm.reason or "none",
                "action": "claim", "candidates": pm.candidates}


def plan(
    conn: sqlite3.Connection,
    album_id: int,
    paths: Iterable[str],
    allow_new: bool = True,
) -> dict:
    """
    导入前的预览：不解码、不落盘，只看路径。

    给用户的三个数字必须能对上：新建 N 个产品 / 归入 M 张 / 待认领 K 张。
    所以这里也走 _Ctx.resolve，和真正导入同一个判定。
    """
    ctx = _Ctx(conn, album_id)
    names = [p for p in paths if (basename(p) or "").strip()]

    link = new = claim = 0
    folder_rows: dict[str, dict] = {}

    for p in names:
        r = ctx.resolve(p, allow_new)
        if r["action"] == "link":
            link += 1
        elif r["action"] == "new":
            new += 1
        else:
            claim += 1

        key = r["folder"] or "（根目录）"
        row = folder_rows.get(key)
        if row is None:
            row = {"folder": key, "images": 0, "action": r["action"],
                   "sku": r["sku"] or "", "category": r.get("category") or "",
                   "names": []}
            folder_rows[key] = row
        row["images"] += 1
        if not row["category"] and r.get("category"):
            row["category"] = r["category"]
        if len(row["names"]) < 4:
            row["names"].append(basename(p))

    # 本批新建的产品：把 plan 里逐文件的 new 收敛成逐产品
    new_products = []
    for info in ctx.new.values():
        new_products.append({"sku": info["sku"], "name": info["name"],
                             "category": info.get("category", ""),
                             "folder": info["folder"], "images": info["count"]})
    new_products.sort(key=lambda p: natural_key(p["sku"]))

    folders = sorted(
        folder_rows.values(),
        # 待认领排最前：它需要人处理，归位/新建的都不需要动手。
        # 塞在列表底下，用户永远看不到「有 180 张没认出来」。
        key=lambda r: ({"claim": 0, "new": 1, "link": 2}[r["action"]], r["folder"]),
    )
    return {
        "total": len(names),
        "link": link,
        "new": new,
        "new_count": len(new_products),    # 会新建几个产品（给界面显示）
        "claim": claim,
        "new_products": new_products,
        "folders": folders,
        "existing_skus": len(ctx.sku2pid),
    }


def import_files(
    conn: sqlite3.Connection,
    album_id: int,
    items: Iterable[tuple[str, bytes]],
    root: Optional[Path] = None,
    allow_new: bool = True,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> dict:
    """
    items: [(相对路径, 内容字节)]，顺序即用户拖进来的顺序。
           相对路径要带目录（'FL-200/01.jpg'），否则文件夹优先规则无从生效。

    返回
    ----
    {
      "items":      [{filename, id, product_id, sku, reason, duplicate, ...}],
      "rejected":   [{filename, code, message}],
      "added": n, "duplicates": n, "rejected_count": n,
      "matched": n, "ambiguous": n, "unmatched": n,
      "created": [{product_id, sku, name, images}],
      "affected_products": [pid...],
      "album": summary, "stats": {...}
    }
    """
    items = list(items)
    total = len(items)
    ctx = _Ctx(conn, album_id)

    # ---------------- 阶段 A：解码 + 落盘 + 判定（不碰库）
    staged: list[dict] = []
    rejected: list[dict] = []

    for idx, (path, data) in enumerate(items):
        name = basename(path)
        if on_progress:
            on_progress(idx + 1, total, name)

        if not name:
            rejected.append({"filename": "", "code": "NO_NAME",
                             "message": "文件没有名字"})
            continue
        if not _images.has_ext(name):
            rejected.append({
                "filename": name, "code": "UNSUPPORTED",
                "message": f"不是支持的图片格式（{'、'.join(sorted(_images.SUPPORTED_EXT))}）",
            })
            continue

        try:
            info = _images.save(album_id, name, data, root=root)
        except _images.ImageError as e:
            rejected.append({"filename": name, "code": e.code, "message": e.message})
            continue
        except Exception as e:                       # 兜底：一张坏图不能毁掉整批
            rejected.append({"filename": name, "code": "UNKNOWN",
                             "message": f"处理失败：{e}"})
            continue

        r = ctx.resolve(path, allow_new)
        staged.append({
            "filename": name,
            "path": path,
            "stored": info["stored"],
            "width": info["width"],
            "height": info["height"],
            "bytes": info["bytes"],
            "sku": r["sku"],
            "folder": r["folder"],
            "category": r.get("category", ""),
            "reason": r["reason"],
            "matched_by": r["matched_by"],
            "candidates": r["candidates"],
            "product_id": r["product_id"],
            "action": r["action"],
        })

    # ---------------- 阶段 B：建产品 + 查重 + 入库（单事务）
    out_items: list[dict] = []
    created: list[dict] = []
    added = 0
    dup = 0
    affected: set[int] = set()

    with _db.transaction(conn):
        # 先把本批要新建的产品建出来。按型号自然序，保证多次导入同样一批文件夹
        # 得到相同的产品排序。
        for k in sorted(ctx.new.keys(), key=natural_key):
            info = ctx.new[k]
            sku = info["sku"]
            try:
                pid = _db.create_product(
                    conn, album_id, sku, info["name"],
                    category=info.get("category", ""),
                )
            except _db.MigrateError:
                # 并发导入时另一个请求刚建了同型号，用它
                pid = ctx.sku2pid.get(sku)
                if pid is None:
                    continue
            else:
                ctx.sku2pid[sku] = pid
                ctx.by_key[sku_key(sku)] = sku
                ctx.skus.append(sku)
                created.append({"product_id": pid, "sku": sku,
                                "name": info["name"],
                                "category": info.get("category", ""),
                                "images": info["count"]})

        for rec in staged:
            pid = rec["product_id"]
            if rec["action"] == "new":
                pid = ctx.sku2pid.get(rec["sku"])

            # 去重粒度是「同一产品 + 同一张图」。同一张图挂到另一个产品是允许的
            # （系列全家福给几个产品各用一次），物理文件仍只有一份。
            existing = conn.execute(
                "SELECT id, product_id FROM images"
                " WHERE album_id = ? AND stored = ? AND COALESCE(product_id, 0) = ?",
                (album_id, rec["stored"], pid or 0),
            ).fetchone()

            if existing:
                dup += 1
                out_items.append({
                    "id": int(existing["id"]),
                    "filename": rec["filename"],
                    "path": rec["path"],
                    "product_id": existing["product_id"],
                    "sku": rec["sku"],
                    "reason": rec["reason"],
                    "matched_by": rec["matched_by"],
                    "candidates": rec["candidates"],
                    "duplicate": True,
                    "width": rec["width"],
                    "height": rec["height"],
                })
                continue

            iid = _db.add_image(
                conn, album_id, pid, rec["filename"], rec["stored"],
                ext=".jpg", width=rec["width"], height=rec["height"],
                bytes_=rec["bytes"], guess=rec["sku"] or "",
            )
            if iid is None:                          # 并发导入撞了唯一索引
                dup += 1
                continue

            added += 1
            if pid is not None:
                affected.add(pid)

            out_items.append({
                "id": iid,
                "filename": rec["filename"],
                "path": rec["path"],
                "product_id": pid,
                "sku": rec["sku"],
                "reason": rec["reason"],
                "matched_by": rec["matched_by"],
                "candidates": rec["candidates"],
                "duplicate": False,
                "width": rec["width"],
                "height": rec["height"],
            })

        if added:
            _resort(conn, album_id, affected)

        # 置脏 + 版本号，整批只做一次。
        #
        # 这里不调 _db.touch_images()：它会自己 bump_revision，而下面「建了产品
        # 也要动版本号」再 bump 一次，一次导入版本号就跳 2。用户看到 v3 → v5
        # 会以为中间漏了一次打包，回头去翻打包记录。
        #
        # 条件用 affected 而不是 added：只收到待认领的图时（affected 为空），
        # 打包产物一个字节都不会变，不该把整册标成「有未打包变更」。
        if affected:
            for pid in affected:
                conn.execute("UPDATE products SET dirty = 1 WHERE id = ?", (pid,))
            _db.bump_revision(conn, album_id)

    matched = sum(1 for i in out_items if i["product_id"] is not None)
    ambiguous = sum(1 for i in out_items if i["reason"] == "ambiguous")
    unmatched = len(out_items) - matched - ambiguous

    return {
        "items": out_items,
        "rejected": rejected,
        "added": added,
        "duplicates": dup,
        "rejected_count": len(rejected),
        "matched": matched,
        "ambiguous": ambiguous,
        "unmatched": unmatched,
        "created": created,
        "affected_products": sorted(affected),
        "album": _db.album_summary(conn, album_id),
        "stats": _db.image_stats(conn, album_id),
    }


def _resort(conn: sqlite3.Connection, album_id: int, product_ids: set[int]) -> None:
    """
    同一产品内按文件名自然序重排（01 02 10，而不是 01 02 1）。

    为什么不用「上传顺序」：浏览器给的文件顺序不保证，而用户取名时的
    01/02/03 本来就是他想要的排列。以文件名为准，导入一千张也不会乱。

    待认领的那一堆（product_id IS NULL）也要排，否则认领面板里的顺序随机。
    """
    targets: list[Optional[int]] = list(product_ids) + [None]
    for pid in targets:
        if pid is None:
            imgs = conn.execute(
                "SELECT id, filename FROM images"
                " WHERE album_id = ? AND product_id IS NULL",
                (album_id,),
            ).fetchall()
        else:
            imgs = conn.execute(
                "SELECT id, filename FROM images"
                " WHERE album_id = ? AND product_id = ?",
                (album_id, pid),
            ).fetchall()
        ordered = sorted(imgs, key=lambda r: (natural_key(r["filename"]), r["id"]))
        for i, r in enumerate(ordered):
            conn.execute("UPDATE images SET sort_order = ? WHERE id = ?", (i, r["id"]))
