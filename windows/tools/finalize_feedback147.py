"""Audit the tested feedback release and record checksums without changing packages."""
from pathlib import Path
import hashlib
import json
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / 'release-feedback-147-final'
ANDROID = Path('G:/jfa-feedback147')

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

tests = dict(tests=0, failures=0, errors=0, skipped=0)
for path in (ANDROID / 'app/build/test-results/testDebugUnitTest').glob('TEST-*.xml'):
    node = ET.parse(path).getroot()
    for key in tests:
        tests[key] += int(node.attrib.get(key, 0))
assert tests == dict(tests=125, failures=0, errors=0, skipped=0), tests
assert '912 passed' in (ROOT / 'build/pytest.log').read_text('utf-8')
for log in ('feedback-frozen-features.log', 'feedback-frozen-pi.log'):
    assert json.loads((ROOT / 'build' / log).read_text('utf-8').strip())['ok']

ui = ET.parse(ROOT / 'build/android-feedback147/detail-usd.xml').getroot()
texts = [n.attrib.get('text', '') for n in ui.iter('node')]
assert texts.count('$19.56') == 2 and '面议' in texts and 'H7' in texts
assert not (ROOT / 'build/android-feedback147/runtime-errors.log').read_text('utf-8').strip()
metadata = json.loads((ANDROID / 'app/build/outputs/apk/debug/output-metadata.json').read_text('utf-8'))
assert metadata['elements'][0]['versionCode'] == 16
assert metadata['elements'][0]['versionName'] == '1.11.1'

js_hashes = {}
for name in ('feedback.js', 'index.html', 'pi141.js', 'comparison.js', 'comparison.css'):
    original = sha(ROOT / 'prototype' / name)
    for prefix in ('prototype', '_internal/prototype'):
        assert sha(RELEASE / 'JerryFreeAlbum' / prefix / name) == original, name
    js_hashes[name] = original

portable = RELEASE / 'JerryFreeAlbum-1.4.7-portable.zip'
with zipfile.ZipFile(portable) as archive:
    forbidden = [n for n in archive.namelist() if n.lower().endswith(('.db', '.sqlite', '.sqlite3'))]
    assert not forbidden, forbidden
    for name, expected in js_hashes.items():
        entries = [n for n in archive.namelist() if n == 'prototype/' + name or n.endswith('/prototype/' + name)]
        assert len(entries) == 2, (name, entries)
        assert all(hashlib.sha256(archive.read(n)).hexdigest() == expected for n in entries)

apk = RELEASE / 'JerryFreeAlbum-v1.11.1-debug.apk'
assert sha(apk) == sha(ANDROID / 'app/build/outputs/apk/debug/app-debug.apk')
assert sha(apk) == sha(Path('G:/画册/andriod/dist') / apk.name)
files = [RELEASE / 'JerryFreeAlbum-1.4.7-setup.exe', portable, apk]
artifacts = [dict(name=p.name, bytes=p.stat().st_size, sha256=sha(p)) for p in files]
(RELEASE / 'SHA256SUMS.txt').write_text(''.join(f"{p['sha256']}  {p['name']}\n" for p in artifacts), 'utf-8')
result = dict(ok=True, desktopVersion='1.4.7', androidVersion='1.11.1', schema=19,
              serverTests=912, androidTests=tests, frozenFeatureSmoke=True, frozenPISmoke=True,
              emulatorUsdDetail=True, noUserDatabaseInPortable=True, frontendHashes=js_hashes, artifacts=artifacts)
(RELEASE / 'release-verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps(result, ensure_ascii=True))
