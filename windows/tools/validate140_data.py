"""Read-only source audit, isolated real-library migration and 100-item import exercise."""
from pathlib import Path
import json
import sqlite3
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import db, unpack

root=Path(__file__).resolve().parents[1]
out=root/'build'/'validation140'
out.mkdir(exist_ok=True,parents=True)
source=root/'dist/JerryFreeAlbum/data/album.db'
src=sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)
src.row_factory=sqlite3.Row
before={table:[dict(r) for r in src.execute(f'SELECT id,spec_json FROM {table}')] for table in ('products','product_variants')}
version=src.execute('PRAGMA user_version').fetchone()[0]
target=out/('real-copy-'+time.strftime('%H%M%S')+'.db')
with sqlite3.connect(target) as dest:src.backup(dest)
src.close()
conn=db.connect(target)
checks={}
for table,params,owner in [('products','product_param','product_id'),('product_variants','variant_param','variant_id')]:
    expected=0
    for row in before[table]:
        try: obj=json.loads(row['spec_json'] or '{}')
        except ValueError: obj={}
        if not isinstance(obj,dict): obj={}
        expected+=len(obj)
        assert conn.execute(f'SELECT spec_json FROM {table} WHERE id=?',(row['id'],)).fetchone()[0]==row['spec_json']
        assert conn.execute(f'SELECT COUNT(*) FROM {params} WHERE {owner}=?',(row['id'],)).fetchone()[0]==len(obj)
    actual=conn.execute(f'SELECT COUNT(*) FROM {params}').fetchone()[0]
    assert expected==actual
    checks[params]={'expected':expected,'actual':actual,'sourceOwners':len(before[table])}
report=json.loads((out/'migration_report.json').read_text(encoding='utf8'))
conn.close()
packages=[]
for path in (root/'dist/JerryFreeAlbum/data/packs').glob('*.zip'):
    data,_=unpack.read_pack(path)
    packages.append({'path':str(path),'products':len(data.get('products',[]))})
# A distinct 100-item synthetic import verifies the importer at size; it is not claimed as 100 real products.
items=[{'sku':f'ACCEPT-{n:03}','name':f'车灯验收 {n}','category':'LED','show_price':True,'price_cents':12800+n,
        'spec':{'电压':'12V','色温':'6000K'},'variants':[{'code':'H7','price_cents':12800+n,'show_price':True,'spec':{'电压':'12V'}}]} for n in range(100)]
conn=db.connect(out/('import100-'+time.strftime('%H%M%S')+'.db'))
with db.transaction(conn):
    stats=unpack.import_pack(conn,{'album':{'name':'100 款合成导入验收','base_currency':'CNY'},'products':items},{},root=out/'import-images')
assert stats['products']==100 and stats['variants']==100
assert conn.execute('SELECT COUNT(*) FROM product_param').fetchone()[0]==200
conn.close()
result={'source':str(source),'sourceSchema':version,'targetSchema':db.SCHEMA_VERSION,'realProducts':len(before['products']),
        'realVariants':len(before['product_variants']),'checks':checks,'parseFailures':len(report['parse_failures']),
        'migrationBackups':[str(p) for p in out.glob(target.name+'.bak-*')], 'existingPackages':packages,
        'synthetic100Import':stats,'real100Acceptance':'pending: supplied library has fewer than 100 real products'}
(out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(result,ensure_ascii=True))
