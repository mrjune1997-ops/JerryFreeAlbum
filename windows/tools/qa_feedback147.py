"""Isolated browser, PDF layout and cross-client fixtures for product feedback."""
import base64
import argparse
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser();parser.add_argument('--exe');args=parser.parse_args()
OUT=ROOT/'build'/('qa-feedback147-exe' if args.exe else 'qa-feedback147')/time.strftime('%Y%m%d-%H%M%S')
OUT.mkdir(parents=True)
os.environ['FREE_ALBUM_DATA']=str(OUT/'data')
sys.path.insert(0,str(ROOT))
from PIL import Image,ImageDraw
import pymupdf
from playwright.sync_api import sync_playwright
from server import db,quote_pdf,card,images,catalogue_transfer,album_archive

conn=db.connect()
seal=Image.new('RGBA',(240,240));draw=ImageDraw.Draw(seal)
draw.ellipse((12,12,228,228),outline='red',width=9);draw.text((55,110),'CONFIRMED',fill='red')
stream=io.BytesIO();seal.save(stream,'PNG')
stamp='data:image/png;base64,'+base64.b64encode(stream.getvalue()).decode()
with db.transaction(conn):
    aid=db.create_album(conn,'Feedback QA','CNY',0)
    profile=db.create_profile(conn,company='Feedback Lighting Company',name='Sales')
    conn.execute('UPDATE profiles SET stamp_data=? WHERE id=?',(stamp,profile['id']))
    pids=[];vids=[]
    for i in range(3):
        pid=db.create_product(conn,aid,f'P{i+1}',name=f'Product {i+1}',spec={'功率':str(30+i*10)+'W',**({'电压':'12V'} if i<2 else {})})
        vid=db.create_variant(conn,pid,'H7',price_base_cents=12000,price_tiers=[{'min_qty':1,'max_qty':500,'price_cents':10000},{'min_qty':501,'max_qty':None,'price_cents':9000}])
        pids.append(pid);vids.append(vid)
        im=Image.new('RGB',(240,180),(50+60*i,90,130));buf=io.BytesIO();im.save(buf,'PNG')
        info=images.save(aid,'cover.png',buf.getvalue())
        db.add_image(conn,aid,pid,info['filename'],info['stored'],info['ext'],info['width'],info['height'],info['bytes'])
    sid=db.create_selection(conn,aid,'Feedback PI',profile_id=profile['id'])
    iid=db.add_selection_item(conn,sid,pids[0],vids[0],qty=500)['item_id']
    db.update_selection_item(conn,iid,unit_reduction_cents=100)
    db.update_selection(conn,sid,clauses=[f'Term {i:03}: delivery and inspection confirmed.\nSecond line stays with this term.' for i in range(1,73)])
catalogue=catalogue_transfer.export_catalogue(conn,aid,OUT/'catalogue')
fixture=ROOT.parent/'andriod/app/src/test/resources/catalogue180/feedback147.catalogue'
shutil.copy2(catalogue['path'],fixture)
archive=album_archive.export_archive(conn,aid,OUT/'archive')
restored=album_archive.restore_archive(conn,archive['path'])
assert restored
pdf=quote_pdf.build(conn,sid,out_root=OUT/'pdf')
doc=pymupdf.open(pdf['path'])
assert len(doc)>1
all_text=''.join(page.get_text() for page in doc)
assert all(f'Term {i:03}' in all_text for i in range(1,73))
assert all_text.count('公司确认')==1
assert '公司确认' in doc[-1].get_text()
for i in {0,len(doc)-1}:
    doc[i].get_pixmap(matrix=pymupdf.Matrix(1.3,1.3)).save(OUT/f'pdf-page-{i+1}.png')
