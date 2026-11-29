"""
「这本画册还缺什么」—— 唯一实现。

为什么要有这一层
----------------
之前这套判断散在三处，而且三处结论不一样：

  1. 打包页的「价格完整性」读 ALBUM_UNPRICED（前端算的）
  2. 打包接口用 album_summary 的 unpriced_count（SQL 算的）
  3. 打包产物里的 missing_images 只有包生成完之后才知道

结果是用户点「一键打包」，要么按钮是灰的但说不清差哪几个产品，
要么包出来了才发现少了几张图。缺什么、缺在哪个产品上，
必须能一次说清，而且和打包校验用的是同一份数据。

与 pricing 的分工
-----------------
「缺价」的判定属于 pricing（价格只有一个实现），这里不重复写，
直接消费 pricing.attach 挂在产品上的 unpriced 字段。

四类缺口
--------
    UNPRICED           产品没有任何可用价格（型号与产品级都空）—— 提示项，不阻塞打包
    VARIANT_FALLBACK   产品级有价，部分型号未单独报价，将按录入价统一
    VARIANT_INQUIRY    部分型号无自身报价、也无产品级录入价可回落，将显示「询价」
    NO_IMAGE           产品一张图都没有
    NO_SPEC            产品没有任何参数（画册的卖点在参数表）
    BROKEN             库里有这张图，磁盘上没有文件 —— 打包会静默少图
    UNCLAIMED          图还没归到产品，不进包

前五类按产品逐条列出，UNCLAIMED 是画册级的计数（它没有归属产品）。
唯一构成「不能打包」的是 BROKEN：它会让包静默少图，发出去才发现。
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from . import db as _db
from . import images as _images


def _existing_files(album_id: int) -> set[str]:
    """
    一次 readdir 拿到本册图片目录里所有文件名。

    逐张 os.path.exists 也能做，但一本册近千张图就是近千次 stat；
    readdir 是一次系统调用，在机械盘上差一个数量级。
    """
    d = _images.album_dir(album_id)
    if not d.is_dir():
        return set()
    try:
        return {p.name for p in d.iterdir() if p.is_file()}
    except OSError:
        # 目录读不了（权限 / 盘掉线）时不要谎报「全部完好」：
        # 返回空集合会让所有图都被判成缺失，这比静默放过安全。
        return set()


def broken_images(conn: sqlite3.Connection, album_id: int) -> list[dict]:
    """
    库里有记录、磁盘上却没有大图文件的图片。

    只算已归属产品的图。待认领的图本来就不进包，它的文件丢了不会让包里
    出现空图位；把它算成阻塞项，会让一本内容齐全的画册因为一张没人要的
    散图永远打不了包。用户把那张图认领给产品之后，它自然会被算进来。
    """
    rows = conn.execute(
        "SELECT id, product_id, filename, stored FROM images"
        " WHERE album_id = ? AND product_id IS NOT NULL"
        " ORDER BY product_id, sort_order, id",
        (album_id,),
    ).fetchall()
    have = _existing_files(album_id)
    out = []
    for r in rows:
        if f"{r['stored']}_v.jpg" not in have:
            out.append({
                "id": int(r["id"]),
                "product_id": r["product_id"],
                "filename": r["filename"],
            })
    return out


def _variant_lacks(variants: list[dict]) -> list[str]:
    """哪些型号还没有任何价格（成本价与覆盖价都空）。"""
    return [v["code"] for v in variants
            if v.get("price_base_cents") is None
            and v.get("price_override_cents") is None]


def _has_spec(spec: Optional[dict]) -> bool:
    if not spec:
        return False
    for v in spec.values():
        if v is not None and str(v).strip() != "":
            return True
    return False


def _product_has_visible_spec(product: dict) -> bool:
    """
    产品在画册上到底能不能看到参数。

    产品级参数为空，但每个型号都有自己的参数时，客户翻到型号那一栏
    是能看到规格的 —— 这种不该报「没有参数」。反过来，产品级有参数
    而某个型号显式清空了，客户仍能在产品级看到，也不算缺。

    判定顺序：产品级有 → 有；否则看有没有任一型号解算出非空参数。
    """
    prod_spec = product.get("spec")
    if _has_spec(prod_spec):
        return True
    for v in product.get("variants") or []:
        if _has_spec(_db.effective_spec(prod_spec, v.get("spec"))):
            return True
    return False


def album_gaps(conn: sqlite3.Connection, album_id: int) -> dict:
    """
    整册的缺口清单。

    产品列表来自 db.list_prices（已带 final_cents / unpriced / variants），
    图片归属来自 image_map / variant_image_map。三个都是一次查询，不做 N+1。
    """
    products = _db.list_prices(conn, album_id)
    imap = _db.image_map(conn, album_id)
    vimap = _db.variant_image_map(conn, album_id)
    stats = _db.image_stats(conn, album_id)
    broken = broken_images(conn, album_id)

    gaps: list[dict] = []
    n_no_image = n_no_spec = n_unpriced = n_fallback = n_vinquiry = 0

    for p in products:
        pid = int(p["id"])
        name = p.get("name") or p.get("sku") or "未命名产品"
        imgs = imap.get(pid, [])
        variants = p.get("variants") or []
        # 型号图也算这个产品的图：客户在型号栏里能看到照片，
        # 报「一张图都没有」会让他去补一批其实已经有的图。
        n_variant_imgs = sum(len(vimap.get(int(v["id"]), [])) for v in variants)

        if p["unpriced"]:
            n_unpriced += 1
            lack = _variant_lacks(variants)
            if variants:
                detail = (f"{len(lack)} 个型号没报价：" + "、".join(lack[:6])
                          + ("…" if len(lack) > 6 else ""))
            else:
                detail = "没有录入价"
            gaps.append({
                "type": "UNPRICED", "product_id": pid, "sku": p.get("sku") or "",
                "name": name, "detail": detail,
                "variant_codes": lack,
            })
        elif variants:
            fallback = _variant_lacks(variants)
            if fallback:
                # 缺价型号的最终表现取决于**产品级有没有录入价**，
                # 这两种情况的文案必须分开 —— 混成一句会直接误导谈价：
                #
                #   产品级有价 → 缺价型号回落到那个价，客户看到的是具体金额
                #   产品级没价 → 缺价型号没有可回落的东西，客户看到「询价」
                #
                # 早期这里不分情况一律写「将按录入价统一」。在第二种情况下
                # 这句话是假的：用户会以为 H4 和 H1 同价，实际报出去是询价，
                # 客户看到的版面和他以为的完全不一样。
                has_product_price = (
                    p.get("price_base_cents") is not None
                    or p.get("price_override_cents") is not None
                )
                codes = "、".join(fallback[:6]) + ("…" if len(fallback) > 6 else "")
                if has_product_price:
                    n_fallback += 1
                    gaps.append({
                        "type": "VARIANT_FALLBACK", "product_id": pid,
                        "sku": p.get("sku") or "", "name": name,
                        "detail": (f"{len(fallback)} 个型号未单独报价，"
                                   f"将按录入价统一：{codes}"),
                        "variant_codes": fallback,
                    })
                else:
                    # 没有录入价可回落：这几个型号出包后就是「询价」。
                    # 计数并进 n_unpriced 的语义域（都是「缺价」），
                    # 但不计入 UNPRICED 的「整品询价」数 —— 产品整体仍有价。
                    n_vinquiry += 1
                    gaps.append({
                        "type": "VARIANT_INQUIRY", "product_id": pid,
                        "sku": p.get("sku") or "", "name": name,
                        "detail": (f"{len(fallback)} 个型号既没单独报价、"
                                   f"也没有录入价可回落，将显示「询价」：{codes}"),
                        "variant_codes": fallback,
                    })

        if not imgs and n_variant_imgs == 0:
            n_no_image += 1
            gaps.append({
                "type": "NO_IMAGE", "product_id": pid, "sku": p.get("sku") or "",
                "name": name, "detail": "一张图都没有，不会出现在分享包里",
            })

        if not _product_has_visible_spec(p):
            n_no_spec += 1
            gaps.append({
                "type": "NO_SPEC", "product_id": pid, "sku": p.get("sku") or "",
                "name": name, "detail": "没有参数，客户看不到规格",
            })

    for b in broken:
        gaps.append({
            "type": "BROKEN", "product_id": b["product_id"], "sku": "",
            "name": b["filename"], "detail": "图片文件已丢失，打包时会少这张图",
            "image_id": b["id"],
        })

    unclaimed = int(stats["unclaimed"])
    summary = {
        "products": len(products),
        # 图片总数（含型号图与待认领）：打包页要显示「包里有多少张图」，
        # 之前前端没有可靠来源，只能空着或编一个数。
        "images": int(stats["total"]),
        "unpriced": n_unpriced,
        "no_image": n_no_image,
        "no_spec": n_no_spec,
        "broken": len(broken),
        "unclaimed": unclaimed,
        "gap_total": len(gaps),
        # 型号回落统一价的产品数。与 unpriced 分开：这类产品客户看得到价，
        # 只是价不是逐型号谈的。
        "variant_fallback": n_fallback,
        # 型号既无自身报价、也无产品级录入价可回落的产品数 —— 这些型号
        # 出包后显示「询价」。与 variant_fallback 分开统计：两者对客户的
        # 含义完全相反（一个是有金额、一个是无金额），界面提示也不该一样。
        "variant_inquiry": n_vinquiry,
    }
    # 「能不能打包」的唯一硬阻塞是「图文件在磁盘上丢了」。
    #
    # 缺价（unpriced）在 1.3.0 降级为提示：缺价产品照常进包并渲染成
    # 「询价」，这正是 B2B 询盘的常态。若这里仍拿它当阻塞，
    # 就会和 fx_api._run_precheck 的判定分叉 —— 打包页说能打、
    # 真正打包却被拦，用户没法自证哪一边是对的。
    #
    # 缺参数、缺图片属于内容质量：拦下来会让老画册永远打不了包。
    summary["can_pack"] = (len(broken) == 0)
    summary["blockers"] = len(broken)
    # 需要用户留意的非阻塞项，单独计数供界面显示「N 项待补」。
    # 与 blockers 分开，否则前端会拿它去禁用打包按钮。
    summary["notices"] = n_unpriced + n_no_image + n_no_spec + n_vinquiry

    return {
        "summary": summary,
        "gaps": gaps,
        "unclaimed": [
            {"id": i["id"], "filename": i["filename"]}
            for i in _db.list_images(conn, album_id, unclaimed=True)
        ],
    }
