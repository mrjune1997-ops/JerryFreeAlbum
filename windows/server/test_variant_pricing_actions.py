"""The two quote buttons are bulk entry operations, never a locked common price."""
import pytest
from fastapi import HTTPException

from server import catalogue_api as api, db


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH_DEFAULT', tmp_path / 'quote-buttons.db')
    conn = db.connect()
    with db.transaction(conn):
        aid = db.create_album(conn, '报价按钮验收', 'CNY', 10)
        pid = db.create_product(conn, aid, 'Y240', price_base_cents=3600, spec={'功率': '100W'})
        first = db.create_variant(conn, pid, 'H7', 4150)
        second = db.create_variant(conn, pid, 'H3', None, spec={'功率': '90W'})
        conn.execute('UPDATE products SET price_override_cents=5000,lump_price_cents=9000 WHERE id=?', (pid,))
        conn.execute('UPDATE product_variants SET price_override_cents=4900 WHERE id=?', (first,))
        sid = db.create_selection(conn, aid)
        db.add_selection_item(conn, sid, pid, first, qty=2, unit_price_cents=6000)
    yield conn, aid, pid, first, second, sid
    conn.close()


def apply(sample, mode, value=None):
    pid = sample[2]
    body = dict(mode=mode, expectedFingerprint=api.variant_pricing_preview(pid)['expectedFingerprint'])
    if value is not None: body['price_cents'] = value
    return api.variant_pricing_apply(pid, body)


def test_uniform_fills_every_variant_and_can_edit_one_afterwards(sample):
    conn, aid, pid, first, second, sid = sample
    params = [tuple(r) for r in conn.execute('SELECT * FROM product_param')]
    snapshots = [tuple(r) for r in conn.execute('SELECT * FROM selection_items')]
    preview = api.variant_pricing_preview(pid)
    assert preview['variantCount'] == 2 and preview['pricedCount'] == 1
    result = apply(sample, 'uniform', 5000)
    assert result['affected'] == 2
    assert [v['price_base_cents'] for v in result['product']['variants']] == [5000, 5000]
    assert [v['price_override_cents'] for v in result['product']['variants']] == [None, None]
    assert result['product']['price_base_cents'] is None
    assert result['product']['price_override_cents'] is None
    assert result['product']['lump_price_cents'] == 9000
    with db.transaction(conn): db.update_variant(conn, first, price_base_cents=5500)
    assert [v['price_base_cents'] for v in db.get_product(conn, pid)['variants']] == [5500, 5000]
    assert [tuple(r) for r in conn.execute('SELECT * FROM product_param')] == params
    assert [tuple(r) for r in conn.execute('SELECT * FROM selection_items')] == snapshots
    assert db.selection_detail(conn, sid)['total_cents'] == 12000


def test_individual_clears_every_variant_and_product_fallback_but_keeps_snapshots(sample):
    conn, aid, pid, first, second, sid = sample
    before = db.selection_detail(conn, sid)['total_cents']
    with db.transaction(conn): conn.execute("UPDATE products SET pricing_mode='lump_sum' WHERE id=?", (pid,))
    product = apply(sample, 'individual')['product']
    assert product['pricing_mode'] == 'per_variant'
    assert product['unpriced']
    assert all(v['price_base_cents'] is None and v['price_override_cents'] is None for v in product['variants'])
    assert product['price_base_cents'] is None and product['price_override_cents'] is None
    assert product['lump_price_cents'] == 9000
    assert db.selection_detail(conn, sid)['total_cents'] == before
    with db.transaction(conn): db.update_variant(conn, second, price_base_cents=4200)
    variants = db.get_product(conn, pid)['variants']
    assert variants[0]['price_base_cents'] is None and variants[1]['price_base_cents'] == 4200


@pytest.mark.parametrize('mutation', ['price', 'override', 'add-model', 'remove-model', 'mode'])
def test_stale_preview_cannot_clear_prices(sample, mutation):
    conn, aid, pid, first, second, sid = sample
    fingerprint = api.variant_pricing_preview(pid)['expectedFingerprint']
    with db.transaction(conn):
        if mutation == 'price': conn.execute('UPDATE product_variants SET price_base_cents=9876 WHERE id=?', (first,))
        if mutation == 'override': conn.execute('UPDATE products SET price_override_cents=9876 WHERE id=?', (pid,))
        if mutation == 'add-model': db.create_variant(conn, pid, 'H11', 9876)
        if mutation == 'remove-model': conn.execute('DELETE FROM product_variants WHERE id=?', (second,))
        if mutation == 'mode': conn.execute("UPDATE products SET pricing_mode='lump_sum' WHERE id=?", (pid,))
    before = list(conn.iterdump())
    with pytest.raises(HTTPException) as exc:
        api.variant_pricing_apply(pid, dict(mode='individual', expectedFingerprint=fingerprint))
    assert exc.value.status_code == 400
    assert list(conn.iterdump()) == before


@pytest.mark.parametrize('value', [None, -1, True, 1.5, '100', 9_007_199_254_740_992])
def test_uniform_rejects_invalid_price_without_writing(sample, value):
    before = list(sample[0].iterdump())
    with pytest.raises(HTTPException): apply(sample, 'uniform', value)
    assert list(sample[0].iterdump()) == before


def test_zero_price_and_no_variant_product(sample):
    conn, aid, pid, first, second, sid = sample
    assert all(v['price_base_cents'] == 0 for v in apply(sample, 'uniform', 0)['product']['variants'])
    with db.transaction(conn): simple = db.create_product(conn, aid, '无子型号', price_base_cents=123)
    other = (conn, aid, simple, None, None, None)
    assert apply(other, 'uniform', 4500)['product']['price_base_cents'] == 4500
    assert apply(other, 'individual')['product']['unpriced']
