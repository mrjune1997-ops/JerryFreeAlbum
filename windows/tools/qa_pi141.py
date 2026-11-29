"""Real browser, PDF, image, offline language and archive checks for PI 1.4.1."""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("--exe")
args = parser.parse_args()
OUT = ROOT / "build" / ("qa-pi141-exe" if args.exe else "qa-pi141") / time.strftime("%Y%m%d-%H%M%S")
DATA = OUT / "data"
DATA.mkdir(parents=True)
os.environ["FREE_ALBUM_DATA"] = str(DATA)
sys.path.insert(0, str(ROOT))
import pymupdf
from playwright.sync_api import sync_playwright

from server import db, quote_pdf
from server import export_locale as L

conn = db.connect()
with db.transaction(conn):
    aid = db.create_album(conn, "SAMPLE2027", "CNY", 0)
    seller = db.create_profile(conn, name="Sales Team", company="SAMPLE LIGHTING CO., LTD.", address="No. 20 Industrial Road, Baiyun District, Guangzhou, Guangdong, China", phone="+86 13800138000", email="sales@example.test", bank_name="Example Commercial Bank", bank_account_name="SAMPLE LIGHTING CO., LTD.", bank_account="123456789012", bank_swift="EXAMPLE8")
    seller2 = db.create_profile(conn, name="Export Team", company="Second Lighting Co., Ltd.", address="Second company address", phone="+86 200000")
    pid = db.create_product(conn, aid, "Y220", name="汽车大灯 Y220", spec={"功率":"60W", "流明":"6000lm", "色温":"6000K", "电压":"DC9-36V"}, price_base_cents=4000)
    sid = db.create_selection(conn, aid, title="PI 2026", customer="Alice", profile_id=seller["id"])
    db.add_selection_item(conn, sid, pid, qty=250)
    db.update_selection(conn, sid, discount_cents=1600, freight_cents=800, tax_percent=10, installments=[{"label":"Deposit", "percent":30}, {"label":"Balance", "percent":70}])
conn.close()
with socket.socket() as sock:
    sock.bind(("127.0.0.1",0)); port = sock.getsockname()[1]
