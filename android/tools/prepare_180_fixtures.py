"""Generate shared parity fixtures using the actual desktop pricing/parsing modules."""
import json
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
desktop = root.parent / 'windows'
sys.path.insert(0, str(desktop))
from server import pricing, param_values

out = root / 'app/src/test/resources/catalogue180'
out.mkdir(parents=True, exist_ok=True)
tags = [dict(id=k, name=n, aliases=a, unit=u, use_count=1, sort_order=0)
        for k, n, a, u in [('v','电压',['工作电压'],'V'), ('w','瓦数',['功率'],'W'),
                              ('k','色温',[],'K'), ('lm','流明',[],'lm')]]
queries = ['电压','12V','12 v','12伏','电压 12','6000K','5000-6000lm','200以下',
           '100-200元','H7 50W','不存在的词','电压 12 6000K H7','工作电压 24',
           '≥200','≤200','200以上','6000K 50W','H7','50瓦','12伏特','≈12V']
prices = []
for i in range(30):
    mode = 'lump_sum' if i % 3 else 'per_variant'
    kind = ['fixed','range','negotiable'][i % 3]
    p = dict(pricing_mode=mode, lump_type=kind, lump_price_cents=i * 1000,
             lump_min_cents=i*100, lump_max_cents=i*200,
             price_base_cents=10000 if i % 4 else None, price_override_cents=None,
             variants=[dict(price_base_cents=12800,price_override_cents=None),
                       dict(price_base_cents=None,price_override_cents=15800)] if i%2 else [])
    rule = [0,10,-5,0.5][i % 4]
    currency = ['CNY','USD','EUR'][i % 3]
    prices.append(dict(product=p,rule=rule,currency=currency,final=pricing.product_final(p,rule),
                       expected=pricing.format_price(p,rule,currency)))
fixture = dict(tags=tags,queries=[dict(input=q,expected=param_values.parse_query(q,tags)) for q in queries],prices=prices)
(out/'desktop_parity.json').write_text(json.dumps(fixture,ensure_ascii=False,indent=2),encoding='utf-8')
sample = desktop/'build/qa140/data-010813/packs/图册_车灯产品验收_1.4.0_20261126.catalogue'
shutil.copyfile(sample,out/'desktop140.catalogue')
print(f'Generated {len(queries)} query / {len(prices)} price desktop fixtures and real export package.')
