"""Click through old ZIP -> full colleague ZIP -> manual conflict -> editable copy."""
from pathlib import Path
import hashlib
import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / 'build' / 'qa-archive' / time.strftime('%Y%m%d-%H%M%S')
DATA = QA / 'data'
DATA.mkdir(parents=True, exist_ok=True)
os.environ['FREE_ALBUM_DATA'] = str(DATA)
sys.path.insert(0, str(ROOT))
from server import album_archive as A, db, quote_pdf
from PIL import Image
from playwright.sync_api import sync_playwright

source = Path(sys.argv[1])
original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
url = f'http://127.0.0.1:{port}'
log = (QA / 'server.log').open('w', encoding='utf-8')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'server.fx_api:app', '--host', '127.0.0.1', '--port', str(port)],
    cwd=ROOT, env=os.environ, stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
try:
    for attempt in range(100):
        try:
            urllib.request.urlopen(url + '/api/health', timeout=1)
            break
        except Exception:
            if server.poll() is not None: raise RuntimeError((QA / 'server.log').read_text(encoding='utf-8'))
            time.sleep(.1)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(quote_pdf.browser_executable()), headless=True, args=['--disable-background-networking'])
        page = browser.new_page(viewport={'width': 1500, 'height': 1000})
        errors, remote_requests = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda req: remote_requests.append(req.url) if req.url.startswith(('http:', 'https:')) and not req.url.startswith(url) else None)
        def api(path, method='GET', data=None):
            res = page.request.fetch(url + path, method=method, data=data)
            assert res.ok, res.text()
            return res.json()
        def import_file(path):
            page.locator('#packPick').set_input_files([])  # Same reset as pickPack().
            with page.expect_response(lambda r: r.url.endswith('/api/packs/unpack') and r.request.method == 'POST') as response:
                page.locator('#packPick').set_input_files(str(path))
            return response.value
        def open_album(album_id):
            page.wait_for_function('(aid)=>ALBUMS.some(a=>a.id===aid)', arg=album_id)
            page.evaluate('(aid)=>openAlbum(aid)', album_id)
            page.wait_for_function('(aid)=>curAlbum.id===aid && prodState==="ok" && PRODUCTS.length===6', arg=album_id)
            page.wait_for_function('document.querySelectorAll(".pti[data-pid]").length===6')
        page.goto(url + '/app')
        page.wait_for_function('typeof F140 !== "undefined"')
        response = import_file(source)
        assert response.ok, response.text()
        old = response.json()
        assert (old['products'], old['variants'], old['images'], old['images_missing']) == (6, 42, 10, 0)
        page.locator('#mPackResult').wait_for(state='visible')
        page.screenshot(path=str(QA / 'legacy-import.png'))
        page.evaluate("closeDlg('mPackResult')")
        aid = old['album_id']
        products = api(f'/api/albums/{aid}/prices')['products']
        y240 = next(p for p in products if p['sku'] == 'Y240')
        h7 = next(v for v in y240['variants'] if v['code'] == 'H7')
        api(f'/api/albums/{aid}', 'PATCH', {'rule_percent': 12.5})
        api(f'/api/variants/{h7["id"]}', 'PATCH', {'price_override_cents': 4999})
        raw = io.BytesIO()
        Image.new('RGBA', (240, 120), (50, 180, 130, 65)).save(raw, 'PNG')
        for kind in ('cover', 'logo', 'custlogo'):
            res = page.request.post(url + f'/api/albums/{aid}/{kind}', multipart={'file': {'name': kind + '.png', 'mimeType': 'image/png', 'buffer': raw.getvalue()}})
            assert res.ok, res.text()
        conn = db.connect()
        source_records = A.collect(conn, aid)
        source_files = {member: A.resource_path(resource).read_bytes() for member, resource in A._resources(source_records).items()}
        conn.close()
        open_album(aid)
        page.locator('.nav button[data-p="pack"]').click()
        page.locator('#f140FullArchive').click()
        page.locator('#f140SaveFullArchive').wait_for(state='visible')
        page.screenshot(path=str(QA / 'full-export.png'))
        with page.expect_download() as download:
            page.locator('#f140SaveFullArchive').click()
        package = QA / download.value.suggested_filename
        download.value.save_as(package)
        manifest, records = A.read_archive(package)
        assert records == source_records
        assert manifest['counts']['product_param'] == 58
        assert manifest['counts']['variant_param'] == 406
        page.evaluate('F140.close()')
        # A changed local label must trigger a human choice, with no new album yet.
        tid = next(t['id'] for t in records['param_tag'] if t['name'] == 'Stable Power')
        api(f'/api/param-tags/{tid}', 'PATCH', {'group_id': '本机参数分组'})
        before = len(api('/api/albums')['albums'])
        response = import_file(package)
        assert response.status == 409, response.text()
        page.locator('.f140-archive-resolution').wait_for(state='visible')
        assert len(api('/api/albums')['albums']) == before
        page.get_by_role('button', name='按选择导入', exact=True).click()
        assert page.locator('.f140-archive-resolution').is_visible()
        assert len(api('/api/albums')['albums']) == before
        page.screenshot(path=str(QA / 'tag-conflict.png'))
        page.get_by_role('button', name='取消', exact=True).last.click()
        assert page.evaluate('F140.pendingArchive === null')
        assert len(api('/api/albums')['albums']) == before
        response = import_file(package)
        assert response.status == 409
        page.locator('.f140-archive-resolution').select_option('separate')
        with page.expect_response(lambda r: r.url.endswith('/api/packs/unpack') and r.request.method == 'POST') as response:
            page.get_by_role('button', name='按选择导入', exact=True).click()
        assert response.value.ok, response.value.text()
        restored = response.value.json()
        page.locator('#mPackResult').wait_for(state='visible')
        assert '另建' in page.locator('#packResultBody').inner_text()
        page.screenshot(path=str(QA / 'full-import-success.png'))
        assert len(api('/api/albums')['albums']) == before + 1
        restored_aid = restored['album_id']
        restored_products = api(f'/api/albums/{restored_aid}/prices')['products']
        assert len(restored_products) == 6
        ry = next(p for p in restored_products if p['sku'] == 'Y240')
        rh7 = next(v for v in ry['variants'] if v['code'] == 'H7')
        assert rh7['price_base_cents'] == 4150 and rh7['price_override_cents'] == 4999
        assert {v['code'] for v in next(p for p in restored_products if p['sku'] == 'Y215')['variants']} == {v['code'] for v in next(p for p in products if p['sku'] == 'Y215')['variants']}
        conn = db.connect()
        assert db.get_album(conn, restored_aid).rule_percent == 12.5
        maps = restored['idMap']
        for member, resource in A._resources(records).items():
            file = A.resource_path(resource, maps['albums'][str(resource[1])])
            assert file.read_bytes() == source_files[member]
            if member.endswith('.png'): assert Image.open(file).getpixel((0, 0))[3] == 65
        for table, owner, parent in (('product_param', 'product_id', 'products'), ('variant_param', 'variant_id', 'product_variants')):
            for row in records[table]:
                actual = conn.execute(f'SELECT value_text FROM {table} WHERE {owner}=? AND tag_id=?', (maps[parent][str(row[owner])], maps['param_tag'][row['tag_id']])).fetchone()
                assert actual[0] == row['value_text']
        assert conn.execute('PRAGMA foreign_key_check').fetchone() is None
        conn.close()
        page.evaluate("closeDlg('mPackResult')")
        open_album(restored_aid)
        page.locator('.pti[data-pid="' + str(ry['id']) + '"]').click()
        page.locator('#f140Pricing').wait_for(state='visible')
        page.screenshot(path=str(QA / 'restored-editable.png'))
        # The newly imported model price can still be edited independently.
        api(f'/api/variants/{rh7["id"]}', 'PATCH', {'price_base_cents': 4300})
        updated = api(f'/api/products/{ry["id"]}')['product']['variants']
        assert next(v for v in updated if v['code'] == 'H7')['price_base_cents'] == 4300
        original = api(f'/api/products/{y240["id"]}')['product']['variants']
        assert next(v for v in original if v['code'] == 'H7')['price_base_cents'] == 4150
        # Real UI operations on a copied formerly unpriced product.
        other = next(p for p in restored_products if p['sku'] == 'Y230')
        page.locator('.pti[data-pid="' + str(other['id']) + '"]').click()
        page.locator('#f140UniformPrice').click()
        page.locator('#f140CommonPrice').fill('50')
        page.screenshot(path=str(QA / 'uniform-price-confirm.png'))
        with page.expect_response(lambda r: r.url.endswith('/variant-pricing') and r.request.method == 'POST'):
            page.locator('#f140ApplyVariantPrice').click()
        page.wait_for_function('!document.getElementById("f140Dialog").open')
        uniform = api(f'/api/products/{other["id"]}')['product']['variants']
        assert all(v['price_base_cents'] == 5000 and v['price_override_cents'] is None for v in uniform)
        first_id = uniform[0]['id']
        price_input = page.locator('.varitem[data-vid="' + str(first_id) + '"] .varprice')
        price_input.fill('43')
        with page.expect_response(lambda r: r.url.endswith('/api/variants/' + str(first_id)) and r.request.method == 'PATCH'):
            price_input.press('Tab')
        variants = api(f'/api/products/{other["id"]}')['product']['variants']
        assert variants[0]['price_base_cents'] == 4300 and all(v['price_base_cents'] == 5000 for v in variants[1:])
        page.locator('#f140IndividualPrice').click()
        page.get_by_role('button', name='取消', exact=True).last.click()
        assert api(f'/api/products/{other["id"]}')['product']['variants'] == variants
        page.locator('#f140IndividualPrice').click()
        page.screenshot(path=str(QA / 'individual-price-confirm.png'))
        with page.expect_response(lambda r: r.url.endswith('/variant-pricing') and r.request.method == 'POST'):
            page.locator('#f140ApplyVariantPrice').click()
        cleared = api(f'/api/products/{other["id"]}')['product']
        assert cleared['unpriced'] and all(v['price_base_cents'] is None and v['price_override_cents'] is None for v in cleared['variants'])
        assert not errors, errors
        assert not remote_requests, remote_requests
        browser.close()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_hash
    (QA / 'result.json').write_text(json.dumps(dict(ok=True, oldImport=old, restored=restored,
        fullArchive=str(package), parameterRows=dict(products=58, variants=406), alphaPreserved=True,
        manualConflictVerified=True, cancelWritesNothing=True, sourceUnchanged=True,
        uniformPriceEditableVerified=True, individualPriceConfirmationVerified=True,
        pageErrors=errors, remoteRequests=remote_requests), ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(ok=True, evidence=str(QA)), ensure_ascii=False))
finally:
    server.terminate()
    try: server.wait(timeout=8)
    except subprocess.TimeoutExpired: server.kill()
    log.close()
