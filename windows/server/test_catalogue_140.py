"""Acceptance coverage for normalized storage, offline transfer and price parity."""
import json
import io
import sqlite3
import time
import zipfile

import pytest
from fastapi import HTTPException
from PIL import Image

from server import branding, db, images, quote, quote_pdf
from server import catalogue_transfer as transfer
from server.catalogue_search import search
from server import param_api
from server.param_values import parse_query


class LocalClient:
    """Exercise endpoint transactions without adding a runtime HTTP client dependency."""
    def request(self, method, path, json=None):
        from types import SimpleNamespace
        from urllib.parse import urlsplit, parse_qs
        url=urlsplit(path)
        for route in param_api.router.routes:
            match=route.path_regex.fullmatch(url.path)
            if method not in route.methods or not match:
                continue
            kwargs=match.groupdict()
            for k in ('product_id','variant_id','album_id'):
                if k in kwargs: kwargs[k]=int(kwargs[k])
            kwargs.update({k:v[0] for k,v in parse_qs(url.query).items()})
            if json is not None: kwargs['body']=json
            try:
                data=route.endpoint(**kwargs);status=200
            except HTTPException as exc:
                data={'detail':exc.detail};status=exc.status_code
            return SimpleNamespace(status_code=status,json=lambda:data)
        raise AssertionError('No route for '+path)

    def get(self,path): return self.request('GET',path)
    def post(self,path,json=None): return self.request('POST',path,json)
    def patch(self,path,json=None): return self.request('PATCH',path,json)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH_DEFAULT', tmp_path / 'catalogue.db')
    monkeypatch.setattr(images, 'IMAGES_DIR', tmp_path / 'images')
    monkeypatch.setattr(branding, 'BRANDING_DIR', tmp_path / 'branding')
    monkeypatch.setattr(quote, 'SELECTIONS_DIR', tmp_path / 'selections')
    conn = db.connect()
    with db.transaction(conn):
        aid = db.create_album(conn, '验收车灯', 'CNY', 10)
        pid = db.create_product(conn, aid, 'H7', name='汽车大灯 H7', spec={'电压': '12V', '色温': '6000K', '瓦数': '50W', '流明': '5500lm'})
        vid = db.create_variant(conn, pid, 'H7', price_base_cents=12800)
        other = db.create_product(conn, aid, 'H4', name='汽车大灯 H4', price_base_cents=18000, spec={'电压': '24V', '色温': '5500K'})
    yield {'conn': conn, 'client': LocalClient(), 'aid': aid, 'pid': pid, 'vid': vid, 'other': other, 'tmp': tmp_path}
    conn.close()


@pytest.mark.parametrize('q,count', [('电压',2),('12V',1),('12 v',1),('12伏',1),('电压 12',1),('6000K',1),
    ('5000-6000lm',1),('200以下',2),('100-200元',2),('H7 50W',1),('不存在的词',0),('电压 12 6000K H7',1)])
def test_query_scenarios(env,q,count):
    got=search(env['conn'],env['aid'],q)
    assert got['count']==count
    if q=='电压': assert got['query']['aggregateTags']