os.environ["FREE_ALBUM_PORT"] = str(port)
log = (OUT / "server.log").open("w",encoding="utf-8")
command = [args.exe] if args.exe else [sys.executable,"-m","uvicorn","server.fx_api:app","--host","127.0.0.1","--port",str(port)]
server = subprocess.Popen(command, cwd=ROOT, env=os.environ, stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
url = f"http://127.0.0.1:{port}"


def api(path, data=None, method=None, raw=False):
    req = urllib.request.Request(url+path, data=json.dumps(data).encode("utf-8") if data is not None else None, headers={"Content-Type":"application/json"}, method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req,timeout=80) as response:
        body = response.read()
    return body if raw else json.loads(body)


try:
    for _ in range(160):
        try:
            health=api("/api/health");break
        except (OSError, ValueError):
            if server.poll() is not None: raise RuntimeError("Server exited")
            time.sleep(.25)
    else: raise RuntimeError("Server did not start")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(quote_pdf.browser_executable()),headless=True,args=["--disable-background-networking"])
        page = browser.new_page(viewport={"width":1580,"height":1080},device_scale_factor=1)
        errors, remote = [], []
        page.on("pageerror",lambda err: errors.append(str(err)))
        page.on("request",lambda request: remote.append(request.url) if request.url.startswith("http") and not request.url.startswith(url) else None)
        page.goto(url+"/app")
        page.wait_for_function("typeof PI141 !== 'undefined' && typeof F140 !== 'undefined'")
        page.wait_for_function("aid=>ALBUMS.some(a=>a.id===aid)",arg=aid)
        page.evaluate("async (aid)=>{openAlbum(aid);await loadProducts(aid);go('select');}",aid)
        page.wait_for_function("sid=>SEL.sid===sid && document.getElementById('piDate').value.length===10",arg=sid)
        page.locator("#piOrderNo").fill("PI-2026-001")
        values={"company":"ACME Imports Ltd.","address":"123 Commerce Street, New York, NY, USA","phone":"+1 555 0100","email":"alice@example.test","trade_terms":"FOB Guangzhou","payment_terms":"T/T 30% deposit, 70% before shipment","bank_info":"Banking details confirmed by both parties"}
        for key,value in values.items():
            page.locator("#piCustomer_"+key).fill(value)
        page.evaluate("PI141.save()")
        page.wait_for_function("SEL.data.order.customer_info.company==='ACME Imports Ltd.'")
        page.wait_for_function("!PI141.pending")
        assert page.evaluate("SEL.data.order.customer_info") == values
        page.locator("#selProfile").select_option(str(seller2["id"]))
        page.wait_for_function("document.getElementById('piSellerPreview').textContent.includes('Second Lighting')")
        page.locator("#selProfile").select_option(str(seller["id"]))
        page.wait_for_function("document.getElementById('piSellerPreview').textContent.includes('SAMPLE LIGHTING')")
        page.locator("#selCurrency").select_option("USD")
        page.locator("#piManualRate").fill("8")
        page.locator("#piConvertBtn").click()
        page.wait_for_function("SEL.data.currency==='USD'")
        assert page.evaluate("SEL.data.items[0].unit_price_cents")==500
        assert page.evaluate("SEL.data.total_cents")==137390
        page.locator("#piLanguage").select_option("en")
        page.wait_for_function("SEL.data.order.language==='en'")
        page.screenshot(path=str(OUT/"order-ui.png"),full_page=True)
        # Unknown source text leads to an editable review rather than mixed output.
        page.locator("#selNote").fill("客户首批测试订单")
        page.evaluate("PI141.save()")
        page.evaluate("PI141.reviewSelection()")
        page.wait_for_selector(".pi-translation")
        for el in page.locator(".pi-translation").all():
            el.fill("Initial customer test order")
        page.locator("#piDialog").get_by_role("button",name="保存译文并继续").click()
        page.wait_for_function("!document.getElementById('piDialog').open")
        assert api("/api/exports/review",{"selection_id":sid,"language":"en"})["ready"]
        # Preview includes the browser's real print action and all common data.
        page.evaluate("PI141.preview()")
        frame = page.frame_locator("#piPreview")
        frame.get_by_role("button",name="Print / Save as PDF").wait_for()
        frame.locator(".param-row").wait_for()
        text = frame.locator("body").inner_text()
        assert not L.CJK.search(text),text
        assert "SAMPLE LIGHTING" in text and "ACME Imports" in text and "60W" in text and "6000lm" in text
        assert "$5.00" in text and "$1,373.90" in text
        page.screenshot(path=str(OUT/"pi-preview-ui.png"))
        # Trigger the actual print button while intercepting only the OS dialog.
        frame.locator("body").evaluate("()=>{window.__printed=false;window.print=()=>{window.__printed=true;};}")
        frame.get_by_role("button",name="Print / Save as PDF").click()
        assert frame.locator("body").evaluate("()=>window.__printed")
        page.evaluate("PI141.close()")
        with page.expect_download() as downloaded:
            page.evaluate("PI141.html()")
        downloaded.value.save_as(str(OUT/"customer-pi.html"))
        with page.expect_download(timeout=70000) as downloaded:
            page.evaluate("PI141.pdf()")
        downloaded.value.save_as(str(OUT/"customer-pi.pdf"))
        # Selection long image retains locale/currency even through byte download.
        result = api(f"/api/selections/{sid}/card",{"lang":"en","theme":"light"})
        (OUT/"customer-pi.png").write_bytes(api(result["download_url"],raw=True))
        # Product sharing: choose language + currency in the actual dialog.
        page.evaluate("pid=>shareCard(pid)",pid)
        page.locator("#piProductLang").select_option("en")
        page.locator("#piProductCurrency").select_option("USD")
        # Product card conversion intentionally uses the synced global snapshot.
        (DATA/"fx_latest.json").write_text(json.dumps({"rows":[{"name":"美元","cash_buy":800}],"fetched_at":"2026-11-26"}),encoding="utf-8")
        page.locator("#piDialog").get_by_role("button",name="校对并生成分享图").click()
        page.wait_for_function("CARD_LAST && CARD_REQ.body.lang==='en' && CARD_REQ.body.currency==='USD'",timeout=30000)
        image_url = page.evaluate("CARD_LAST.download_url")
        (OUT/"product-en-usd.png").write_bytes(api(image_url,raw=True))
        assert "lang=en" in image_url and "currency=USD" in image_url
        page.evaluate("if(typeof closeDlg==='function')closeDlg('mCard')")
        assert not errors,errors
        assert not remote,remote
        browser.close()
    with pymupdf.open(OUT/"customer-pi.pdf") as document:
        content="\n".join(p.get_text() for p in document)
        assert not L.CJK.search(content),content
        assert "1172972274" not in content and "Pan Junjie" not in content and "潘俊杰" not in content
        for text in ("PROFORMA INVOICE", "PI-2026-001", "SAMPLE LIGHTING", "Guangzhou", "ACME Imports", "60W", "6000lm", "5.00", "1,373.90", "412.17", "961.73", "T/T 30% deposit", "123456789012"):
            assert text in content,text
        for n, pdfpage in enumerate(document):
            pdfpage.get_pixmap(matrix=pymupdf.Matrix(1.3,1.3)).save(OUT/f"pdf-page-{n+1}.png")
        pages=len(document)
    # A longer PI exercises real print pagination, paired parameter rows and
    # the single totals block. It has its own order and leaves the UI case intact.
    long_order = api(f"/api/albums/{aid}/selections", {"customer":"Pagination test", "profile_id":seller["id"]})["order"]["id"]
    api(f"/api/selections/{long_order}", {"language":"en", "order_no":"PI-PAGES"}, method="PATCH")
    markers = []
    for n in range(1, 19):
        marker = f"SPEC-{n:02d}"
        product = api(f"/api/albums/{aid}/products", {"sku":f"PAGE-{n:02d}", "name":f"Pagination lamp {n:02d}", "price_base_cents":4000,
            "spec":{"Power":"60W", "Lumens":"6000lm", "Details":marker + " Aluminum alloy housing. " * 8}})["product"]
        api(f"/api/selections/{long_order}/items", {"product_id":product["id"], "qty":1})
        markers.append((f"PAGE-{n:02d}", marker))
    pdf = api(f"/api/selections/{long_order}/pdf?lang=en", raw=True)
    (OUT/"multipage-pi.pdf").write_bytes(pdf)
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        texts = [page.get_text() for page in document]
        assert len(texts) >= 3
        for sku, marker in markers:
            matches = [text for text in texts if marker in text]
            assert len(matches) == 1 and sku in matches[0], (sku, marker)
            assert "Unit price" in matches[0], "Missing repeated column header"
        assert sum(text.count("720.00") for text in texts) == 2  # Subtotal and total, once each.
        for n in (0, len(document)//2, len(document)-1):
            document[n].get_pixmap(matrix=pymupdf.Matrix(1.3,1.3)).save(OUT/f"multipage-{n+1}.png")
        long_pages = len(document)
    (OUT/"result.json").write_text(json.dumps({"ok":True,"frozen":bool(args.exe),"version":api('/api/desktop/info')["version"],"currency":"USD","unitCents":500,"totalCents":137390,"pdfPages":pages,"multipagePages":long_pages,"parameterRows":len(markers),"pageErrors":errors,"remoteRequests":remote,"sourceFieldsPreserved":True,"companySelection":True,"translationReview":True,"printAction":True},indent=2),encoding="utf-8")
    print(json.dumps({"ok":True,"evidence":str(OUT)},ensure_ascii=False))
finally:
    server.terminate()
    try: server.wait(timeout=10)
    except subprocess.TimeoutExpired: server.kill()
    log.close()
