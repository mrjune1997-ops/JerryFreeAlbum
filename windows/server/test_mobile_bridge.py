"""Authenticated modern mobile adapters and reliable one-device pairing."""
import json
import pytest
from server import db, mobile_api, mobile_bridge, selection_api

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH_DEFAULT', tmp_path/'mobile.db')
    mobile_api._pair_sessions.clear()
    conn=db.connect()
    with db.transaction(conn):
        aid=db.create_album(conn,'Mobile','CNY',0)
        pid=db.create_product(conn,aid,'MOBILE',price_base_cents=12345)
        sid=db.create_selection(conn,aid,'PI')
        item=db.add_selection_item(conn,sid,pid,qty=7,discount_percent=12.5)
    conn.close()
    opened=mobile_api.session_open()
    body={'token':opened['pair_token'],'device_id':'install-stable','device_name':'Android'}
    paired=mobile_api.pair(body)
    return {'header':'Bearer '+paired['device_token'],'body':body,'paired':paired,'sid':sid,'aid':aid}

def test_lost_response_retry_is_same_device_only(env):
    assert mobile_api.pair(env['body'])==env['paired']
    rejected=mobile_api.pair({**env['body'],'device_id':'different-install'})
    assert rejected.status_code==401
    conn=db.connect(); assert conn.execute('SELECT COUNT(*) FROM mobile_devices').fetchone()[0]==1; conn.close()

def test_retry_cannot_restore_revoked_access(env):
    conn=db.connect();conn.execute('DELETE FROM mobile_devices');conn.commit();conn.close()
    assert mobile_api.pair(env['body']).status_code==401

def test_bridge_auth_and_self_rename(env):
    assert mobile_bridge.capabilities(None).status_code==401
    assert mobile_bridge.catalogue(env['aid'],None).status_code==401
    assert mobile_bridge.selection_pdf(env['sid'],None).status_code==401
    assert mobile_bridge.rename_device({'name':'x'},None).status_code==401
    assert mobile_bridge.capabilities(env['header'])['catalogue_v2']
    assert mobile_bridge.rename_device({'name':'  Sales phone  '},env['header'])['name']=='Sales phone'
    assert mobile_bridge.rename_device({'name':' '},env['header']).status_code==400

def test_pi_edit_reuses_desktop_totals(env):
    body=selection_api.SelectionUpdateIn(order_no='PI-SYNC-111',freight_cents=1000,tax_percent=5)
    assert mobile_bridge.selection_update(env['sid'],body,None).status_code==401
    detail=mobile_bridge.selection_update(env['sid'],body,env['header'])
    assert detail['order']['order_no']=='PI-SYNC-111'
    assert detail['items'][0]['effective_unit_cents']==10802
    assert detail['items'][0]['subtotal_cents']==10802*7
    assert detail['totals']['freight_cents']==1000

def test_mobile_uses_desktop_tier_and_direct_amount_discount(env):
    conn=db.connect()
    with db.transaction(conn):
        pid=db.create_product(conn,env['aid'],'TIER')
        vid=db.create_variant(conn,pid,'H7',price_base_cents=15000,price_tiers=[
            {'min_qty':1,'max_qty':500,'price_cents':12000},
            {'min_qty':501,'max_qty':None,'price_cents':10000}])
    conn.close()
    detail=mobile_bridge.item_add(env['sid'],selection_api.SelectionItemIn(product_id=pid,variant_id=vid,qty=501),env['header'])
    line=next(x for x in detail['items'] if x['product_id']==pid)
    assert line['unit_price_cents']==10000
    detail=mobile_bridge.item_update(line['id'],selection_api.SelectionItemPatchIn(unit_reduction_cents=1234),env['header'])
    line=next(x for x in detail['items'] if x['product_id']==pid)
    assert line['effective_unit_cents']==8766
    assert line['subtotal_cents']==8766*501

def test_catalogue_keeps_hidden_price_switch(env,tmp_path):
    from server import catalogue_transfer
    import zipfile
    conn=db.connect()
    conn.execute('UPDATE albums SET show_price=0 WHERE id=?',(env['aid'],));conn.commit()
    result=catalogue_transfer.export_catalogue(conn,env['aid'],tmp_path/'out')
    conn.close()
    with zipfile.ZipFile(result['path']) as archive:
        assert json.loads(archive.read('manifest.json'))['album']['show_price'] is False
