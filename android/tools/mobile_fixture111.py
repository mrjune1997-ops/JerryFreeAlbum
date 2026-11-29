"""Isolated, synthetic desktop service for emulator acceptance. Never uses the user's DB."""
import base64
import io
import json
import os
import sys
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'build' / 'interop111'
DATA.mkdir(parents=True, exist_ok=True)
os.environ['FREE_ALBUM_DATA'] = str(DATA / 'data')
sys.path.insert(0, str(ROOT.parent / 'windows'))
from server import db, images, branding, mobile_api, sync_server
from PIL import Image, ImageDraw
from fastapi import Request
import uvicorn

def seed():
    conn = db.connect()
    if conn.execute('SELECT COUNT(*) FROM albums').fetchone()[0]:
        conn.close()
        return
    with db.transaction(conn):
        aid = db.create_album(conn, '手机联调画册 · 封面与 PI', 'CNY', 10)
        for i in range(6):
            pid = db.create_product(conn, aid, f'LED-{i+1}', f'车灯产品 {i+1} · 长名称换行验证', price_base_cents=12800+i*2000,
                spec={'电压':'12V','色温':'6000K','功率':f'{50+i*10}W'}, category='车灯' if i<4 else '投光灯')
            if i == 0:
                db.create_variant(conn, pid, 'H7', name='标准版', price_base_cents=12800)
                db.create_variant(conn, pid, 'H4', name='待报价型号', price_base_cents=None)
            image = Image.new('RGB', (600, 600), (25+i*16, 85, 150+i*10))
            ImageDraw.Draw(image).text((200, 280), f'LED {i+1}', fill='white', stroke_width=2)
            stream = io.BytesIO(); image.save(stream, 'JPEG'); data = stream.getvalue()
            stored=f'fixture-{i}'; folder=images.album_dir(aid); folder.mkdir(parents=True, exist_ok=True)
            (folder/f'{stored}_v.jpg').write_bytes(data); (folder/f'{stored}_t.jpg').write_bytes(data)
            db.add_image(conn,aid,pid,f'{stored}.jpg',stored,'.jpg',600,600,len(data))
        for kind,color in [('cover',(20,55,90)),('logo',(20,130,80)),('custlogo',(170,80,40))]:
            image=Image.new('RGB',(600,600),color); ImageDraw.Draw(image).text((220,280),kind.upper(),fill='white')
            stream=io.BytesIO(); image.save(stream,'PNG')
            info=branding.save(aid,kind+'.png',stream.getvalue(),kind)
            db.set_album_asset(conn,aid,kind,info['stored'],info['filename'])
        sid=db.create_selection(conn,aid,'PI 手机验收','测试客户','备注：以电脑端报价为准')
        pid=conn.execute('SELECT id FROM products ORDER BY id LIMIT 1').fetchone()[0]
        vid=conn.execute('SELECT id FROM product_variants ORDER BY id LIMIT 1').fetchone()[0]
        db.add_selection_item(conn,sid,pid,variant_id=vid,qty=7,discount_percent=12.5)
        db.update_selection(conn,sid,order_no='PI-MOBILE-111',order_date='2026-11-29',freight_cents=5500,tax_percent=5,deposit_percent=30)
    conn.close()

def fresh_qr():
    token=mobile_api.session_open()['pair_token']
    payload=sync_server.pair_payload(token,18999)
    raw=json.dumps(payload,ensure_ascii=False,separators=(',',':'))
    png=base64.b64decode(sync_server.qr_data_uri(raw).split(',',1)[1])
    (DATA/'pair.png').write_bytes(png)
    (DATA/'pair.json').write_text(raw,encoding='utf-8')
    resources=ROOT/'app/src/test/resources/mobile111'; resources.mkdir(parents=True,exist_ok=True)
    (resources/'desktop-qr.png').write_bytes(png)
    (resources/'desktop-qr.json').write_text(raw,encoding='utf-8')
    image=Image.open(io.BytesIO(png)).convert('RGB')
    (resources/'desktop-qr.argb').write_bytes(struct.pack('>ii',image.width,image.height)+b''.join(struct.pack('>I',0xff000000 | r<<16 | g<<8 | b) for r,g,b in image.getdata()))
    return {'ok':True,'host':payload['h'],'port':payload['p'],'token':token}

if __name__ == '__main__':
    seed()
    app=sync_server.build_app()
    @app.post('/fixture/qr')
    def new_qr(request: Request):
        if request.client.host not in ('127.0.0.1','::1'): return {'ok':False}
        return fresh_qr()
    fresh_qr()
    print('Fixture ready on port 18999, data='+str(DATA),flush=True)
    uvicorn.run(app,host='0.0.0.0',port=18999,log_level='warning',access_log=False)
