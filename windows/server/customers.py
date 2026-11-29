"""Customer files and paginated PI history. Historical snapshots stay immutable."""
from __future__ import annotations

from datetime import date

from . import db, selection_money

INFO_FIELDS = ("company", "address", "phone", "email", "trade_terms", "payment_terms", "bank_info")
FIELDS = ("name", "company", "contact", "address", "phone", "email", "country", "language",
          "trade_terms", "payment_terms", "bank_info", "note", "status")


def get(conn, customer_id):
    row = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    if row is None:
        raise db.MigrateError("NO_CUSTOMER", "客户档案不存在")
    return dict(row)


def save(conn, values, customer_id=None):
    values = {k: v.strip() for k, v in values.items() if k in FIELDS and v is not None}
    if customer_id is not None:
        get(conn, customer_id)
    if (customer_id is None or "name" in values) and not values.get("name"):
        raise db.MigrateError("CUSTOMER_NAME_REQUIRED", "请填写客户名称")
    if values.get("status", "active") not in ("active", "archived"):
        raise db.MigrateError("BAD_CUSTOMER_STATUS", "客户状态无效")
    if values.get("language", "zh-Hans") not in ("zh-Hans", "en", "ru", "es", "pt", "ar"):
        raise db.MigrateError("BAD_LANGUAGE", "不支持的语种")
    values["updated_at"] = db._ts()
    if customer_id is None:
        values["created_at"] = values["updated_at"]
        fields = list(values)
        customer_id = conn.execute("INSERT INTO customers (" + ",".join(fields) + ") VALUES (" + ",".join("?" for _ in fields) + ")", list(values.values())).lastrowid
    else:
        conn.execute("UPDATE customers SET " + ",".join(k + "=?" for k in values) + " WHERE id=?", [*values.values(), customer_id])
    return get(conn, customer_id)


def _like(query):
    return "%" + query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def listing(conn, query="", status="active", limit=30, offset=0):
    where, args = ["1=1"], []
    if status != "all":
        where.append("c.status=?"); args.append(status)
    if query.strip():
        where.append("(" + " OR ".join(f"c.{k} LIKE ? ESCAPE '\\'" for k in ("name", "company", "contact", "phone", "email", "country")) + ")")
        args.extend([_like(query)] * 6)
    clause = " AND ".join(where)
    count = conn.execute("SELECT COUNT(*) FROM customers c WHERE " + clause, args).fetchone()[0]
    rows = conn.execute("SELECT c.*, (SELECT COUNT(*) FROM selection_orders o WHERE o.customer_id=c.id) AS order_count, "
                        "(SELECT MAX(COALESCE(NULLIF(o.order_date,''),substr(o.created_at,1,10))) FROM selection_orders o WHERE o.customer_id=c.id) AS last_order_date "
                        "FROM customers c WHERE " + clause + " ORDER BY COALESCE(last_order_date,c.updated_at) DESC,c.id DESC LIMIT ? OFFSET ?", [*args, limit, offset]).fetchall()
    return {"ok": True, "customers": [dict(r) for r in rows], "total": count, "limit": limit, "offset": offset}


def _filters(customer_id, query="", from_date="", to_date="", currency="", album_id=None):
    where, args = ["o.customer_id IS NULL" if customer_id is None else "o.customer_id=?"], []
    if customer_id is not None:
        args.append(customer_id)
    if query.strip():
        where.append("(o.order_no LIKE ? ESCAPE '\\' OR o.title LIKE ? ESCAPE '\\' OR o.customer LIKE ? ESCAPE '\\' OR a.name LIKE ? ESCAPE '\\' OR ('S'||printf('%04d',o.id)) LIKE ? ESCAPE '\\')")
        args.extend([_like(query)] * 5)
    for value, op in ((from_date, ">="), (to_date, "<=")):
        if value:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise db.MigrateError("BAD_DATE", "日期格式应为 YYYY-MM-DD") from exc
            where.append("COALESCE(NULLIF(o.order_date,''),substr(o.created_at,1,10))" + op + "?")
            args.append(value)
    if from_date and to_date and from_date > to_date:
        raise db.MigrateError("BAD_DATE_RANGE", "起始日期不能晚于截止日期")
    if currency:
        where.append("o.currency=?"); args.append(currency.upper())
    if album_id is not None:
        where.append("o.album_id=?"); args.append(album_id)
    return " AND ".join(where), args


