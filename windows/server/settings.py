"""
应用级设置 —— 键值表 + 白名单校验。

为什么要一张表而不是 config.json
--------------------------------
设置要能在运行中改、改完立刻生效，且必须跟着数据库一起备份/迁移。
散在磁盘上的 json 会与库脱节：用户把 data 目录整体拷走时，
album.db 走了、config.json 没走，设置就悄悄退回默认值。

为什么用白名单
--------------
这里存的是「会直接影响产物字节」的参数（缩略图尺寸、JPEG 质量）。
不校验的话，一个 9999 的缩略图边长会把每张图放大十倍，
而界面上看不出任何异常 —— 直到用户发现分享包变成 500 MB。
所以每个键都带类型、范围和默认值，写入前逐个 clamp。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

#: 键 → (类型, 最小, 最大, 默认)
#: 类型只有 int / bool 两种：这些都是像素与开关，没有浮点需求。
SPEC: dict[str, tuple[type, Any, Any, Any]] = {
    # 大图（分享包查看器 + 详情页）长边上限与 JPEG 质量
    "view_max":     (int,  600, 3000, 1400),
    "view_quality": (int,   50,   95,   82),
    # 缩略图（列表与网格）长边上限与 JPEG 质量
    "thumb_max":    (int,  120, 600,   420),
    "thumb_quality": (int,  50,   95,   76),
    # 单张原图体积上限（MB）。超过直接拒绝，不尝试解码
    "max_mb":       (int,    5,  100,   40),
    # 拍照识图。目前**没有实现**，默认关闭 —— 打开也不会有任何效果，
    # 但留着这个键是为了让界面能如实显示「不可用」，而不是假装已加载。
    "match_enabled": (bool, False, True, False),
    # 匹配用的相似度阈值（百分比）。未实现，先存着。
    "match_threshold": (int, 50, 95, 72),
}


def _coerce(key: str, raw: Any) -> Any:
    """把任意输入收敛到该键的合法取值。越界就夹到边界，而不是报错。

    为什么夹而不拒：这是本地单机工具，用户手输一个 5000 的缩略图边长
    时，最合理的行为是「按最大值处理」并让界面回显真实值，
    而不是弹一个错误框让他猜合法区间。
    """
    kind, lo, hi, default = SPEC[key]
    if kind is bool:
        if isinstance(raw, str):
            return raw.strip().lower() in ("1", "true", "yes", "on")
        return bool(raw)
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def defaults() -> dict[str, Any]:
    return {k: v[3] for k, v in SPEC.items()}


def get_all(conn: sqlite3.Connection) -> dict[str, Any]:
    """
    读全部设置。缺的键用默认值补上。

    不缓存到模块级变量：设置可能在另一个进程（手机端同步服务）里被改，
    而本进程的缓存不会失效。读一次是一行 SQL，代价可以忽略。
    """
    out = defaults()
    try:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
    except sqlite3.Error:
        return out
    for r in rows:
        k = r["key"]
        if k in SPEC:
            out[k] = _coerce(k, r["value"])
    return out


def put(conn: sqlite3.Connection, updates: dict[str, Any]) -> dict[str, Any]:
    """
    写入若干设置，返回写入后的全量值。

    未知键直接忽略而不是报错：前端版本比后端新时（用户回退到旧版 EXE），
    多出来的键不该让整个保存失败。
    """
    for k, raw in updates.items():
        if k not in SPEC:
            continue
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (k, json.dumps(_coerce(k, raw))),
        )
    return get_all(conn)


def image_params(conn: Optional[sqlite3.Connection] = None) -> dict[str, Any]:
    """
    给 images.save() 用的当前参数。

    每次都重新读库（而不是在 import 时读一次）：用户在设置页改完
    缩略图尺寸后，下一张上传的图就该用新值，不该要求重启。
    """
    if conn is not None:
        return get_all(conn)
    from . import db as _db
    try:
        c = _db.connect()
        try:
            return get_all(c)
        finally:
            c.close()
    except Exception:
        return defaults()
