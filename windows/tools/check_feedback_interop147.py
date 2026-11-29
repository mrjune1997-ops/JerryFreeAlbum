"""Apply the actual Kotlin-produced price report to its isolated desktop origin."""
from pathlib import Path
import json
import sys
import xml.etree.ElementTree as E
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from server import db,catalogue_transfer as transfer
report=json.loads(Path('G:/jfa-feedback147/app/build/interop/feedback147_price_report.json').read_text('utf-8'))
origin=None
for path in (ROOT/'build/qa-feedback147').glob('*/result.json'):
    result=json.loads(path.read_text('utf-8'))
    if result['catalogue']['manifest']['importId']==report['baseImportId']:
        origin=path.parent/'data'/'app.db'
        candidates=list((path.parent/'data').glob('*.db'))
        if not origin.is_file():origin=candidates[0]
        break
assert origin and origin.is_file(),'Matching isolated catalogue origin missing'
conn=db.connect(origin)
try:
    with db.transaction(conn):db.set_album_show_price(conn,report['albumId'],True)
    before=transfer.snapshot(conn,report['albumId'])
    review=transfer.preview_report(conn,report)
    assert review['changes'] and not review['staleBase']
    result=transfer.apply_report(conn,report,{c['key']:'mobile' for c in review['changes']},review['expectedFingerprint'])
    row=conn.execute('SELECT price_override_cents FROM product_variants WHERE id=?',(report['products'][0]['variants'][0]['variantId'],)).fetchone()
    assert row[0]==12888
    transfer.undo_merge(conn)
    after=transfer.snapshot(conn,report['albumId'])
    for pid,old in before.items():
        assert after[pid]['product']==old['product']
        for vid,variant in old['variants'].items():
            for field in ('price_cents','price_base_cents','price_override_cents'):
                assert after[pid]['variants'][vid][field]==variant[field]
    ts=[E.parse(p).getroot() for p in Path('G:/jfa-feedback147/app/build/test-results/testDebugUnitTest').glob('TEST-*.xml')]
    counts={k:sum(int(t.get(k,0)) for t in ts) for k in ['tests','failures','errors','skipped']}
    output={'ok':True,'androidTests':counts,'origin':str(origin),'reportChanges':result['changes'],'undo':True}
    (ROOT/'build/feedback-interop-result.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps(output,ensure_ascii=True))
finally:conn.close()