def _order_rows(conn, where, args, limit=None, offset=0):
    sql = f"""SELECT o.*, a.name AS album_name, a.base_currency AS album_currency, COUNT(i.id) AS item_count,
        COALESCE(SUM({selection_money.LINE_GROSS_SQL}),0) AS gross_cents,
        COALESCE(SUM({selection_money.LINE_SUBTOTAL_SQL}),0) AS subtotal_cents,
        COALESCE(SUM(i.qty),0) AS qty_total
        FROM selection_orders o JOIN albums a ON a.id=o.album_id
        LEFT JOIN selection_items i ON i.order_id=o.id WHERE {where}
        GROUP BY o.id ORDER BY COALESCE(NULLIF(o.order_date,''),substr(o.created_at,1,10)) DESC,o.id DESC"""
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"; args = [*args, limit, offset]
    result = []
    for raw in conn.execute(sql, args):
        row = dict(raw)
        inst = db._installments_of(row)
        total = selection_money.totals_from_sums(row.pop("gross_cents"), row.pop("subtotal_cents"), row["qty_total"],
            discount_cents=row["discount_cents"], freight_cents=row["freight_cents"], tax_percent=row["tax_percent"],
            tax_included=bool(row["tax_included"]), deposit_percent=row["deposit_percent"],
            installment_percents=[x["percent"] for x in inst], installment_labels=[x["label"] for x in inst])
        row.update(total_cents=total["total_cents"], no=row["order_no"] or db.selection_no(row["id"]),
                   order_date=row["order_date"] or row["created_at"][:10])
        row["currency"] = row.get("currency") or row.pop("album_currency")
        row.pop("album_currency", None)
        result.append(row)
    return result


def orders(conn, customer_id, *, query="", from_date="", to_date="", currency="", album_id=None, limit=25, offset=0):
    if customer_id is not None:
        get(conn, customer_id)
    where, args = _filters(customer_id, query, from_date, to_date, currency, album_id)
    count = conn.execute("SELECT COUNT(*) FROM selection_orders o JOIN albums a ON a.id=o.album_id WHERE " + where, args).fetchone()[0]
    return {"ok": True, "orders": _order_rows(conn, where, args, limit, offset), "total": count, "limit": limit, "offset": offset}


def detail(conn, customer_id):
    customer = get(conn, customer_id)
    where, args = _filters(customer_id)
    rows = _order_rows(conn, where, args)
    by_currency = {}
    for order in rows:
        group = by_currency.setdefault(order["currency"], {"currency": order["currency"], "total_cents": 0, "order_count": 0})
        group["total_cents"] += order["total_cents"]; group["order_count"] += 1
    return {"ok": True, "customer": customer, "summary": {"order_count": len(rows),
            "last_order_date": rows[0]["order_date"] if rows else None, "currencies": list(by_currency.values())}}


def attach(conn, selection_id, customer_id, use_master=False):
    db.get_selection_row(conn, selection_id)
    if customer_id is not None:
        customer = get(conn, customer_id)
        if use_master:
            if customer["status"] != "active":
                raise db.MigrateError("CUSTOMER_ARCHIVED", "请先恢复该客户档案，再创建或填入新订单")
            db.update_selection(conn, selection_id, customer=customer["name"],
                                customer_info={k: customer[k] for k in INFO_FIELDS}, language=customer["language"])
    conn.execute("UPDATE selection_orders SET customer_id=?,updated_at=? WHERE id=?", (customer_id, db._ts(), selection_id))


def create_order(conn, customer_id, album_id, title=""):
    customer = get(conn, customer_id)
    if customer["status"] != "active":
        raise db.MigrateError("CUSTOMER_ARCHIVED", "请先恢复客户档案")
    sid = db.create_selection(conn, album_id, title=title, customer=customer["name"])
    attach(conn, sid, customer_id, use_master=True)
    return db.selection_detail(conn, sid)


def link_orders(conn, customer_id, order_ids):
    get(conn, customer_id)
    for sid in dict.fromkeys(order_ids):
        row = db.get_selection_row(conn, sid)
        if row["customer_id"] not in (None, customer_id):
            raise db.MigrateError("ORDER_CUSTOMER_CONFLICT", "有订单已属于其他客户；请先在该订单中解除关联")
        attach(conn, sid, customer_id)  # Association only: no historical snapshot rewrite.


def copy_order(conn, selection_id):
    row = db.get_selection_row(conn, selection_id)
    if row["customer_id"] is not None and get(conn, row["customer_id"])["status"] != "active":
        raise db.MigrateError("CUSTOMER_ARCHIVED", "请先恢复客户档案再复制开新单")
    db.get_album(conn, row["album_id"])
    source_no = row["order_no"] or db.selection_no(selection_id)
    row.pop("id")
    row.update(order_no="", order_date=date.today().isoformat(), source_order_no=source_no,
               title=(row["title"][:110] + " · 副本").strip(), created_at=db._ts(), updated_at=db._ts())
    fields = list(row)
    new_id = conn.execute("INSERT INTO selection_orders (" + ",".join(fields) + ") VALUES (" + ",".join("?" for _ in fields) + ")", list(row.values())).lastrowid
    for source in conn.execute("SELECT * FROM selection_items WHERE order_id=? ORDER BY sort_order,id", (selection_id,)).fetchall():
        item = dict(source); item.pop("id"); item["order_id"] = new_id
        item["created_at"] = db._ts()
        conn.execute("INSERT INTO selection_items (" + ",".join(item) + ") VALUES (" + ",".join("?" for _ in item) + ")", list(item.values()))
    return db.selection_detail(conn, new_id)
