"""Feedback regression: album price policy, per-row tiers and PI snapshots."""
import asyncio
import base64
import io
import json
from pathlib import Path

import pytest
from PIL import Image
from starlette.datastructures import UploadFile
from starlette.requests import Request

from server import db, card, quote, sheet, selection_api, selection_fx, profile_api
from server import catalogue_transfer, catalogue_api, mobile_api, customers, paths, album_archive


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH_DEFAULT', tmp_path/'test.db')
    monkeypatch.setattr(paths, '_cached_data_root', tmp_path)
    monkeypatch.setattr(quote, 'SELECTIONS_DIR', tmp_path/'out')
    conn=db.connect()
    with db.transaction(conn):
        aid=db.create_album(conn,'Feedback','CNY',0)
        pid=db.create_product(conn,aid,'P1',name='Product')
        tiers=[{'min_qty':1,'max_qty':500,'price_cents':10000},
               {'min_qty':501,'max_qty':1000,'price_cents':9000},
               {'min_qty':1001,'max_qty':None,'price_cents':8000}]
        vid=db.create_variant(conn,pid,'H7',price_base_cents=12000,price_tiers=tiers)
        profile=db.create_profile(conn,company='Seller',name='Sales')
        sid=db.create_selection(conn,aid,'PI')
    yield {'conn':conn,'aid':aid,'pid':pid,'vid':vid,'sid':sid,'tiers':tiers,'profile':profile,'dir':tmp_path}
    conn.close()


def item(env,qty=1):
    with db.transaction(env['conn']):
        result=db.add_selection_item(env['conn'],env['sid'],env['pid'],env['vid'],qty=qty)
    return result['item_id']


@pytest.mark.parametrize('qty,price',[(1,10000),(500,10000),(501,9000),(1000,9000),(1001,8000),(10000,8000)])
def test_tier_edges(env,qty,price):
    item(env,qty)
    line=db.selection_detail(env['conn'],env['sid'])['items'][0]
    assert line['unit_price_cents']==price
    assert line['subtotal_cents']==price*qty


def test_merge_and_explicit_quantity_reprice(env):
    iid=item(env,500)
    item(env,1)
    data=db.selection_detail(env['conn'],env['sid'])
    assert len(data['items'])==1
    assert (data['items'][0]['qty'],data['items'][0]['unit_price_cents'])==(501,9000)
    with db.transaction(env['conn']):db.update_selection_item(env['conn'],iid,qty=1001)
    assert db.selection_detail(env['conn'],env['sid'])['items'][0]['unit_price_cents']==8000


def test_each_pi_row_is_independent_and_catalogue_edits_keep_snapshot(env):
    iid=item(env,400)
    with db.transaction(env['conn']):
        other=db.create_selection(env['conn'],env['aid'],'Other')
        db.add_selection_item(env['conn'],other,env['pid'],env['vid'],qty=400)
        db.update_variant(env['conn'],env['vid'],price_tiers=[{'min_qty':1,'max_qty':None,'price_cents':7000}])
    for sid in (env['sid'],other):assert db.selection_detail(env['conn'],sid)['items'][0]['unit_price_cents']==10000
    with db.transaction(env['conn']):db.update_selection_item(env['conn'],iid,qty=401)
    assert db.selection_detail(env['conn'],env['sid'])['items'][0]['unit_price_cents']==7000


def test_manual_unit_price_survives_quantity_edits(env):
    with db.transaction(env['conn']):
        iid=db.add_selection_item(env['conn'],env['sid'],env['pid'],env['vid'],qty=400,unit_price_cents=1234)['item_id']
        db.update_selection_item(env['conn'],iid,qty=1001)
    assert db.selection_detail(env['conn'],env['sid'])['items'][0]['unit_price_cents']==1234


