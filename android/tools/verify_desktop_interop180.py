"""Apply Kotlin-generated price report through desktop preview/apply/undo in a fresh DB."""
import json
import os
import sys
import tempfile
import gc
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root.parent/'windows'))
report_path = Path(sys.argv[1]) if len(sys.argv)>1 else Path('G:/jfa-build180/app/build/interop/price_report.json')
out = root/'build/interop180'
out.mkdir(parents=True,exist_ok=True)
os.environ['FREE_ALBUM_DATA'] = str(out.resolve())
from server import db, catalogue_transfer as transfer, pricing

report = json.loads(report_path.read_text(encoding='utf-8'))
with zipfile.ZipFile(root/'app/src/test/resources/catalogue180/desktop140.catalogue') as z:
    manifest=json.loads(z.read('manifest.json'));products=json.loads(z.read('data.json'))
with tempfile.TemporaryDirectory(prefix='desktop-interop-',dir=out) as temp:
    conn=db.connect(Path(temp)/'album.db')
    with db.transaction(conn):
        aid=db.create_album(conn,'Android interoperability',manifest['currency'],manifest['rulePercent'])
        assert aid==manifest['albumId']
        for p in products:
            pid=db.create_product(conn,aid,p['sku'],p['name'],p['price_base_cents'],category=p['category'],spec=p['spec'])
            assert pid==p['id']
            db.update_product_pricing(conn,pid,{k:p.get(k) for k in transfer.PRODUCT_FIELDS})
            for v in p.get('variants',[]):
                vid=db.create_variant(conn,pid,v['code'],v['price_base_cents'],v['price_override_cents'],name=v['name'])
                assert vid==v['id']
        transfer.put_setting(conn,'export.'+manifest['importId'],dict(albumId=aid,currency=manifest['currency'],prices=transfer.snapshot(conn,aid)))
        transfer.put_setting(conn,f'currentImportId.{aid}',manifest['importId'])
    preview=transfer.preview_report(conn,report)
    assert not preview['staleBase'] and len(preview['changes'])==1 and not preview['changes'][0]['conflict']
    applied=transfer.apply_report(conn,report,{},preview['expectedFingerprint'])
    first_variant=report['products'][0]['variants'][0]['variantId']
    current=transfer.snapshot(conn,aid)
    pid=str(report['products'][0]['productId'])
    assert current[pid]['variants'][str(first_variant)]['price_cents']==12888
    transfer.undo_merge(conn)
    assert transfer.snapshot(conn,aid)[pid]['variants'][str(first_variant)]['price_cents']==12800
    with db.transaction(conn):
        db.update_variant(conn,first_variant,price_override_cents=12999)
        transfer.put_setting(conn,f'currentImportId.{aid}','newer-desktop-export')
    conflict=transfer.preview_report(conn,report)
    assert conflict['staleBase'] and conflict['changes'][0]['conflict']
    try:
        transfer.apply_report(conn,report,{},conflict['expectedFingerprint'])
        raise AssertionError('unresolved conflict was applied')
    except ValueError:
        pass
    transfer.apply_report(conn,report,{conflict['changes'][0]['key']:'mobile'},conflict['expectedFingerprint'])
    assert transfer.snapshot(conn,aid)[pid]['variants'][str(first_variant)]['price_cents']==12888
    transfer.undo_merge(conn)
    assert transfer.snapshot(conn,aid)[pid]['variants'][str(first_variant)]['price_cents']==12999
    conn.close()
    gc.collect()
result=dict(ok=True,producer='Android Kotlin priceReportItem',consumer='Windows 1.4.0 catalogue_transfer',
            assertions=['baseline preserved','source cents, no double markup','preview read only','apply','undo',
                        'stale base shown','conflict blocked','explicit resolution','undo preserves intervening desktop price'])
(out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=True))