def test_tag_alias_copy_paste_duplicate_and_validation(env):
    c=env['client'];pid=env['pid'];other=env['other'];conn=env['conn']
    tags=c.get('/api/param-tags').json()['tags'];volt=next(t for t in tags if t['name']=='电压')
    assert c.patch('/api/param-tags/'+volt['id'],json={'name':'输入电压','aliases':['Voltage']}).status_code==200
    assert search(conn,env['aid'],'电压 12')['count']==1
    original=db.product_spec(conn,pid)
    dup=c.post(f'/api/products/{pid}/params',json={'tag_id':volt['id'],'value':'999V'}).json()
    assert dup['duplicate'] and db.product_spec(conn,pid)['输入电压']=='12V'
    invalid=c.post(f'/api/products/{pid}/params',json={'tag_id':volt['id'],'value':'bad','replace':True})
    assert invalid.status_code==400
    assert db.product_spec(conn,pid)==original
    response=c.post(f'/api/products/{other}/params/copy',json={'source_product_id':pid}).json()
    assert response['copied']==2 and response['spec']['输入电压']=='24V'
    preview=c.post(f'/api/products/{other}/params/paste',json={'text':'输入电压\t9V\n新功率\t65W'}).json()
    assert preview['rows'][0]['duplicate'] and preview['rows'][1]['missing']
    assert c.post(f'/api/products/{other}/params/paste',json={'text':'输入电压\t9V\n新功率\t65W','commit':True,'create_missing':True}).json()['inserted']==1
    assert db.product_spec(conn,other)['输入电压']=='24V'
    assert search(conn,env['aid'],'新功率 65')['count']==1
    assert c.patch('/api/param-tags/'+volt['id'],json={'step':0}).status_code==400


def test_tag_merge_conflicts_preserve_data_and_backup(env):
    c=env['client'];conn=env['conn'];pid=env['pid']
    tid=c.post('/api/param-tags',json={'name':'电源','unit':'V'}).json()['tag_id']
    c.post(f'/api/products/{pid}/params',json={'tag_id':tid,'value':'24V'})
    target=db.resolve_tag(conn,'电压')['id']
    assert c.post(f'/api/param-tags/{tid}/merge/{target}').status_code==400
    assert db.product_spec(conn,pid)['电源']=='24V'
    c.post(f'/api/products/{pid}/params',json={'tag_id':tid,'value':'12V','replace':True})
    assert c.post(f'/api/param-tags/{tid}/merge/{target}').status_code==200
    assert conn.execute('SELECT COUNT(*) FROM product_param WHERE tag_id=?',(tid,)).fetchone()[0]==0
    assert db.resolve_tag(conn,'电源')['id']==target
    assert list(env['tmp'].glob('*.bak-tag-merge-*'))


def test_variant_overlay_keeps_product_and_missing_keys(env):
    tid=db.resolve_tag(env['conn'],'电压')['id']
    j=env['client'].post(f"/api/products/{env['pid']}/params",json={'tag_id':tid,'value':'24V','variant_id':env['vid']}).json()
    v=j['product']['variants'][0]
    assert v['spec']['电压']=='24V' and v['spec']['色温']=='6000K'
    assert v['param_overrides']=={'电压':'24V'}
    assert j['product']['spec']['电压']=='12V'
    assert db.list_prices(env['conn'],env['aid'])[0]['variants'][0]['spec']==v['spec']


def test_report_conflicts_atomic_grouped_range_and_price_only_undo(env):
    conn=env['conn'];aid=env['aid'];pid=env['pid'];vid=env['vid'];c=env['client']
    with db.transaction(conn):
        db.update_product_pricing(conn,pid,dict(lump_type='range',lump_min_cents=10000,lump_max_cents=20000))
    exported=transfer.export_catalogue(conn,aid,env['tmp'])
    with zipfile.ZipFile(exported['path']) as z:
        report=json.loads(z.read('price_report.json'));assert json.loads(z.read('manifest.json'))['productCount']==2
        assert {'manifest.json','tags.json','data.json','price_report.json'}<=set(z.namelist())
    item=next(p for p in report['products'] if p['productId']==pid)
    item.update(pricing_mode='lump_sum',lump_min_cents=30000,lump_max_cents=40000,name='SHOULD NOT MERGE',spec={'BAD':'BAD'})
    item['variants'][0]['price_cents']=19900
    with db.transaction(conn): db.update_variant(conn,vid,price_base_cents=15000)
    review=transfer.preview_report(conn,report)
    assert any(ch['conflict'] for ch in review['changes'])
    before=db.get_product(conn,pid)
    with pytest.raises(ValueError,match='逐项选择'):
        transfer.apply_report(conn,report,{},review['expectedFingerprint'])
    assert db.get_product(conn,pid)==before
    resolutions={ch['key']:'mobile' for ch in review['changes'] if ch['conflict']}
    transfer.apply_report(conn,report,resolutions,review['expectedFingerprint'])
    after=db.get_product(conn,pid)
    assert after['lump_min_cents']==30000 and after['lump_max_cents']==40000
    assert after['name']==before['name'] and after['spec']==before['spec']
    with db.transaction(conn):
        db.update_product_info(conn,pid,name='之后编辑的名称')
        db.delete_product(conn,env['other'])
    transfer.undo_merge(conn)
    restored=db.get_product(conn,pid)
    assert restored['name']=='之后编辑的名称' and restored['lump_min_cents']==10000
    assert restored['variants'][0]['price_base_cents']==15000 and restored['variants'][0]['price_override_cents'] is None


