"""Collect verified release evidence without reading any production user data."""
import hashlib
import json
import re
import shutil
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/validation111'
OUT.mkdir(parents=True, exist_ok=True)
DIST = ROOT / 'dist'
BUILD = Path('G:/jfa-build111/app/build')
COMPANION = Path('G:/jfa-desktop-mobile111')
files = [DIST / 'JerryFreeAlbum-v1.11.0-debug.apk',
         DIST / 'JerryFreeAlbum-desktop-1.4.6-mobile111-portable.zip']
artifacts = [{'file': str(p), 'bytes': p.stat().st_size,
              'sha256': hashlib.sha256(p.read_bytes()).hexdigest().upper()} for p in files]
with zipfile.ZipFile(files[0]) as z:
    strings = json.loads(z.read('assets/i18n.json'))['strings']
    assert all('albums.delete_done' in rows and 'albums.delete_failed' in rows for rows in strings.values())
with zipfile.ZipFile(files[1]) as z:
    names = [name.replace('\\', '/') for name in z.namelist()]
    assert any(name.endswith('/JerryFreeAlbum.exe') or name == 'JerryFreeAlbum.exe' for name in names)
    assert not any(name.endswith(('/album.db', '/app.db', '/pair.json')) for name in names)

sums = {key: 0 for key in ('tests', 'failures', 'errors', 'skipped')}
unit_out = OUT / 'junit'
unit_out.mkdir(exist_ok=True)
for p in (BUILD / 'test-results/testDebugUnitTest').glob('TEST-*.xml'):
    suite = ET.parse(p).getroot()
    for key in sums:
        sums[key] += int(suite.get(key, 0))
    shutil.copy2(p, unit_out / p.name)
assert sums['tests'] == 122 and sums['failures'] == sums['errors'] == 0
lint = (BUILD / 'reports/lint-results-debug.txt').read_text(encoding='utf-8')
assert re.search(r'0 errors, 311 warnings', lint)
desktop_tests = (COMPANION / 'build/pytest.log').read_text(encoding='utf-8')
assert '883 passed' in desktop_tests
http = json.loads((ROOT / 'build/interop111/http-results.json').read_text(encoding='utf-8'))
assert len(http['passed']) == 18

conn = sqlite3.connect((ROOT / 'build/interop111/data/album.db').as_uri() + '?mode=ro', uri=True)
saved = conn.execute('SELECT order_no,language FROM selection_orders WHERE id=1').fetchone()
conn.close()
assert saved == ('PI-MOBILE-111-UI', 'zh-Hans')

record = {
    'date': '2026-11-29',
    'status': 'internal-test-build',
    'android': {'versionName': '1.11.0', 'versionCode': 15, 'package': 'com.jerry.freealbum.debug',
                'roomSchema': 10, 'unitTests': sums, 'lint': {'errors': 0, 'warnings': 311},
                'assembleDebug': 'passed', 'emulatorOverwriteInstall': 'passed',
                'signingCertificateMatches110': True},
    'desktop': {'version': '1.4.6', 'variant': 'mobile111 companion snapshot',
                'unitTestsPassed': 883, 'frozenExeSmoke': 'passed',
                'snapshot': str(COMPANION), 'productionDataUsed': False},
    'httpChecks': http['passed'],
    'emulator': {'api': 35, 'device': 'emulator-5554',
                 'frozenExeGalleryQrPair': 'passed', 'frozenExeFullCatalogue': 'passed',
                 'coverAndBothLogos': 'passed', 'deleteAndRedownload': 'passed',
                 'piMetadataSaveWithIme': {'result': 'passed', 'desktopDbReadback': list(saved)},
                 'pdfSystemShareSheet': 'passed', 'columnArrowAndLongPressReorder': 'passed',
                 'unitReduction': {'rawCents': 12345, 'reductionCents': 500,
                                   'effectiveCents': 11845, 'qty': 7, 'subtotalCents': 82915},
                 'layoutChecks': ['normal portrait', '320dp / font scale 2',
                                  'landscape / font scale 2', 'software keyboard'],
                 'physicalCameraVerified': False,
                 'cameraNote': 'Emulator preview black; gallery path verified instead.'},
    'limitations': ['No physical Android phone was connected.',
                    'This companion does not complete the outstanding desktop feature backlog.',
                    'Electronic seal upload/full signing flow was not implemented in this change.',
                    'Legacy desktop new-feature parity and every device layout are not certified.'],
    'evidence': {'ui': str(ROOT / 'build/ui111'),
                 'build': 'android-build.log', 'desktop': 'desktop-build.log'},
    'artifacts': artifacts,
}
for source, target in [(ROOT/'build/build111-twelfth.log', 'android-build.log'),
                       (COMPANION/'companion-build.log', 'desktop-build.log'),
                       (COMPANION/'build/pytest.log', 'desktop-pytest.log'),
                       (BUILD/'reports/lint-results-debug.txt', 'lint-results-debug.txt'),
                       (ROOT/'build/interop111/http-results.json', 'http-results.json')]:
    shutil.copy2(source, OUT / target)
(OUT / 'validation.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
(DIST / 'SHA256-mobile111.txt').write_text('\n'.join(a['sha256']+'  '+Path(a['file']).name for a in artifacts)+'\n', encoding='utf-8')
print(json.dumps({'tests': sums, 'artifacts': artifacts, 'validation': str(OUT/'validation.json')}, ensure_ascii=False))