@pytest.mark.parametrize('value',[
    [{'min_qty':1.5,'max_qty':5,'price_cents':100}],
    [{'min_qty':True,'max_qty':5,'price_cents':100}],
    [{'min_qty':1,'max_qty':5,'price_cents':1.5}],
    [{'min_qty':1,'max_qty':500,'price_cents':100},{'min_qty':500,'max_qty':1000,'price_cents':90}],
    [{'min_qty':1,'max_qty':None,'price_cents':100},{'min_qty':3000000000,'max_qty':None,'price_cents':90}],
    [{'min_qty':1,'max_qty':0,'price_cents':100}],
    [{'min_qty':1,'max_qty':5,'price_cents':-1}],
])
def test_bad_tiers_rejected(env,value):
    with pytest.raises(db.MigrateError,match='阶梯价|第'):
        with db.transaction(env['conn']):db.update_variant(env['conn'],env['vid'],price_tiers=value)
    assert db.get_product(env['conn'],env['pid'])['variants'][0]['price_tiers']==env['tiers']


def test_gap_uses_normal_price(env):
    with db.transaction(env['conn']):db.update_variant(env['conn'],env['vid'],price_tiers=[{'min_qty':10,'max_qty':20,'price_cents':9000}])
    item(env,9)
    assert db.selection_detail(env['conn'],env['sid'])['items'][0]['unit_price_cents']==12000


def test_per_unit_reduction_mutual_exclusion_and_sql_totals(env):
    iid=item(env,10)
    with db.transaction(env['conn']):db.update_selection_item(env['conn'],iid,unit_reduction_cents=500)
    data=db.selection_detail(env['conn'],env['sid'])
    assert data['items'][0]['effective_unit_cents']==9500
    assert data['totals']['total_cents']==95000
    assert db.list_selections(env['conn'],env['aid'])[0]['total_cents']==95000
    with db.transaction(env['conn']):db.update_selection_item(env['conn'],iid,discount_percent=10)
    line=db.selection_detail(env['conn'],env['sid'])['items'][0]
    assert line['unit_reduction_cents']==0 and line['subtotal_cents']==90000
    with db.transaction(env['conn']):db.update_selection_item(env['conn'],iid,unit_reduction_cents=1000)
    assert db.selection_detail(env['conn'],env['sid'])['items'][0]['discount_percent']==0
    with pytest.raises(db.MigrateError):db.update_selection_item(env['conn'],iid,discount_percent=5,unit_reduction_cents=100)


def test_quantity_lowering_tier_rejects_excess_reduction_atomically(env):
    iid=item(env,500)
    with db.transaction(env['conn']):db.update_selection_item(env['conn'],iid,unit_reduction_cents=9500)
    with pytest.raises(db.MigrateError):
        with db.transaction(env['conn']):db.update_selection_item(env['conn'],iid,qty=501)
    line=db.selection_detail(env['conn'],env['sid'])['items'][0]
    assert line['qty']==500 and line['unit_price_cents']==10000
    with pytest.raises(db.MigrateError):db.update_selection_item(env['conn'],iid,unit_price_cents=100,unit_reduction_cents=200)


def test_reduction_currency_roundtrip_and_copy(env):
    iid=item(env,10)
    with db.transaction(env['conn']):
        db.update_selection_item(env['conn'],iid,unit_reduction_cents=501)
        db.update_selection(env['conn'],env['sid'],currency='USD',fx_rate=7.1234)
    converted=db.selection_detail(env['conn'],env['sid'])['items'][0]
    assert converted['unit_reduction_cents']==selection_fx.convert(501,'CNY','USD',{'rates':{'CNY':'1','USD':'7.1234'}})
    with db.transaction(env['conn']):db.update_selection(env['conn'],env['sid'],currency='CNY')
    assert db.selection_detail(env['conn'],env['sid'])['items'][0]['unit_reduction_cents']==501


