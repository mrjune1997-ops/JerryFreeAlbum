"""Local customer-management routes; no mobile/network service exposure."""
from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from . import customers as C
from . import db

router = APIRouter()


class CustomerFields(BaseModel):
    name: str | None = Field(None, max_length=120)
    company: str | None = Field(None, max_length=300)
    contact: str | None = Field(None, max_length=120)
    address: str | None = Field(None, max_length=2000)
    phone: str | None = Field(None, max_length=120)
    email: str | None = Field(None, max_length=300)
    country: str | None = Field(None, max_length=120)
    language: str | None = Field(None, max_length=12)
    trade_terms: str | None = Field(None, max_length=2000)
    payment_terms: str | None = Field(None, max_length=2000)
    bank_info: str | None = Field(None, max_length=2000)
    note: str | None = Field(None, max_length=2000)
    status: str | None = Field(None, max_length=20)


class NewOrder(BaseModel):
    album_id: int = Field(..., ge=1)
    title: str = Field("", max_length=120)


class LinkOrders(BaseModel):
    order_ids: list[int] = Field(..., min_length=1, max_length=100)


class Attachment(BaseModel):
    customer_id: int | None = Field(None, ge=1)
    use_master: bool = False


def _run(action, write=False):
    conn = db.connect()
    try:
        if write:
            with db.transaction(conn):
                return action(conn)
        return action(conn)
    finally:
        conn.close()


@router.get("/api/customers")
def customer_list(q: str = Query("", max_length=200), status: str = Query("active", pattern="^(active|archived|all)$"),
                  limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0)):
    return _run(lambda conn: C.listing(conn, q, status, limit, offset))


@router.post("/api/customers")
def customer_create(body: CustomerFields):
    return _run(lambda conn: {"ok": True, "customer": C.save(conn, body.model_dump(exclude_none=True))}, True)


@router.get("/api/customer-unlinked-orders")
def unlinked_orders(q: str = Query("", max_length=200), limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0)):
    return _run(lambda conn: C.orders(conn, None, query=q, limit=limit, offset=offset))


@router.get("/api/customers/{customer_id}")
def customer_get(customer_id: int):
    return _run(lambda conn: C.detail(conn, customer_id))


@router.patch("/api/customers/{customer_id}")
def customer_update(customer_id: int, body: CustomerFields):
    return _run(lambda conn: {"ok": True, "customer": C.save(conn, body.model_dump(exclude_none=True), customer_id)}, True)


@router.get("/api/customers/{customer_id}/orders")
def customer_orders(customer_id: int, q: str = Query("", max_length=200), from_date: str = "", to_date: str = "", currency: str = "", album_id: int | None = None,
                    limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0)):
    return _run(lambda conn: C.orders(conn, customer_id, query=q, from_date=from_date, to_date=to_date, currency=currency, album_id=album_id, limit=limit, offset=offset))


@router.post("/api/customers/{customer_id}/orders")
def new_order(customer_id: int, body: NewOrder):
    return _run(lambda conn: {"ok": True, **C.create_order(conn, customer_id, body.album_id, body.title)}, True)


@router.post("/api/customers/{customer_id}/link-orders")
def link_orders(customer_id: int, body: LinkOrders):
    def action(conn):
        C.link_orders(conn, customer_id, body.order_ids)
        return {"ok": True, "linked": len(set(body.order_ids))}
    return _run(action, True)


@router.post("/api/selections/{selection_id}/customer")
def attach(selection_id: int, body: Attachment):
    def action(conn):
        C.attach(conn, selection_id, body.customer_id, body.use_master)
        return {"ok": True, **db.selection_detail(conn, selection_id)}
    return _run(action, True)


@router.post("/api/selections/{selection_id}/copy")
def copy_order(selection_id: int):
    return _run(lambda conn: {"ok": True, **C.copy_order(conn, selection_id)}, True)