card_image=card.render_selection_card(db.selection_detail(conn,sid))
card_image.save(OUT/'pi-long.png')
card_image.crop((0,max(0,card_image.height-1200),card_image.width,card_image.height)).save(OUT/'pi-long-bottom.png')
conn.close()
with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
url=f'http://127.0.0.1:{port}'
log=(OUT/'server.log').open('w',encoding='utf-8')
os.environ['FREE_ALBUM_PORT']=str(port)
command=[args.exe] if args.exe else [sys.executable,'-m','uvicorn','server.fx_api:app','--host','127.0.0.1','--port',str(port)]
server=subprocess.Popen(command,cwd=ROOT,env=os.environ,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
def api(path,data=None):
    request=urllib.request.Request(url+path,data=json.dumps(data).encode() if data is not None else None,headers={'Content-Type':'application/json'})
    return json.load(urllib.request.urlopen(request))
try:
    for _ in range(120):
        try:api('/api/health');break
        except OSError:time.sleep(.2)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=str(quote_pdf.browser_executable()),headless=True)
        page=browser.new_page(viewport={'width':1500,'height':1000})
        errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(url+'/app');page.wait_for_function('window.Feedback && ALBUMS.length>0')
        page.evaluate('aid=>openAlbum(aid)',aid);page.wait_for_function('PRODUCTS.length===3')
        page.evaluate('aid=>openAlbumMenu({preventDefault(){},clientX:600,clientY:200},aid)',aid)
        page.locator('#albumMenu input[aria-label="显示画册价格"]').uncheck(force=True)
        page.wait_for_function('curAlbum.show_price===false && !document.querySelector("#albumMenu input").disabled')
        assert not page.locator('#albumMenu input').is_checked()
        page.evaluate('albumMenuClose()')
        page.evaluate('aid=>openAlbum(aid)',aid);page.wait_for_function('PRODUCTS.length===3')
        assert page.evaluate('curAlbum.show_price') is False
        assert not page.locator('#pfirst').is_visible()
        assert not page.locator('#fcUnpriced').is_visible()
        assert page.locator('#f140Search option[value="price_asc"]').count()==0
        assert page.evaluate('getComputedStyle(document.getElementById("asetShowPrice2").closest(".fld")).display')=='none'
        page.evaluate('aid=>openAlbumSet(aid)',aid)
        assert not page.locator('#asetRule').is_visible()
        page.evaluate("closeDlg('mAlbSet')")
        page.screenshot(path=str(OUT/'price-hidden.png'))
        page.evaluate('aid=>openAlbumMenu({preventDefault(){}},aid)',aid)
        page.locator('#albumMenu input').check(force=True)
        page.wait_for_function('curAlbum.show_price===true && !document.querySelector("#albumMenu input").disabled')
        page.evaluate('albumMenuClose()')
        page.evaluate('vid=>F140.variantMeta(vid)',vids[0])
        page.locator('#f140Dialog details summary').click()
        assert page.locator('#feedbackTiers .feedback-tier').count()==2
        page.locator('#feedbackTiers .tier-price').first.fill('101.00')
        page.locator('#f140Dialog button').filter(has_text='保存阶梯价').click()
        page.wait_for_function('!document.getElementById("f140Dialog").open')
        assert api(f'/api/albums/{aid}/products')['products'][0]['variants'][0]['price_tiers'][0]['price_cents']==10100
        page.evaluate('aid=>openAlbumMenu({preventDefault(){}},aid)',aid)
        page.locator('#albumMenu input').uncheck(force=True)
        page.wait_for_function('curAlbum.show_price===false && !document.querySelector("#albumMenu input").disabled')
        page.evaluate('albumMenuClose()')
        page.evaluate("go('browse')");page.wait_for_function('F140.browseSource && document.querySelectorAll("#f140BrowseGrid article").length===3')
        assert page.locator('.f140-browse-price').all_text_contents()==['','','']
        page.locator('#browseTagBar input[data-tag="电压"]').check()
        assert page.locator('#f140BrowseGrid article').count()==2
        bar=page.locator('#browseTagBar').bounding_box();assert bar and bar['y']+bar['height']<=1001
        page.screenshot(path=str(OUT/'browse-tags.png'))
        page.evaluate("go('compare')");page.wait_for_function('ProductComparison.loaded')
        page.locator('#compareAlbum').select_option(str(aid));page.wait_for_function('ProductComparison.loaded && !ProductComparison.pending')
        for pid in pids:
            page.locator(f'#compareProducts input[data-product-id="{pid}"]').check();page.wait_for_function('!ProductComparison.pending')
        assert page.locator('.compare-table thead img').count()==3
        assert page.locator('#compareProducts img').count()==3
        before=page.evaluate('ProductComparison.preview.rows')
        first=page.locator(f'th[data-product-id="{pids[0]}"]')
        first.focus();page.keyboard.press('Alt+ArrowRight')
        assert page.evaluate('ProductComparison.ids')==[pids[1],pids[0],pids[2]]
        page.locator(f'th[data-product-id="{pids[2]}"]').drag_to(page.locator(f'th[data-product-id="{pids[1]}"]'))
        assert page.evaluate('ProductComparison.ids')==[pids[2],pids[1],pids[0]]
        after=page.evaluate('ProductComparison.preview.rows')
        assert [{c['productId']:c for c in r['cells']} for r in before]==[{c['productId']:c for c in r['cells']} for r in after]
        page.screenshot(path=str(OUT/'comparison-drag.png'))
        page.evaluate("go('select')");page.wait_for_function('sid=>SEL.sid===sid',arg=sid)
        # Trigger the real quantity debounce and immediately begin the export-save barrier.
        page.locator(f'tr[data-iid="{iid}"] .qty input').fill('501')
        page.locator(f'tr[data-iid="{iid}"] .qty input').dispatch_event('change')
        page.evaluate('selFlushItems()')
        assert api(f'/api/selections/{sid}')['items'][0]['unit_price_cents']==9000, page.evaluate('({errors:[],local:SEL.data.items, jobs:Object.keys(SEL.qtyJobs||{}),sid:SEL.sid})')
        page.evaluate('iid=>selReduction(iid,"2.50")',iid);page.evaluate('selFlushItems()')
        line=api(f'/api/selections/{sid}')['items'][0];assert line['unit_reduction_cents']==250 and line['discount_percent']==0
        page.locator(f'tr[data-iid="{iid}"]').screenshot(path=str(OUT/'pi-reduction-row.png'))
        page.evaluate('iid=>selDisc(iid,10)',iid);page.evaluate('selFlushItems()')
        line=api(f'/api/selections/{sid}')['items'][0];assert line['discount_percent']==10 and line['unit_reduction_cents']==0
        page.evaluate('PI141.addClause()');page.locator('#piClauses textarea').last.fill('LAST UI TERM')
        page.evaluate('PI141.save()')
        assert api(f'/api/selections/{sid}')['order']['clauses'][-1]=='LAST UI TERM'
        session=api('/api/mobile/session/open',{})
        paired=api('/api/mobile/pair',{'token':session['pair_token'],'device_id':'feedback-qa-phone','device_name':'QA phone'})
        page.evaluate('token=>syncRename(token,"Sales \' phone")',paired['device_token'])
        assert page.locator('#feedbackDeviceName').input_value()=="Sales ' phone"
        page.locator('#feedbackDeviceName').fill("Customer ' tablet")
        page.locator('#feedbackDeviceSave').click()
        page.wait_for_function('!document.getElementById("feedbackDevice").open')
        assert any(d['remark']=="Customer ' tablet" for d in api('/api/mobile/session')['devices'])
        page.evaluate('async id=>{await loadProfiles();openProfile(id)}',profile['id'])
        page.locator('#feedbackStamp input[type="file"]').set_input_files({'name':'seal.png','mimeType':'image/png','buffer':stream.getvalue()})
        page.wait_for_function('document.querySelector("#feedbackStamp img") && !document.querySelector("#feedbackStamp input").disabled')
        assert any(p['stamp_data'].startswith('data:image/png;base64,') for p in api('/api/profiles')['profiles'])
        page.evaluate("closeDlg('mProf')")
        assert errors==[],errors
        browser.close()
    result={'ok':True,'pdfPages':len(doc),'terms':72,'longImageSize':card_image.size,'catalogue':catalogue,'archive':archive,'output':str(OUT)}
    (OUT/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps(result,ensure_ascii=True))
finally:
    server.terminate();server.wait(timeout=15);log.close()