def test_catalogue_export_includes_cover_and_brand_logos(env):
    conn=env['conn'];aid=env['aid']
    assets={}
    for kind,name,color in [('cover','封面.png',(22,90,170,255)),('logo','品牌.png',(20,160,80,150)),('custlogo','客户.png',(170,70,50,200))]:
        image=Image.new('RGBA',(96,64),color);stream=io.BytesIO();image.save(stream,'PNG')
        info=branding.save(aid,name,stream.getvalue(),kind)
        assets[kind]=info
    with db.transaction(conn):
        for kind,info in assets.items(): db.set_album_asset(conn,aid,kind,info['stored'],info['filename'])
    exported=transfer.export_catalogue(conn,aid,env['tmp'])
    with zipfile.ZipFile(exported['path']) as archive:
        manifest=json.loads(archive.read('manifest.json'))
        assert manifest['album']['name']=='验收车灯'
        assert set(manifest['assets'])=={'cover','logo','custlogo'}
        for kind,path in manifest['assets'].items():
            assert path.startswith('assets/')
            stored=assets[kind]['stored']
            assert archive.read(path)==branding.path_of(aid,stored).read_bytes()


def test_backup_restore_on_failed_migration(env,monkeypatch):
    path=env['tmp']/'failure.db';source=sqlite3.connect(path)
    env['conn'].backup(source);source.execute('PRAGMA user_version=7');source.commit();source.close()
    def fail(conn,folder):
        conn.execute("UPDATE products SET name='BAD'")
        raise RuntimeError('injected migration failure')
    monkeypatch.setattr(db,'_migrate_legacy_specs',fail)
    with pytest.raises(RuntimeError): db.connect(path)
    restored=sqlite3.connect(path)
    assert restored.execute('SELECT name FROM products WHERE id=?',(env['pid'],)).fetchone()[0]!='BAD'
    assert restored.execute('PRAGMA user_version').fetchone()[0]==7
    restored.close()
    assert json.loads((env['tmp']/'migration_report.json').read_text(encoding='utf8'))['ok'] is False


def test_quote_dual_mode_snapshot_and_pdf(env):
    conn=env['conn'];pid=env['pid'];vid=env['vid']
    with db.transaction(conn):
        sid=db.create_selection(conn,env['aid'],customer='PDF 验收客户')
        db.add_selection_item(conn,sid,pid,variant_id=vid,qty=2)
        db.update_product_pricing(conn,pid,dict(pricing_mode='lump_sum',lump_type='fixed',lump_price_cents=32000))
        db.add_selection_item(conn,sid,pid,variant_id=vid,qty=3)
    detail=db.selection_detail(conn,sid)
    assert len(detail['items'])==2
    assert detail['total_cents']==12800*1.1*2+32000*1.1*3
    assert detail['items'][1]['variant_id'] is None and detail['items'][1]['variant_label']=='总报价'
    if not quote_pdf.browser_executable(): pytest.skip('Installed Edge/Chrome required for native PDF acceptance')
    result=quote_pdf.build(conn,sid,out_root=env['tmp'])
    import pymupdf
    with pymupdf.open(result['path']) as pdf:
        text=''.join(p.get_text() for p in pdf)
        assert '潘俊杰' not in text and '1172972274' not in text
        assert '总报价' in text and 'H7' in text and '1,337.60' in text