def test_price_disabled_blocks_writes_preserves_pi(env):
    iid=item(env,10)
    conn=env['conn']
    with db.transaction(conn):db.set_album_show_price(conn,env['aid'],False)
    actions=[lambda:db.update_variant(conn,env['vid'],price_base_cents=1),
             lambda:db.update_variant(conn,env['vid'],price_tiers=[]),
             lambda:db.update_product_prices(conn,env['pid'],price_base_cents=1),
             lambda:db.update_album(conn,env['aid'],rule_percent=1),
             lambda:db.update_product_pricing(conn,env['pid'],{'pricing_mode':'lump_sum'})]
    for action in actions:
        with pytest.raises(db.MigrateError) as exc:
            with db.transaction(conn):action()
        assert exc.value.code=='PRICE_DISABLED'
    with db.transaction(conn):db.update_selection_item(conn,iid,unit_reduction_cents=500)
    assert db.selection_detail(conn,env['sid'])['totals']['total_cents']==95000
    source=quote.render_detail(db.selection_detail(conn,env['sid']),{})
    assert '950.00' in source
    payload=card._product_payload(conn,env['pid'])
    assert payload['final_cents'] is None and payload['show_price'] is False
    assert all(v['price_cents'] is None for v in payload['variants'])
    card.render_product_card(conn,env['pid'],currency='USD')
    with db.transaction(conn):db.set_album_show_price(conn,env['aid'],True)
    assert db.get_product(conn,env['pid'])['variants'][0]['price_base_cents']==12000


def test_clauses_save_alone_without_profile_and_exports(env):
    item(env)
    values=['First\nSecond','Special <>&', *[f'Term {i}' for i in range(70)]]
    result=selection_api.selection_update(env['sid'],selection_api.SelectionUpdateIn(clauses=values))
    assert result['ok'] and result['order']['clauses']==values
    data=result.copy();data['profile']=None
    source=quote.render_detail(data,{})
    assert 'Term 69' in source and 'Special &lt;&gt;&amp;' in source
    terms,_=card._sel_clause_rows(None,values)
    assert [v for _,v in terms]==values
    image=card.render_selection_card(data,show_profile=False)
    assert image.height>2000
    result=sheet.build(data,dest_dir=env['dir']/'sheet')
    import openpyxl
    wb=openpyxl.load_workbook(result['path'])
    assert any('Term 69' in str(c.value) for row in wb.active for c in row)


def png():
    output=io.BytesIO();Image.new('RGBA',(80,80),(200,0,0,120)).save(output,'PNG');return output.getvalue()


def test_stamp_upload_snapshot_refresh_and_clear(env):
    pid=env['profile']['id']
    result=asyncio.run(profile_api.profile_stamp_upload(pid,UploadFile(io.BytesIO(png()),filename='seal.png')))
    assert result['ok'] and result['profile']['stamp_data'].startswith('data:image/png;base64,')
    with db.transaction(env['conn']):sid=db.create_selection(env['conn'],env['aid'],'Stamped')
    before=db.get_selection_row(env['conn'],sid)['stamp_data']
    assert before and db.get_selection_row(env['conn'],env['sid'])['stamp_data']==''
    assert profile_api.profile_stamp_delete(pid)['ok']
    assert db.get_selection_row(env['conn'],sid)['stamp_data']==before
    with db.transaction(env['conn']):db.update_selection(env['conn'],sid,refresh_stamp=True)
    assert db.get_selection_row(env['conn'],sid)['stamp_data']==''
    bad=asyncio.run(profile_api.profile_stamp_upload(pid,UploadFile(io.BytesIO(b'not png'),filename='seal.png')))
    assert bad.status_code==400


