from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
p=ROOT/'prototype/pi141.js'
s=p.read_text(encoding='utf-8')
s=s.replace("if(el && document.activeElement!==el)","if(el && !P.pending && document.activeElement!==el)")
old="P.queue=P.queue.catch(function(){}).then(async function(){var j=await P.api('/api/selections/'+sid,'PATCH',body);if(SEL.sid===sid){SEL.data=j;P.fill();$('piSaveStatus').textContent='已保存 · '+new Date().toLocaleTimeString();}return j;});return P.queue;"
new="P.pending=(P.pending||0)+1;P.queue=P.queue.catch(function(){}).then(async function(){try{var j=await P.api('/api/selections/'+sid,'PATCH',body);if(SEL.sid===sid){SEL.data=j;$('piSaveStatus').textContent='已保存 · '+new Date().toLocaleTimeString();}P.pending--;if(!P.pending&&SEL.sid===sid)P.fill();return j;}catch(e){P.pending--;throw e;}});return P.queue;"
assert old in s
s=s.replace(old,new,1)
p.write_text(s,encoding='utf-8')
p=ROOT/'server/card.py';s=p.read_text(encoding='utf-8')
s=s.replace('h += 24 + len(rows) * SPEC_ROW_H + 12', 'h += 24 + sum(row[2] for row in _product_spec_layout(rows, inner_w)[1]) + 12',1)
start=s.index('        f_k = _font(24)\n',s.index('def _paint_body'))
end=s.index('        y += 12',start)
s=s[:start]+'''        f_k = _font(24)
        f_v = _font(24)
        label_w, layout = _product_spec_layout(rows, inner_w)
        for i, (keys, values, row_h) in enumerate(layout):
            if i % 2 == 0:
                _round_rect(draw, (PAD, y - 6, PAD + inner_w, y + row_h - 12), 10, fill=C["card_2"])
            for j, text in enumerate(keys):
                draw.text((PAD + 16, y + 4 + j * 30), text, font=f_k, fill=C["text_2"])
            for j, text in enumerate(values):
                draw.text((PAD + label_w, y + 4 + j * 30), text, font=f_v, fill=C["text"])
            y += row_h
'''+s[end:]
s=s.replace('    return max(bottom_l, bottom_r)\n', '    elif bank:\n        bottom_l = col(bank, left, colw, "收款信息")\n    return max(bottom_l, bottom_r)\n',1)
s=s.replace('            (_contact_line(profile), 18, False)]', '            (_contact_line(profile), 18, False),\n            (profile.get("email", ""), 18, False)]')
s+='''

def _product_spec_layout(rows, inner_w):
    draw = _tmp_draw()
    label_w = min(int(inner_w * .48), max([SPEC_LABEL_W] + [_tw(draw, tr(k), _font(24)) + 48 for k, _ in rows]))
    layout = []
    for key, value in rows:
        keys = _wrap(draw, tr(key), _font(24), label_w - 32)
        values = _wrap(draw, tr(value), _font(24), inner_w - label_w - 32)
        layout.append((keys, values, max(SPEC_ROW_H, max(len(keys), len(values)) * 30 + 16)))
    return label_w, layout
'''
p.write_text(s,encoding='utf-8')
p=ROOT/'server/quote.py';s=p.read_text(encoding='utf-8')
s=s.replace('.clauses{margin-top:18px;', '.clauses{break-inside:avoid;page-break-inside:avoid;margin-top:18px;',1)
s=s.replace('tfoot td{padding:13px 10px;font-size:13px;border-top:2px solid #1d1d1f}', 'tfoot td{padding:7px 10px;font-size:13px;border-top:1px solid #e5e5ea}',1)
s=s.replace('.customer-row{{display:flex;', '.hd{{gap:18px}}\n.customer-row{{display:flex;',1)
p.write_text(s,encoding='utf-8')
print('Visual and form-save repairs applied')
