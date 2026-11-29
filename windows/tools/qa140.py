"""Real browser acceptance against an isolated local server and database."""
from pathlib import Path
import json
import os
import subprocess
import sys
import time
import urllib.request
import io
import zipfile

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/'build'/'qa140'
DATA=QA/('data-'+time.strftime('%H%M%S'))
DATA.mkdir(parents=True,exist_ok=True)
os.environ['FREE_ALBUM_DATA']=str(DATA)
sys.path.insert(0,str(ROOT))
from server import db, images, quote_pdf
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

conn=db.connect()
with db.transaction(conn):
    aid=db.create_album(conn,'车灯产品验收','CNY',10)
    pid=db.create_product(conn,aid,'H7-140',name='LED 车灯 H7',spec={'电压':'12V','色温':'6000K','瓦数':'50W'},price_base_cents=12800)
    v1=db.create_variant(conn,pid,'H7',price_base_cents=12800)
    v2=db.create_variant(conn,pid,'H4',price_base_cents=15800)
    p2=db.create_product(conn,aid,'H11',name='LED 车灯 H11',spec={'电压':'24V','色温':'5500K'},price_base_cents=18000)
conn.close()
browser_path=quote_pdf.browser_executable()
port=8746
server=subprocess.Popen([sys.executable,'-m','uvicorn','server.fx_api:app','--host','127.0.0.1','--port',str(port)],cwd=ROOT,env=os.environ,
    stdout=(QA/'server.log').open('w',encoding='utf8'),stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
url=f'http://127.0.0.1:{port}'
try:
    for _ in range(100):
        try:
            urllib.request.urlopen(url+'/api/health',timeout=1);break
        except Exception: time.sleep(.1)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=str(browser_path),headless=True,args=['--disable-background-networking'])
        page=browser.new_page(viewport={'width':1500,'height':1000},device_scale_factor=1)
        errors=[];page.on('pageerror',lambda err:errors.append(str(err)))
        page.goto(url+'/app');page.wait_for_function('typeof F140!=="undefined" && F140.tags.length>=3')
        page.evaluate('''async ([aid,pid])=>{go('work');await loadProducts(aid);selectProduct(pid);}''',[aid,pid])
        page.wait_for_timeout(450)
        page.screenshot(path=str(QA/'product.png'),full_page=True)
        assert page.locator('#f140Pricing').is_visible()
        assert page.locator('#qMain').inner_text()==page.evaluate('F140.price(productById(curPid))')
        # Parameter picker / duplicate protection / invalid values.
        page.evaluate('addSpecRow()');page.locator('#f140TagInput').fill('电压');page.evaluate('F140.chooseInput()')
        assert page.locator('.param-row').count()==3
        page.locator('#f140ValueInput').fill('999V');page.evaluate('F140.addParam()');page.wait_for_timeout(200)
        assert page.evaluate('productById(curPid).spec["电压"]')=='12V'
        page.evaluate('renderSpecRows(productById(curPid).spec)')
        value=page.locator('.param-row[data-k="电压"] .spv');value.fill('bad');value.press('Enter');page.wait_for_timeout(200)
        assert 'invalid' in value.get_attribute('class')
        value.fill('12V');value.press('Enter');page.wait_for_timeout(250)
        # Switch modes, preserve prices.
        page.evaluate("F140.mode('lump_sum')");page.wait_for_timeout(200)
        page.locator('#fLumpLow').fill('320');page.evaluate('F140.saveLump()');page.wait_for_timeout(250)
        assert page.locator('#varList .varprice').first.get_attribute('readonly') is not None
        assert page.locator('#qMain').inner_text()=='¥352.00'
        page.evaluate("F140.mode('per_variant')");page.wait_for_timeout(200)
        assert page.evaluate('productById(curPid).variants.map(v=>v.price_base_cents)')==[12800,15800]
        # Alias/tag manager and copy/paste preview.
        page.evaluate('F140.manageTags()');page.wait_for_timeout(200);page.screenshot(path=str(QA/'tags.png'));page.evaluate('F140.close()')
        page.evaluate('F140.pasteDialog()');page.locator('#fPasteText').fill('新电流\t2A\n电压\t24V');page.evaluate('F140.pastePreview()');page.wait_for_timeout(150)
        assert page.locator('#fPastePreview .missing').count()==1
        page.locator('#fCreateMissing').check();page.evaluate('F140.pasteCommit()');page.wait_for_timeout(250)
        assert page.evaluate('productById(curPid).spec["新电流"]')=='2A'
        # Search through actual HTTP, aggregation with fixed buckets.
        page.locator('#prodSearch').fill('12V 6000K H7');page.wait_for_timeout(650)
        assert page.locator('#f140SearchCount').inner_text()=='1 款'
        tid=page.evaluate('F140.tag("色温").id')
        page.evaluate('(tid)=>F140.aggregate(tid)',tid);page.wait_for_timeout(200)
        page.screenshot(path=str(QA/'aggregation.png'));page.evaluate('F140.close()')
        # Lightbox uses seven reused test image URLs, no retained decoded-image list.
        # Supply local generated images through the normal upload endpoint.
        for index in range(7):
            path=QA/f'fixture-{index}.jpg';im=Image.new('RGB',(1000,700),(40+index*20,65,95));ImageDraw.Draw(im).text((50,50),f'LIGHT {index+1}',fill='white');im.save(path)
        page.evaluate('resetFilter()');page.wait_for_timeout(250)
        for i in range(7):
            response=page.request.post(url+f'/api/albums/{aid}/images/single',multipart={'product_id':str(pid),
                'file':{'name':f'fixture-{i}.jpg','mimeType':'image/jpeg','buffer':(QA/f'fixture-{i}.jpg').read_bytes()}})
            assert response.ok,response.text()
        page.evaluate('reloadProductImages(curPid)')
        page.wait_for_function('IMAGES[curPid].length===7')
        page.locator('.pti[data-pid="'+str(pid)+'"] .thumb img').click()
        assert page.evaluate('F140.light.opened')
        page.keyboard.press('Escape');page.wait_for_timeout(220)
        page.locator('#slotGrid .f140-zoom').first.click()
        assert page.evaluate('F140.light.opened')
        page.mouse.move(750,500);page.mouse.wheel(0,-100);page.wait_for_timeout(100)
        assert page.evaluate('F140.light.scale')==1.25
        page.mouse.move(750,500);page.mouse.down();page.mouse.move(850,580,steps=4);page.mouse.up()
        assert page.evaluate('Math.abs(F140.light.x)>50')
        page.keyboard.press('ArrowRight');assert page.evaluate('F140.light.scale')==1
        index=page.evaluate('F140.light.index')
        page.mouse.move(1100,550);page.mouse.down();page.mouse.move(450,550,steps=5);page.mouse.up()
        assert page.evaluate('F140.light.index')==(index+1)%7
        baseline=page.evaluate('performance.memory ? performance.memory.usedJSHeapSize:0')
        for _ in range(28):
            page.evaluate('F140.lightZoom(.25);F140.lightStep(1)')
            assert page.evaluate('F140.light.scale')==1
        page.evaluate('F140.lightZoom(1)');page.screenshot(path=str(QA/'lightbox.png'))
        growth=page.evaluate('performance.memory ? performance.memory.usedJSHeapSize:0')-baseline
        assert growth<50*1024*1024
        page.keyboard.press('Escape');page.wait_for_timeout(220);assert not page.evaluate('F140.light.opened')
        # A conflict appears before price writes; selected mobile values can be undone.
        package=page.request.get(url+f'/api/albums/{aid}/catalogue')
        assert package.ok
        with zipfile.ZipFile(io.BytesIO(package.body())) as z: report=json.loads(z.read('price_report.json'))
        item=next(x for x in report['products'] if x['productId']==pid)
        next(v for v in item['variants'] if v['variantId']==v1)['price_cents']=19900
        conn=db.connect()
        with db.transaction(conn):db.update_variant(conn,v1,price_base_cents=15000)
        conn.close()
        page.evaluate('''async report=>{F140.report=report;F140.review=await F140.api('/api/desktop/price-report/preview','POST',report);F140.reportDialog();}''',report)
        page.screenshot(path=str(QA/'price-conflict.png'))
        assert page.locator('.f140-resolution').count()==1,page.evaluate('F140.review')
        page.evaluate('F140.applyReport()');page.wait_for_timeout(150)
        conn=db.connect();assert db.list_variants(conn,pid)[0]['price_override_cents'] is None;conn.close()
        page.locator('.f140-resolution').select_option('mobile');page.evaluate('F140.applyReport()');page.wait_for_timeout(250)
        conn=db.connect();assert db.list_variants(conn,pid)[0]['price_override_cents']==19900;conn.close()
        assert page.locator('#varList .varitem[data-vid="'+str(v1)+'"] .varprice').input_value()=='199.00'
        page.evaluate('F140.undoReport()');page.wait_for_timeout(250)
        conn=db.connect();restored=db.list_variants(conn,pid)[0];conn.close()
        assert restored['price_base_cents']==15000 and restored['price_override_cents'] is None
        page.evaluate('F140.about()');page.wait_for_timeout(200);page.screenshot(path=str(QA/'about.png'))
        assert not errors,errors
        (QA/'result.json').write_text(json.dumps({'ok':True,'pageErrors':errors,'lightboxHeapGrowth':growth,'database':str(DATA)},ensure_ascii=False,indent=2),encoding='utf8')
        browser.close()
        print(json.dumps({'ok':True,'screenshots':str(QA),'lightboxHeapGrowth':growth}))
finally:
    server.terminate()
    try: server.wait(timeout=8)
    except subprocess.TimeoutExpired: server.kill()
