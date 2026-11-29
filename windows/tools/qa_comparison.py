"""Exercise comparison by clicking the UI, optionally importing a real old ZIP."""
from pathlib import Path
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / 'build' / 'qa-comparison' / time.strftime('%Y%m%d-%H%M%S')
DATA = QA / 'data'
DATA.mkdir(parents=True, exist_ok=True)
os.environ['FREE_ALBUM_DATA'] = str(DATA)
sys.path.insert(0, str(ROOT))
from server import db, quote_pdf, unpack
from playwright.sync_api import sync_playwright

source = Path(sys.argv[1]) if len(sys.argv) > 1 else None
digest = hashlib.sha256(source.read_bytes()).hexdigest() if source else None
conn = db.connect()
import_stats = unpack.unpack_file(conn, source) if source else None
real = {p['sku']: p['id'] for p in db.list_prices(conn, db.list_albums(conn)[0]['id'])} if source else {}
with db.transaction(conn):
    aid = db.create_album(conn, '对比边界验收', 'CNY', 0)
    ids = [db.create_product(conn, aid, '测试' + str(i + 1), spec={'功率': str(i * 10) + 'W', '范围': '10–' + str(100 + i * 10) + 'V'}) for i in range(11)]
conn.close()
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
url = 'http://127.0.0.1:' + str(port)
log = (QA / 'server.log').open('w', encoding='utf-8')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'server.fx_api:app', '--host', '127.0.0.1', '--port', str(port)], cwd=ROOT,
                          env=os.environ, stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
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
        page = browser.new_page(viewport={'width': 1500, 'height': 1000}, device_scale_factor=1)
        errors, remote_requests = [], []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('request', lambda req: remote_requests.append(req.url) if req.url.startswith(('http:', 'https:')) and not req.url.startswith(url) else None)
        page.goto(url + '/app')
        page.wait_for_function('typeof ProductComparison !== "undefined"')
        page.locator('.nav button[data-p="compare"]').click()
        page.wait_for_function('ProductComparison.loaded')
        if source:
            page.locator('#compareAlbum').select_option(str(import_stats['album_id']))
            page.wait_for_function('ProductComparison.loaded && !ProductComparison.pending')
            # YP215 wins Copper Tubes, Y230 wins Stable Power. Each stays in its column.
            chosen = [real['YP215'], real['Y230']]
            for pid in chosen:
                page.locator('#compareProducts input[data-product-id="' + str(pid) + '"]').check()
                page.wait_for_function('!ProductComparison.pending')
            assert page.locator('.compare-table td.compare-winner,.compare-table td.compare-tie').count() == 0
            tags = page.evaluate('Object.fromEntries(ProductComparison.preview.rows.map(r=>[r.name,r.tagId]))')
            stable, copper, chip = [tags[name] for name in ('Stable Power', 'Copper Tubes', 'Chip')]
            def check_tag(tid):
                page.locator('.compare-table input[data-tag-id="' + tid + '"]').check()
            def order():
                return page.locator('.compare-table thead th[data-product-id]').evaluate_all('(els)=>els.map(e=>Number(e.dataset.productId))')
            check_tag(stable)
            assert page.locator('.compare-table td.compare-winner').count() == 0
            page.locator('#compareRun').click()
            page.wait_for_function('ProductComparison.data && ProductComparison.data.sortedColumns')
            assert order() == chosen[::-1]
            page.screenshot(path=str(QA / 'single-sorted.png'))
            check_tag(copper)
            assert order() == chosen
            assert page.locator('.compare-table td.compare-winner').count() == 0
            page.locator('#compareRun').click()
            page.wait_for_function('ProductComparison.data && !ProductComparison.pending')
            assert order() == chosen
            assert page.locator('tr[data-tag-id="' + stable + '"] td.compare-winner').get_attribute('data-product-id') == str(chosen[1])
            assert page.locator('tr[data-tag-id="' + copper + '"] td.compare-winner').get_attribute('data-product-id') == str(chosen[0])
            assert page.locator('tr[data-tag-id="' + chip + '"] .compare-winner').count() == 0
            assert 'compare-neutral' in page.locator('tr[data-tag-id="' + chip + '"]').get_attribute('class')
            page.screenshot(path=str(QA / 'multiple-independent.png'))
            page.evaluate("setTheme('dark')")
            page.screenshot(path=str(QA / 'multiple-dark.png'))
            page.evaluate("setTheme('light')")
            page.locator('.compare-table input[data-tag-id="' + stable + '"]').uncheck()
            page.locator('#compareRun').click()
            page.wait_for_function('ProductComparison.data && ProductComparison.data.sortedColumns')
            assert order() == chosen  # Copper leader YP215 now sorts first.
            page.locator('button:has-text("取消参数勾选")').click()
            assert page.locator('.compare-table td.compare-winner,.compare-table td.compare-tie').count() == 0
            assert page.locator('#compareRun').is_disabled()
            check_tag(tags['Color'])
            page.locator('#compareRun').click()
            page.wait_for_function('ProductComparison.data && !ProductComparison.pending')
            assert page.locator('.compare-table td.compare-winner').count() == 2
            assert page.locator('.compare-table td small').count() == 0
            assert '第一名' not in page.locator('#p-compare').inner_text()
            assert '第二名' not in page.locator('#p-compare').inner_text()
            assert '并列第一' not in page.locator('#p-compare').inner_text()
            page.screenshot(path=str(QA / 'tied-first.png'))
        page.locator('#compareAlbum').select_option(str(aid))
        page.wait_for_function('ProductComparison.loaded && !ProductComparison.pending')
        for pid in ids[:10]:
            page.locator('#compareProducts input[data-product-id="' + str(pid) + '"]').check()
            page.wait_for_function('!ProductComparison.pending')
        assert page.locator('#compareCount').inner_text() == '已选 10 / 10 款'
        assert page.locator('#compareProducts input[data-product-id="' + str(ids[10]) + '"]').is_disabled()
        page.locator('#compareProducts input[data-product-id="' + str(ids[0]) + '"]').uncheck()
        page.wait_for_function('!ProductComparison.pending')
        assert page.locator('#compareProducts input[data-product-id="' + str(ids[10]) + '"]').is_enabled()
        page.locator('#compareProducts input[data-product-id="' + str(ids[10]) + '"]').check()
        page.wait_for_function('!ProductComparison.pending')
        page.locator('.compare-table tbody tr').filter(has=page.locator('label', has_text='范围')).locator('input').check()
        page.locator('#compareRun').click()
        page.wait_for_function('ProductComparison.data && ProductComparison.data.sortedColumns')
        assert page.locator('.compare-table thead th[data-product-id]').first.get_attribute('data-product-id') == str(ids[10])
        # Horizontal scrolling preserves fixed parameter headings at ten columns.
        assert page.locator('#compareTable').evaluate('(el)=>el.scrollWidth>el.clientWidth')
        page.locator('#compareTable').evaluate('(el)=>{el.scrollLeft=el.scrollWidth;}')
        page.screenshot(path=str(QA / 'ten-products-scroll.png'))
        assert not errors, errors
        assert not remote_requests, remote_requests
        browser.close()
    assert not source or hashlib.sha256(source.read_bytes()).hexdigest() == digest
    (QA / 'result.json').write_text(json.dumps({'ok': True, 'pageErrors': errors, 'remoteRequests': remote_requests,
        'sourceUnchanged': True, 'import': import_stats, 'database': str(DATA)}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'ok': True, 'evidence': str(QA)}, ensure_ascii=False))
finally:
    server.terminate()
    try: server.wait(timeout=8)
    except subprocess.TimeoutExpired: server.kill()
    log.close()