def test_device_remark_survives_repair_and_quotes(env):
    mobile_api._pair_sessions.clear()
    def pair():
        opened=mobile_api.session_open()
        return mobile_api.pair({'token':opened['pair_token'],'device_id':'feedback-phone','device_name':'New device'})
    first=pair()
    assert mobile_api.rename_device_local(first['device_token'],{'name':"Sales ' phone"})['ok']
    second=pair()
    row=env['conn'].execute('SELECT * FROM mobile_devices WHERE device_id=?',('feedback-phone',)).fetchone()
    assert row['remark']=="Sales ' phone" and row['token']==second['device_token']
    request=Request({'type':'http','client':('192.168.1.10',1),'headers':[]})
    assert mobile_api.rename_device_local(row['token'],{'name':'blocked'},request).status_code==403
    assert mobile_api.rename_device_local(row['token'],{'name':''})['name']=='New device'


def test_tier_currency_round_trip_clear_and_rule(env):
    conn=env['conn'];aid=env['aid'];vid=env['vid']
    with db.transaction(conn):
        db.change_currency(conn,aid,'USD','convert',rate_to=723.45)
        db.change_currency(conn,aid,'CNY','convert',rate_from=723.45)
    assert db.get_product(conn,env['pid'])['variants'][0]['price_tiers']==env['tiers']
    iid=item(env,501)
    with db.transaction(conn):
        conn.execute('UPDATE albums SET rule_percent=10 WHERE id=?',(aid,))
        assert db.sync_selection_prices(conn,env['sid'])==1
    line=db.selection_detail(conn,env['sid'])['items'][0]
    assert line['unit_price_cents']==9900 and not line['tier_snapshot'].get('manual')
    with db.transaction(conn):db.update_selection_item(conn,iid,qty=1001)
    assert db.selection_detail(conn,env['sid'])['items'][0]['unit_price_cents']==8800
    with db.transaction(conn):db.change_currency(conn,aid,'EUR','clear')
    assert db.get_product(conn,env['pid'])['variants'][0]['price_tiers']==[]


def test_cross_album_sync_anchors_and_reduction_reject(env):
    conn=env['conn']
    with db.transaction(conn):
        aid=db.create_album(conn,'Other','USD',0)
        pid=db.create_product(conn,aid,'Other')
        vid=db.create_variant(conn,pid,'X',price_base_cents=1000,price_tiers=[{'min_qty':1,'max_qty':None,'price_cents':500}])
        # Lock the same rate snapshot used by cross-album add and sync.
        row=db.get_selection_row(conn,env['sid'])
        conn.execute('UPDATE selection_orders SET fx_snapshot_json=? WHERE id=?',(json.dumps({'rates':{'CNY':1,'USD':7}}),env['sid']))
        iid=db.add_selection_item(conn,env['sid'],pid,vid,qty=3)['item_id']
        db.update_variant(conn,vid,price_tiers=[{'min_qty':1,'max_qty':None,'price_cents':600}])
        assert db.sync_selection_prices(conn,env['sid'])==1
    row=conn.execute('SELECT * FROM selection_items WHERE id=?',(iid,)).fetchone()
    assert (row['unit_price_cents'],row['source_unit_cents'],row['source_currency'])==(4200,600,'USD')
    with db.transaction(conn):db.update_selection_item(conn,iid,unit_reduction_cents=4000)
    with db.transaction(conn):db.update_variant(conn,vid,price_tiers=[{'min_qty':1,'max_qty':None,'price_cents':100}])
    with pytest.raises(db.MigrateError):
        with db.transaction(conn):db.sync_selection_prices(conn,env['sid'])
    assert conn.execute('SELECT unit_price_cents FROM selection_items WHERE id=?',(iid,)).fetchone()[0]==4200


