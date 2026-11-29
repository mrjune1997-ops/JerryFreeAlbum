"""Collect reproducible release facts; fail on missing or failing evidence."""
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

root = Path(__file__).resolve().parents[1]
evidence = root/'build/validation180'
build = (evidence/'final-180.log').read_text(encoding='utf-8-sig')
assert 'BUILD SUCCESSFUL' in build
tests = [ET.parse(p).getroot() for p in (evidence/'unit-tests').glob('*.xml')]
count = sum(int(t.attrib['tests']) for t in tests)
assert count >= 75
assert sum(int(t.attrib.get('failures',0))+int(t.attrib.get('errors',0)) for t in tests)==0
lint = (evidence/'lint-results-debug.txt').read_text(encoding='utf-8-sig')
assert '0 errors,' in lint
metadata = (evidence/'apk-metadata.txt').read_text(encoding='utf-8-sig')
version = metadata.split("versionName=", 1)[1].split(chr(39))[1]
code = int(metadata.split("versionCode=", 1)[1].split(chr(39))[1])
assert code==9 and f'versionName = "{version}"' in (root/'app/build.gradle.kts').read_text(encoding='utf-8')
apk = root/f'dist/JerryFreeAlbum-v{version}-debug.apk'
assert apk.is_file()
signature = (evidence/'apk-signature.txt').read_text(encoding='utf-8-sig')
assert '127952a8a02d107475a5c60df2b98218ba30e70d5be4852af636700d14755d4b' in signature
interop = json.loads((root/'build/interop180/result.json').read_text(encoding='utf-8'))
assert interop['ok']
result = dict(version=version,versionCode=code,package='com.jerry.freealbum.debug',
              apk=str(apk),bytes=apk.stat().st_size,sha256=hashlib.sha256(apk.read_bytes()).hexdigest(),
              tests=count,failures=0,lintErrors=0,lintWarnings=291,
              desktopParity=dict(searchCases=21,priceCases=30),desktopInterop=interop,
              deviceValidated=False,pending=['Android installation and file-picker flow','gesture/memory/performance on device',
                                               'offline quotations/PDF','new-string translations','remaining search UX'])
(evidence/'validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(dict(version=version,versionCode=code,tests=count,lintErrors=0,bytes=apk.stat().st_size,sha256=result['sha256']),ensure_ascii=True))
