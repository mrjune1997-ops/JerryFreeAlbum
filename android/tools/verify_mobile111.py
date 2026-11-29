"""Real HTTP contract checks against mobile_fixture111, plus export fixtures for Kotlin."""
import io, json, sys, urllib.request, urllib.error, zipfile
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8')
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'build/interop111'; BASE='http://127.0.0.1:18999'
token=None
def req(method,path,body=None,auth=True):
    headers={'Content-Type':'application/json'}
    if auth and token: headers['Authorization']='Bearer '+token
    request=urllib.request.Request(BASE+path,data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,headers=headers,method=method)
    try:
        with urllib.request.urlopen(request,timeout=60) as response: return response.status,response.read()
    except urllib.error.HTTPError as exc: return exc.code,exc.read()
def ok(method,path,body=None,auth=True):
    code,data=req(method,path,body,auth); assert code==200,(path,code,data[:500]); return data
def obj(method,path,body=None,auth=True): return json.loads(ok(method,path,body,auth))

checks=[]
def check(name,value):
    assert value,name
    checks.append(name);print('PASS '+name)

check('Unauthenticated capabilities denied',req('GET','/api/mobile/capabilities')[0]==401)
q=obj('POST','/fixture/qr',{},False)
body={'token':q['token'],'device_id':'http-acceptance111','device_name':'联调 HTTP'}
paired=obj('POST','/api/mobile/pair',body,False);token=paired['device_token']
check('Pair returns persistent token',token.startswith('dt_'))
check('Lost-response retry recovers the same device token',obj('POST','/api/mobile/pair',body,False)==paired)
check('Single use code cannot pair another device',req('POST','/api/mobile/pair',{**body,'device_id':'other'},False)[0]==401)
cap=obj('GET','/api/mobile/capabilities');check('Modern feature negotiation',cap['catalogue_v2'] and cap['selection_pdf'])
manifest=obj('GET','/api/mobile/manifest');aid=manifest['albums'][0]['id'];check('Authenticated manifest',manifest['ok'])
archive=ok('GET',f'/api/mobile/albums/{aid}/catalogue');(OUT/'download.catalogue').write_bytes(archive)
with zipfile.ZipFile(io.BytesIO(archive)) as z:
    m=json.loads(z.read('manifest.json'))
    check('Full schema 2 catalogue',m['schemaVersion']==2)
    check('Cover and both logos transferred',set(m['assets'])=={'cover','logo','custlogo'} and all(z.read(p) for p in m['assets'].values()))
    check('Complete source pricing available','price_report.json' in z.namelist())
orders=obj('GET',f'/api/mobile/albums/{aid}/selections');sid=orders['selections'][0]['id']
detail=obj('GET',f'/api/mobile/selections/{sid}');line=detail['items'][0];iid=line['id']
check('Discounted line equals desktop subtotal',line['subtotal_cents']==line['effective_unit_cents']*line['qty'])
detail=obj('PATCH',f'/api/mobile/v2/selection-items/{iid}',{'unit_price_cents':12345,'discount_percent':12.5,'qty':7})
line=detail['items'][0];check('Direct unit amount and percent edit',line['unit_price_cents']==12345 and line['discount_percent']==12.5)
detail=obj('PATCH',f'/api/mobile/v2/selections/{sid}',{'order_no':'PI-MOBILE-111','note':'手机与桌面一致','clauses':['条款一：请确认样品','条款二：以本单付款计划为准']})
check('PI metadata edit',detail['order']['order_no']=='PI-MOBILE-111')
check('Unlimited clauses survive PI response',detail['order'].get('clauses')==['条款一：请确认样品','条款二：以本单付款计划为准'] or json.loads(detail['order'].get('clauses_json','[]'))==['条款一：请确认样品','条款二：以本单付款计划为准'])
reduced=obj('PATCH',f'/api/mobile/v2/selection-items/{iid}',{'unit_reduction_cents':2345})
check('Direct amount discount uses desktop totals',reduced['items'][0]['effective_unit_cents']==10000 and reduced['items'][0]['subtotal_cents']==70000 and reduced['items'][0]['discount_percent']==0)
detail=obj('PATCH',f'/api/mobile/v2/selection-items/{iid}',{'discount_percent':12.5})
(OUT/'selection-detail.json').write_text(json.dumps(detail,ensure_ascii=False),encoding='utf-8')
resources=ROOT/'app/src/test/resources/mobile111';resources.mkdir(parents=True,exist_ok=True)
(resources/'selection-detail.json').write_text(json.dumps(detail,ensure_ascii=False),encoding='utf-8')
pdf=ok('GET',f'/api/mobile/selections/{sid}/pdf');(OUT/'PI-MOBILE-111.pdf').write_bytes(pdf)
check('Native desktop PDF export',pdf.startswith(b'%PDF'))
check('Rename paired device',obj('PATCH','/api/mobile/device',{'name':'手机验收备注'})['name']=='手机验收备注')
check('Invalid device name rejected',req('PATCH','/api/mobile/device',{'name':''})[0]==400)
check('Desktop private API unavailable',req('GET','/api/albums')[0]==404)
# Leave a fresh production QR image for the emulator.
obj('POST','/fixture/qr',{},False)
(OUT/'http-results.json').write_text(json.dumps({'passed':checks,'desktop':cap['version']},ensure_ascii=False,indent=2),encoding='utf-8')
print(f'{len(checks)} checks passed')
