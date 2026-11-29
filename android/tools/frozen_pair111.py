"""Generate an emulator test QR from the independently built desktop EXE."""
import json
from pathlib import Path
from urllib.request import Request, urlopen
import segno

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/interop111'
req = Request('http://127.0.0.1:18711/api/desktop/sync/start', method='POST')
with urlopen(req, timeout=15) as response:
    state = json.load(response)
assert state.get('ok') and state.get('running'), 'Packaged desktop sync failed'
payload = state['payload']
decoded = json.loads(payload)
OUT.joinpath('frozen-pair.json').write_text(payload, encoding='utf-8')
OUT.joinpath('frozen-pair.svg').write_text(state['qr_svg'], encoding='utf-8')
segno.make(payload, error='m').save(str(OUT / 'frozen-pair.png'), scale=8, border=4)
print(json.dumps({'ok': True, 'host': decoded['h'], 'port': decoded['p'],
                  'qr': str(OUT / 'frozen-pair.png')}, ensure_ascii=False))