def test_search_1000_p95(env):
    conn=env['conn'];aid=env['aid']
    with db.transaction(conn):
        for n in range(998):
            pid=db.create_product(conn,aid,f'LAMP-{n}',name='性能车灯 H7',price_base_cents=10000+n,
                spec={'电压':'12V' if n%2 else '24V','色温':'6000K','瓦数':'50W'})
            db.create_variant(conn,pid,'H7',price_base_cents=12000+n)
    timings=[]
    for _ in range(30):
        start=time.perf_counter();got=search(conn,aid,'电压 12 6000K H7 200以下');timings.append((time.perf_counter()-start)*1000)
        assert got['count']==500
    p95=sorted(timings)[int(len(timings)*.95)]
    (env['tmp']/'performance.json').write_text(json.dumps({'products':1000,'samples':len(timings),'p95_ms':p95}),encoding='utf8')
    assert p95<80, f'P95 {p95:.2f}ms'


def test_report_missing_price_is_not_clear_and_optimistic_guard(env):
    conn=env['conn'];aid=env['aid'];pid=env['pid'];vid=env['vid']
    transfer.export_catalogue(conn,aid,env['tmp'])
    report=transfer.price_report(conn,aid)
    item=next(p for p in report['products'] if p['productId']==pid)
    item['variants']=[{'variantId':vid,'name':'ignore me'}]
    assert transfer.preview_report(conn,report)['changes']==[]
    item['variants'][0]['price_cents']=19900
    review=transfer.preview_report(conn,report)
    with db.transaction(conn): db.update_variant(conn,vid,price_base_cents=14800)
    with pytest.raises(ValueError,match='重新预览'):
        transfer.apply_report(conn,report,{},review['expectedFingerprint'])
    assert db.list_variants(conn,pid)[0]['price_base_cents']==14800


def test_executable_empty_suggestion_and_numeric_buckets(env):
    conn=env['conn'];aid=env['aid'];c=env['client'];pid=env['pid']
    result=search(conn,aid,'电压 99 6000K H7')
    assert result['count']==0 and result['suggestions']
    for suggestion in result['suggestions']:
        follow=suggestion['next']
        assert search(conn,aid,follow['q'],follow['filters'])['count']==suggestion['count']
    tid=db.resolve_tag(conn,'色温')['id']
    assert c.patch('/api/param-tags/'+tid,json={'step':500}).status_code==200
    buckets=c.get('/api/param-tags/'+tid+'/buckets').json()['buckets']
    assert [b['min'] for b in buckets]==[5500,6000]
    assert all(b['max']-b['min']==500 for b in buckets)
    assert c.patch('/api/param-tags/'+tid,json={'step':.01}).status_code==200
    assert len(c.get('/api/param-tags/'+tid+'/buckets').json()['buckets'])<=60
    with db.transaction(conn): db.update_product_info(conn,pid,spec={})
    assert db.get_product(conn,pid)['spec']=={}  # Never resurrect the JSON backup.


def test_shared_html_lump_mode_survives_import(env):
    from server import pack,unpack
    conn=env['conn'];pid=env['pid']
    with db.transaction(conn): db.update_product_pricing(conn,pid,dict(pricing_mode='lump_sum',lump_type='range',lump_min_cents=30000,lump_max_cents=40000))
    data=pack.collect(conn,env['aid'])
    item=next(p for p in data['products'] if p['sku']=='H7')
    assert item['price_cents']==33000 and item['lump_max_cents']==44000
    assert all(v['price_cents'] is None for v in item['variants'])
    with db.transaction(conn): result=unpack.import_pack(conn,data,{})
    imported=next(p for p in db.list_prices(conn,result['album_id']) if p['sku']=='H7')
    assert imported['pricing_mode']=='lump_sum' and imported['price_text']==item['price_text']
