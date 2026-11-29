"""Quotation currency conversion, using pinned BOC CNY-per-unit snapshots.

Amounts remain integer cents. Each editable amount retains its original currency
and value so repeated switches never accumulate rounding errors.
"""
from __future__ import annotations

import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .paths import data_root
from .price_engine import CODE_TO_CN, resolve_rate


def _error(code, message):
    from .db import MigrateError
    raise MigrateError(code, message)


def snapshot(order, currencies, *, manual_rate=None, target=None):
    try:
        snap = json.loads(order.get("fx_snapshot_json") or "{}")
        rates = dict(snap.get("rates") or {})
    except (ValueError, TypeError):
        snap, rates = {}, {}
    rates["CNY"] = "1"
    # Pull the same persisted snapshot used by the rate-table and price APIs.
    # Prefer its newest values for every conversion; retain an order's pinned
    # rate only when the latest file is absent or that currency has no quote.
    try:
        latest = json.loads((data_root() / "fx_latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        latest = {}
    if not isinstance(latest, dict):
        latest = {}
    rows = latest.get("rows")
    if not isinstance(rows, list):
        rows = []
    by_name = {r.get("name"): r for r in rows if isinstance(r, dict)}
    for code in sorted(set(currencies) - {"CNY"}):
        rate, field, _ = resolve_rate(by_name.get(CODE_TO_CN.get(code)))
        if rate and rate > 0:
            rates[code] = str(Decimal(str(rate)) / 100)
            snap.setdefault("sources", {})[code] = {
                "field": field, "at": latest.get("fetched_at", "")}
    if latest.get("fetched_at"):
        snap["rate_update_at"] = latest["fetched_at"]
    if manual_rate is not None:
        # User input is explicitly CNY per one target unit, never per 100.
        try:
            rate = Decimal(str(manual_rate))
            if not rate.is_finite() or rate <= 0 or target == "CNY":
                raise ValueError
        except (ValueError, InvalidOperation):
            _error("BAD_FX_RATE", "汇率必须为正数，填写 1 单位目标外币等于多少人民币")
        rates[target] = str(rate)
        snap.setdefault("sources", {})[target] = {"field": "manual", "at": datetime.now().astimezone().isoformat()}
    for code in set(currencies):
        try:
            val = Decimal(rates[code])
            if not val.is_finite() or val <= 0:
                raise ValueError
        except (KeyError, InvalidOperation, ValueError):
            _error("MISSING_FX_RATE", f"缺少 {code} 汇率。请先同步汇率牌价，或填写手动汇率；金额尚未修改。")
    snap["rates"] = rates
    return snap


def convert(cents, source, target, snap):
    if source == target:
        return int(cents)
    rates = snap["rates"]
    result = Decimal(int(cents)) * Decimal(str(rates[source])) / Decimal(str(rates[target]))
    return int(result.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def change_currency(conn, order, target, manual_rate=None):
    target = (target or "").strip().upper()
    if target != "CNY" and target not in CODE_TO_CN:
        _error("BAD_CURRENCY", "不支持的币种")
    current = order["currency"]
    if current == target and manual_rate is None:
        return
    items = [dict(r) for r in conn.execute("SELECT * FROM selection_items WHERE order_id=?", (order["id"],))]
    currencies = {current, target}
    currencies.update(it.get("source_currency") or current for it in items)
    currencies.update(it.get("source_reduction_currency") or current for it in items)
    currencies.update(order.get("source_" + key + "_currency") or current for key in ("discount", "freight"))
    snap = snapshot(order, currencies, manual_rate=manual_rate, target=target)
    # Resolve everything before issuing the first write (API also wraps a transaction).
    updates = []
    for it in items:
        source = it.get("source_currency") or current
        amount = it.get("source_unit_cents")
        if amount is None:
            amount = it["unit_price_cents"]
        reduction_source = it.get("source_reduction_currency") or current
        reduction = it.get("source_reduction_cents")
        if reduction is None:
            reduction = it.get("unit_reduction_cents") or 0
        price = convert(amount, source, target, snap)
        reduced = convert(reduction, reduction_source, target, snap)
        if reduced > price:
            _error("BAD_REDUCTION", "换算后的每件减免超过单价，请先调整减免")
        updates.append((price, source, amount, reduced, reduction_source, reduction, it["id"]))
    fields = {}
    for key in ("discount", "freight"):
        source = order.get("source_" + key + "_currency") or current
        amount = order.get("source_" + key + "_cents")
        if amount is None:
            amount = order[key + "_cents"]
        fields[key + "_cents"] = convert(amount, source, target, snap)
        fields["source_" + key + "_currency"] = source
        fields["source_" + key + "_cents"] = amount
    conn.executemany("UPDATE selection_items SET unit_price_cents=?,source_currency=?,source_unit_cents=?,unit_reduction_cents=?,source_reduction_currency=?,source_reduction_cents=? WHERE id=?", updates)
    fields.update(currency=target, fx_snapshot_json=json.dumps(snap, ensure_ascii=False))
    conn.execute("UPDATE selection_orders SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?", [*fields.values(), order["id"]])


def from_album(conn, order, cents, *, persist=False, source_album_id=None, source_currency=None):
    from .db import get_album
    # Product prices use the currency and rate context of their owning album,
    # even when they are added to a selection opened from another album.
    source = (source_currency or
              (get_album(conn, source_album_id).base_currency if source_album_id is not None
               else get_album(conn, order["album_id"]).base_currency))
    target = order["currency"]
    if cents is None or source == target:
        return cents
    snap = snapshot(order, {source, target})
    if persist:
        conn.execute("UPDATE selection_orders SET fx_snapshot_json=? WHERE id=?", (json.dumps(snap), order["id"]))
    return convert(cents, source, target, snap)
