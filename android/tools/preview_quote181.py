"""Render the shared page plan for desktop QA, not an Android PDF claim."""
import argparse
import json
import math
from pathlib import Path
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from pypdf import PdfReader
import pypdfium2 as pdfium

parser = argparse.ArgumentParser()
parser.add_argument('--plan', type=Path, default=Path('G:/jfa-build181/app/build/validation181/quote-layout.json'))
parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1]/'build/validation181')
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
data = json.loads(args.plan.read_text(encoding='utf-8'))
assert data['kind'] == 'shared-layout-desktop-preview-not-android-pdf'
pdfmetrics.registerFont(TTFont('CJK', 'C:/Windows/Fonts/msyh.ttc'))
target = args.output/'quote-desktop-layout-preview.pdf'
canvas = Canvas(str(target), pagesize=(595,842))
canvas.setTitle('Desktop QA preview of shared quote layout (not Android-rendered)')
def text(value, x, top, size):
    canvas.setFillColorRGB(.12,.16,.22)
    canvas.setFont('CJK',size)
    canvas.drawString(x, 842-top-size, value)
for index, rows in enumerate(data['pages']):
    text('车灯产品报价单',36,26,20)
    text('FREE ALBUM / CNY',36,55,9)
    canvas.setStrokeColorRGB(.8,.8,.8)
    canvas.line(36,842-74,559,842-74)
    x=36
    for label,width in zip(['产品 / 型号','单位','数量','单价','小计'],[210,42,45,112,114]):
        text(label,x+7,80,8); x+=width
    y=100
    for row in rows:
        assert y+row['height']<=778
        if row['shaded']:
            canvas.setFillColorRGB(.965,.973,.985)
            canvas.rect(36,842-y-row['height'],523,row['height'],stroke=0,fill=1)
        x=36
        for lines,width in zip(row['cells'],row['widths']):
            for j,line in enumerate(lines):
                assert pdfmetrics.stringWidth(line,'CJK',row['size']) <= width-14+1, line
                text(line,x+7,y+7+j*int(math.ceil(row['size']*1.5)),row['size'])
            x+=width
        y+=row['height']
    canvas.line(36,51,559,51)
    text(data['footer'],36,802,8)
    text(f'{index+1} / {len(data["pages"])}',500,802,8)
    canvas.showPage()
canvas.save()
reader=PdfReader(target)
content=''.join(page.extract_text() for page in reader.pages)
for page in reader.pages:
    page_text=page.extract_text()
    assert '潘俊杰' in page_text and '1172972274' in page_text
for phrase in ['潘俊杰','1172972274','H7','已定价合计','未计入合计']:
    assert phrase in content, phrase
doc=pdfium.PdfDocument(str(target))
for index in range(len(doc)):
    doc[index].render(scale=1.5).to_pil().save(args.output/f'quote-preview-page-{index+1}.png')
(args.output/'pdf-preview-validation.json').write_text(json.dumps(dict(
    kind=data['kind'], pages=len(doc),textChecked=True,footer=data['footer'],
    deviceValidated=False),ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(dict(pages=len(doc),pdf=str(target),deviceValidated=False),ensure_ascii=True))
