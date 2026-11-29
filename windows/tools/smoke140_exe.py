"""Validate the frozen desktop's new routes, real PDF engine and offline files."""
import argparse
import io
import json
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import uuid


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--url',required=True)
    parser.add_argument('--out',required=True)
    args=parser.parse_args()
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    def api(path,method='GET',data=None,raw=False):
        request=urllib.request.Request(args.url+path,data=json.dumps(data).encode('utf8') if data is not None else None,
            headers={'Content-Type':'application/json'},method=method)
        with urllib.request.urlopen(request,timeout=65) as response:
            value=response.read()
        return value if raw else json.loads(value)
    def upload(path, filename, payload, **fields):
        boundary = 'archive-smoke-' + uuid.uuid4().hex
        body = b''
        for key, value in fields.items():
            body += (f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n').encode('utf-8')
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode('utf-8')
        body += payload + f'\r\n--{boundary}--\r\n'.encode('ascii')
        request = urllib.request.Request(args.url + path, data=body, method='POST',
            headers={'Content-Type': 'multipart/form-data; boundary=' + boundary})
        with urllib.request.urlopen(request, timeout=65) as response:
            return json.loads(response.read())
    info=api('/api/desktop/info')
    assert info['schemaVersion']==2 and info['buildDate']!='开发环境'
    for asset in ('features140.js','features140.css','comparison.js','comparison.css','customers.js','customers.css'):
        assert len(api('/'+asset,raw=True))>1000
    aid=api('/api/albums','POST',dict(name='Frozen smoke',base_currency='CNY',rule_percent=10))['album']['id']
    pid=api(f'/api/albums/{aid}/products','POST',dict(sku='SMOKE-140',name='桌面成品验收',spec={'电压':'12V'}))['product']['id']
    vid=api(f'/api/products/{pid}/variants','POST',dict(code='H7',price_base_cents=12800))['variant']['id']
    sid=api(f'/api/albums/{aid}/selections','POST',dict(customer='PDF 验收客户'))['order']['id']
    api(f'/api/selections/{sid}/items','POST',dict(product_id=pid,variant_id=vid,qty=2))
    api(f'/api/products/{pid}/pricing','PATCH',dict(pricing_mode='lump_sum',lump_type='fixed',lump_price_cents=32000))
    detail=api(f'/api/selections/{sid}/items','POST',dict(product_id=pid,qty=3))
    assert detail['total_cents']==133760 and len(detail['items'])==2
    pdf=api(f'/api/selections/{sid}/pdf',raw=True)
    assert pdf.startswith(b'%PDF-')
    (out/'frozen-quotation.pdf').write_bytes(pdf)
    import pymupdf
    with pymupdf.open(stream=pdf,filetype='pdf') as document:
        content=''.join(page.get_text() for page in document)
        assert info['author']['name'] and info['author']['contact']
        assert '潘俊杰' not in content and '1172972274' not in content
        assert '1,337.60' in content
        document[0].get_pixmap(matrix=pymupdf.Matrix(1.3,1.3)).save(out/'frozen-quotation.png')
    archive=api(f'/api/albums/{aid}/catalogue',raw=True)
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        manifest=json.loads(z.read('manifest.json'));report=json.loads(z.read('price_report.json'))
        assert manifest['appVersion']==info['version'] and manifest['schemaVersion']==2
        assert json.loads(z.read('tags.json'))
    report['products'][0]['variants'][0]['price_cents']=19900
    api(f'/api/variants/{vid}','PATCH',dict(price_base_cents=15000))
    review=api('/api/desktop/price-report/preview','POST',report)
    assert len(review['changes'])==1 and review['changes'][0]['conflict']
    payload=dict(report=report,resolutions={},expectedFingerprint=review['expectedFingerprint'])
    try:
        api('/api/desktop/price-report/apply','POST',payload)
        raise AssertionError('Conflict was automatically written')
    except urllib.error.HTTPError as exc:
        assert exc.code==400
    payload['resolutions']={review['changes'][0]['key']:'mobile'}
    assert api('/api/desktop/price-report/apply','POST',payload)['changes']==1
    api('/api/desktop/price-report/undo','POST',{})
    restored=api(f'/api/albums/{aid}/prices')['products'][0]
    assert restored['variants'][0]['price_base_cents']==15000 and restored['variants'][0]['price_override_cents'] is None
    assert restored['spec']=={'电压':'12V'}
    result=api(f'/api/albums/{aid}/search?q='+urllib.parse.quote('12V H7'))
    assert result['count']==1 and result['products'][0]['price_text']=='¥352.00'
    # New comparison module and static files must work from the frozen EXE too.
    other=api(f'/api/albums/{aid}/products','POST',dict(sku='COMPARE-OTHER',spec={'电压':'24V','功率':'50W'}))['product']['id']
    tags=api('/api/param-tags')['tags']
    voltage=next(t['id'] for t in tags if t['name']=='电压')
    power=next(t['id'] for t in tags if t['name']=='功率')
    api(f'/api/products/{pid}/params','POST',dict(tag_id=power,value='100W'))
    one=api('/api/desktop/product-comparison','POST',dict(productIds=[pid,other],rankTagIds=[voltage]))
    assert one['sortedColumns'] and [p['id'] for p in one['products']]==[other,pid]
    two=api('/api/desktop/product-comparison','POST',dict(productIds=[pid,other],rankTagIds=[voltage,power]))
    assert not two['sortedColumns'] and [p['id'] for p in two['products']]==[pid,other]
    winners={r['name']:[c['productId'] for c in r['cells'] if c['winner']] for r in two['rows']}
    assert winners=={'功率':[pid],'电压':[other]}
    # Bulk quote entry remains editable; switching to individual clears both sources.
    preview=api(f'/api/products/{pid}/variant-pricing')
    uniform=api(f'/api/products/{pid}/variant-pricing','POST',dict(mode='uniform',price_cents=5000,expectedFingerprint=preview['expectedFingerprint']))
    assert uniform['product']['variants'][0]['price_base_cents']==5000
    assert uniform['product']['variants'][0]['price_override_cents'] is None
    api(f'/api/variants/{vid}','PATCH',dict(price_base_cents=5500))
    assert api(f'/api/products/{pid}')['product']['variants'][0]['price_base_cents']==5500
    preview=api(f'/api/products/{pid}/variant-pricing')
    individual=api(f'/api/products/{pid}/variant-pricing','POST',dict(mode='individual',expectedFingerprint=preview['expectedFingerprint']))
    assert individual['product']['unpriced']
    assert individual['product']['variants'][0]['price_base_cents'] is None
    assert individual['product']['price_base_cents'] is None
    assert api(f'/api/selections/{sid}')['total_cents']==detail['total_cents']
    # Full colleague archive must work inside the frozen module graph too.
    from PIL import Image
    fixture = io.BytesIO()
    Image.new('RGBA', (80, 40), (80, 120, 160, 40)).save(fixture, 'PNG')
    for kind in ('cover', 'logo', 'custlogo'):
        upload(f'/api/albums/{aid}/{kind}', kind + '.png', fixture.getvalue())
    upload(f'/api/albums/{aid}/images/single', 'product.png', fixture.getvalue(), product_id=pid)
    api(f'/api/variants/{vid}', 'PATCH', dict(price_base_cents=6723, price_override_cents=7000))
    full_summary = api(f'/api/albums/{aid}/full-archive/summary')
    assert full_summary['counts']['products'] == 2 and full_summary['counts']['images'] == 1
    full_archive = api(f'/api/albums/{aid}/full-archive', raw=True)
    (out / 'frozen-full-album.zip').write_bytes(full_archive)
    with zipfile.ZipFile(io.BytesIO(full_archive)) as z:
        full_manifest = json.loads(z.read('album-archive.json'))
        full_records = json.loads(z.read('records.json'))
        assert full_manifest['appVersion'] == info['version']
        assert full_manifest['format'] == 'jerry-free-album/full'
        assert full_manifest['counts']['selection_items'] == 2
    imported = upload('/api/packs/unpack', 'full-album.zip', full_archive)
    assert imported['ok'] and imported['archiveFormat'] == 'jerry-free-album/full'
    restored_aid = imported['album_id']
    prices = api(f'/api/albums/{restored_aid}/prices')['products']
    restored = next(p for p in prices if p['sku'] == 'SMOKE-140')
    assert restored['spec'] == {'电压': '12V', '功率': '100W'}
    assert restored['variants'][0]['price_base_cents'] == 6723
    assert restored['variants'][0]['price_override_cents'] == 7000
    assert restored['lump_price_cents'] == 32000
    for kind in ('cover', 'logo', 'custlogo'):
        assert api(f'/api/albums/{restored_aid}/{kind}/view', raw=True) == api(f'/api/albums/{aid}/{kind}/view', raw=True)
    restored_sid = imported['idMap']['selection_orders'][str(sid)]
    assert api(f'/api/selections/{restored_sid}')['total_cents'] == detail['total_cents']
    # Keep the old no-manifest HTML DATA path in the actual EXE.
    legacy = io.BytesIO()
    old_data = dict(album=dict(name='Legacy no-manifest', base_currency='CNY'), products=[
        dict(sku='OLD-1', spec={'旧参数': 'DC9-36V'}, price_cents=3600, variants=[
            dict(code='H3', price_cents=4000), dict(code='H7', price_cents=None)])])
    with zipfile.ZipFile(legacy, 'w') as z:
        z.writestr('Legacy/index.html', 'var DATA = ' + json.dumps(old_data) + ';')
    old = upload('/api/packs/unpack', 'legacy.zip', legacy.getvalue())
    assert old['ok'] and old['products'] == 1 and old['variants'] == 2
    old_prices = api(f'/api/albums/{old["album_id"]}/prices')['products'][0]
    assert old_prices['spec']['旧参数'] == 'DC9-36V'
    assert [v['price_base_cents'] for v in old_prices['variants']] == [4000, None]
    # Customer files preserve PI snapshots and create a separate order when copying.
    customer=api('/api/customers','POST',dict(name='Ledger smoke',company='Ledger Co',phone='+1 555 0100',language='en'))['customer']
    customer_order=api(f'/api/customers/{customer["id"]}/orders','POST',dict(album_id=aid,title='Customer ledger smoke'))
    customer_sid=customer_order['order']['id']
    customer_order=api(f'/api/selections/{customer_sid}/items','POST',dict(product_id=pid,variant_id=vid,qty=2))
    copied=api(f'/api/selections/{customer_sid}/copy','POST',{})
    assert copied['order']['id'] != customer_sid
    assert copied['order']['customer_id'] == customer['id']
    assert copied['order']['source_order_no'] == customer_order['order']['no']
    assert copied['total_cents'] == customer_order['total_cents']
    assert copied['items'][0]['id'] != customer_order['items'][0]['id']
    previous=api(f'/api/albums/{aid}/selections','POST',dict(customer='Legacy buyer'))
    legacy_sid=previous['order']['id']
    before_legacy=api(f'/api/selections/{legacy_sid}')
    api(f'/api/customers/{customer["id"]}/link-orders','POST',dict(order_ids=[legacy_sid]))
    after_legacy=api(f'/api/selections/{legacy_sid}')
    assert after_legacy['order']['customer_id'] == customer['id']
    assert after_legacy['order']['customer'] == before_legacy['order']['customer']
    ledger=api(f'/api/customers/{customer["id"]}')
    history=api(f'/api/customers/{customer["id"]}/orders')
    assert ledger['summary']['order_count'] == 3 and history['total'] == 3
    assert any(row['id'] == customer_sid for row in history['orders'])
    customer_archive=api(f'/api/albums/{aid}/full-archive',raw=True)
    with zipfile.ZipFile(io.BytesIO(customer_archive)) as z:
        customer_records=json.loads(z.read('records.json'))
        assert len(customer_records['customers']) == 1
        assert len(customer_records['selection_orders']) == 4
    customer_import=upload('/api/packs/unpack','customer-full-album.zip',customer_archive)
    assert customer_import['ok']
    restored_customer_id=customer_import['idMap']['customers'][str(customer['id'])]
    restored_ledger=api(f'/api/customers/{restored_customer_id}')
    restored_history=api(f'/api/customers/{restored_customer_id}/orders')
    assert restored_ledger['customer']['company'] == 'Ledger Co'
    assert restored_ledger['summary']['order_count'] == 3 and restored_history['total'] == 3
    # Cross-album selection, grouping and all customer exports in the actual EXE.
    assert b'f140BrowseGrid' in api('/features140.js', raw=True)
    assert b'f140PreviewSize' in api('/features140.js', raw=True)
    packaging=api('/api/albums','POST',dict(name='Packaging smoke',base_currency='CNY',rule_percent=20))['album']['id']
    box=api(f'/api/albums/{packaging}/products','POST',dict(sku='BOX-146',name='Packaging box',price_base_cents=1000,spec={'Material':'Paper'}))['product']['id']
    upload(f'/api/albums/{packaging}/images/single', 'box.png', fixture.getvalue(), product_id=box)
    mixed=api(f'/api/albums/{aid}/selections','POST',dict(title='Cross-album smoke'))['order']['id']
    api(f'/api/selections/{mixed}/items','POST',dict(product_id=pid,variant_id=vid,qty=1))
    combined=api(f'/api/selections/{mixed}/items','POST',dict(product_id=box,qty=2))
    assert combined['items'][1]['source_album_id']==packaging
    assert combined['items'][1]['unit_price_cents']==1200
    item_ids=[it['id'] for it in combined['items']]
    combined=api(f'/api/selections/{mixed}/bind','POST',dict(item_ids=item_ids))
    assert len({it['binding_group_id'] for it in combined['items']})==1
    assert combined['items'][0]['binding_group_id'] is not None
    combined_total=combined['total_cents']
    markup=api(f'/api/selections/{mixed}/share/file',raw=True).decode('utf8')
    assert '绑定组合 1' in markup and 'Paper' in markup
    mixed_pdf=api(f'/api/selections/{mixed}/pdf',raw=True)
    (out/'frozen-bound-quotation.pdf').write_bytes(mixed_pdf)
    with pymupdf.open(stream=mixed_pdf,filetype='pdf') as document:
        content=''.join(page.get_text() for page in document)
        assert '绑定组合 1' in content and 'Paper' in content
        document[0].get_pixmap(matrix=pymupdf.Matrix(1.3,1.3)).save(out/'frozen-bound-quotation.png')
    assert api(f'/api/selections/{mixed}/sheet','POST')['ok']
    assert api(f'/api/selections/{mixed}/card','POST',{})['ok']
    mixed_copy=api(f'/api/selections/{mixed}/copy','POST',{})
    assert mixed_copy['total_cents']==combined_total
    assert sum(it['binding_group_id'] is not None for it in mixed_copy['items'])==2
    cross_archive=api(f'/api/albums/{aid}/full-archive',raw=True)
    cross_restore=upload('/api/packs/unpack','cross-album.zip',cross_archive)
    restored_order=cross_restore['idMap']['selection_orders'][str(mixed)]
    restored_mixed=api(f'/api/selections/{restored_order}')
    assert restored_mixed['total_cents']==combined_total
    assert len({it['source_album_id'] for it in restored_mixed['items']})==2
    assert sum(it['binding_group_id'] is not None for it in restored_mixed['items'])==2
    released=api(f'/api/selections/{mixed}/bind','POST',dict(action='unbind',item_ids=item_ids))
    assert all(it['binding_group_id'] is None for it in released['items'])
    assert released['total_cents']==combined_total
    summary=dict(ok=True,version=info['version'],buildDate=info['buildDate'],databaseSchema=info['databaseSchemaVersion'],
        pdfTextVerified=True,quoteTotalCents=detail['total_cents'],priceConflictBlocked=True,priceUndoVerified=True,
        comparisonSingleSortVerified=True,comparisonMultipleRowsVerified=True,variantPricingActionsVerified=True,
        fullArchiveRoundtripVerified=True,fullArchiveBrandingVerified=True,fullArchiveSnapshotsVerified=True,
        customerHistoryVerified=True,customerOrderCopyVerified=True,customerLegacyLinkVerified=True,customerArchiveRoundtripVerified=True,
        legacyNoManifestZipVerified=True,crossAlbumSelectionVerified=True,bindingExportsVerified=True,
        bindingCopyAndArchiveVerified=True,bindingReleaseVerified=True)
    (out/'result.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=True))


if __name__=='__main__':
    main()
