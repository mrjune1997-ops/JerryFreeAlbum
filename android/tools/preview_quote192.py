"""Review the production Kotlin page plan using desktop fonts, not Android PDF execution."""
import argparse
import json
import math
from pathlib import Path
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader
from PIL import Image
from pypdf import PdfReader
import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--plan', type=Path, default=Path('G:/jfa-build192/app/build/validation192/quote-layout.json'))
parser.add_argument('--reference', type=Path, default=ROOT.parent/'windows/release-colleague-140/JerryFreeAlbum/data')
args = parser.parse_args()
out = ROOT/'build/validation192'
out.mkdir(parents=True, exist_ok=True)
data = json.loads(args.plan.read_text(encoding='utf-8'))
assert data['kind'] == 'shared-layout-desktop-preview-not-android-pdf'
pdfmetrics.registerFont(TTFont('CJK', 'C:/Windows/Fonts/msyh.ttc'))
photos = sorted((args.reference/'images').rglob('*_v.jpg'))
logo = next((args.reference/'branding').rglob('logo_*.png'))
assert photos
target = out/'quote-desktop-layout-preview.pdf'
c = Canvas(str(target), pagesize=(595, 842))
c.setTitle('Desktop preview of Android shared PDF plan; not Android PdfDocument output')

def text(value, x, top, size):
    c.setFillColorRGB(.12, .16, .22)
    c.setFont('CJK', size)
    c.drawString(x, 842-top-size, value)

def fit(path, x, top, width, height):
    with Image.open(path) as im:
        w, h = im.size
        scale = min(width/w, height/h)
        draw_w, draw_h = w*scale, h*scale
        c.drawImage(ImageReader(im), x+(width-draw_w)/2, 842-top-(height+draw_h)/2,
                    draw_w, draw_h, mask='auto')

seen = []
for index, rows in enumerate(data['pages']):
    fit(logo, 36, 26, 150, 32)
    # A customer identity fixture exercises the second logo slot, not a real customer.
    text('CUSTOMER', 210, 35, 12)
    text('产品报价单 / PI', 36, 68, 20)
    text('CNY', 490, 80, 10)
    c.setStrokeColorRGB(.8, .8, .8)
    c.line(36, 842-106, 559, 842-106)
    y = data['top']
    for row in rows:
        assert y+row['height'] <= 778
        if row['shaded']:
            c.setFillColorRGB(.965, .973, .985)
            c.rect(36, 842-y-row['height'], 523, row['height'], stroke=0, fill=1)
        media_id = row.get('mediaLineId')
        if media_id:
            if media_id not in seen:
                seen.append(media_id)
            slot = seen.index(media_id)
            top = y+(row['height']-62)/2
            c.setFillColorRGB(1, 1, 1)
            c.rect(43, 842-top-62, 62, 62, stroke=0, fill=1)
            if slot == 3:
                text('暂无图片', 50, top+25, 8)
            else:
                fit(photos[slot % len(photos)], 43, top, 62, 62)
        x = 36
        for lines, width in zip(row['cells'], row['widths']):
            for j, line in enumerate(lines):
                assert pdfmetrics.stringWidth(line, 'CJK', row['size']) <= width-14+1, line
                text(line, x+7, y+7+j*int(math.ceil(row['size']*1.5)), row['size'])
            x += width
        y += row['height']
    c.line(36, 51, 559, 51)
    text(data['footer'], 36, 802, 8)
    text(f'{index+1} / {len(data["pages"])}', 500, 802, 8)
    c.showPage()
c.save()
reader = PdfReader(target)
content = ''.join(page.extract_text() for page in reader.pages)
for phrase in ['潘俊杰', '1172972274', 'H7', '产品图片', '暂无图片', '已定价合计', '未计入合计']:
    assert phrase in content, phrase
for page in reader.pages:
    assert '潘俊杰' in page.extract_text()
    assert len(page.images) > 0
doc = pdfium.PdfDocument(str(target))
for index in range(len(doc)):
    doc[index].render(scale=1.5).to_pil().save(out/f'quote-preview-page-{index+1}.png')
result = dict(kind=data['kind'], pages=len(doc), products=len(seen),
              productPhotos=True, realCatalogueBrandLogo=True,
              customerLogoFixture=True, missingImageFixture=True, deviceValidated=False)
(out/'pdf-preview-validation.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result))