def test_old_anchor_constraint_migrates_without_losing_prices(tmp_path):
    import sqlite3
    legacy=tmp_path/'legacy.db'
    conn=sqlite3.connect(legacy);conn.row_factory=sqlite3.Row
    old=db.SCHEMA.replace(" OR (owner_kind='variant' AND field GLOB 'tier_[0-9]*')",'')
    conn.executescript(old)
    with conn:
        aid=db.create_album(conn,'Legacy','CNY',0)
        pid=db.create_product(conn,aid,'Legacy',price_base_cents=12345)
        conn.execute('PRAGMA user_version=17')
    conn.close()
    conn=db.connect(legacy)
    try:
        assert conn.execute('PRAGMA user_version').fetchone()[0]==db.SCHEMA_VERSION
        assert db.get_product(conn,pid)['price_base_cents']==12345
        assert conn.execute("SELECT cny_cents FROM price_anchors WHERE owner_kind='product' AND owner_id=? AND field='price_base_cents'",(pid,)).fetchone()[0]==12345
        with db.transaction(conn):
            vid=db.create_variant(conn,pid,'H7',price_base_cents=12345,price_tiers=[{'min_qty':1,'max_qty':None,'price_cents':12345}])
            db.change_currency(conn,aid,'USD','convert',rate_to=723.45)
            db.change_currency(conn,aid,'CNY','convert',rate_from=723.45)
        assert db.get_product(conn,pid)['variants'][0]['price_tiers'][0]['price_cents']==12345
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    finally:conn.close()


def test_full_archive_preserves_new_policy_tiers_and_pi(env):
    iid=item(env,501);conn=env['conn']
    with db.transaction(conn):
        db.update_selection(conn,env['sid'],clauses=['One','Two'])
        db.update_selection_item(conn,iid,unit_reduction_cents=123)
        conn.execute('UPDATE selection_orders SET stamp_data=? WHERE id=?',('data:image/png;base64,'+base64.b64encode(png()).decode(),env['sid']))
        db.change_currency(conn,env['aid'],'USD','convert',rate_to=720)
        db.set_album_show_price(conn,env['aid'],False)
    path=album_archive.export_archive(conn,env['aid'],env['dir']/'archives')['path']
    target=db.connect(env['dir']/'restored.db')
    try:
        restored=album_archive.restore_archive(target,path)
        aid=restored['album_id']
        assert db.get_album(target,aid).show_price is False
        p=db.list_prices(target,aid)[0];assert len(p['variants'][0]['price_tiers'])==3
        sid=target.execute('SELECT id FROM selection_orders WHERE album_id=?',(aid,)).fetchone()[0]
        result=db.selection_detail(target,sid)
        assert result['order']['clauses']==['One','Two']
        assert result['order']['stamp_data'].startswith('data:image/png;base64,')
        assert result['items'][0]['unit_reduction_cents']==123
        with db.transaction(target):
            db.set_album_show_price(target,aid,True)
            db.change_currency(target,aid,'CNY','convert',rate_from=720)
        assert db.list_prices(target,aid)[0]['variants'][0]['price_tiers']==env['tiers']
    finally:target.close()


def test_price_report_apply_and_undo_honor_disabled_policy(env):
    conn=env['conn'];aid=env['aid']
    exported=catalogue_transfer.export_catalogue(conn,aid,env['dir']/'catalogue')
    report={'schemaVersion':1,'baseImportId':exported['manifest']['importId'],'exportedAt':'2026-11-29T12:00:00+08:00','albumId':aid,'currency':'CNY','products':[{'productId':env['pid'],'variants':[{'variantId':env['vid'],'price_cents':12345}]}]}
    review=catalogue_transfer.preview_report(conn,report)
    with db.transaction(conn):db.set_album_show_price(conn,aid,False)
    with pytest.raises(db.MigrateError) as exc:catalogue_transfer.apply_report(conn,report,{},review['expectedFingerprint'])
    assert exc.value.code=='PRICE_DISABLED'
    with db.transaction(conn):db.set_album_show_price(conn,aid,True)
    result=catalogue_transfer.apply_report(conn,report,{},review['expectedFingerprint'])
    with db.transaction(conn):db.set_album_show_price(conn,aid,False)
    with pytest.raises(db.MigrateError) as exc:catalogue_transfer.undo_merge(conn)
    assert exc.value.code=='PRICE_DISABLED'
    assert db.get_product(conn,env['pid'])['variants'][0]['price_override_cents']==12345
