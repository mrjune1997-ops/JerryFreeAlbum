"""Collect build, regression, translation and APK evidence for Android 1.9.2."""
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path('G:/jfa-build192')
TOOLCHAIN = Path('G:/jfa-tc')
EVIDENCE = ROOT / 'build/validation192'
EVIDENCE.mkdir(parents=True, exist_ok=True)

def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def run(argv):
    env = os.environ.copy()
    env['JAVA_HOME'] = str(TOOLCHAIN / 'jdk-17.0.2')
    env['PATH'] = str(TOOLCHAIN / 'jdk-17.0.2/bin') + os.pathsep + env['PATH']
    result = subprocess.run([str(x) for x in argv], check=True, capture_output=True, env=env)
    return result.stdout.decode('utf-8', errors='replace')

log = BUILD / 'final-192.log'
assert 'BUILD SUCCESSFUL' in log.read_text(encoding='utf-8-sig')
apk = ROOT / 'dist/JerryFreeAlbum-v1.9.2-debug.apk'
inspected_apk = BUILD / 'app/build/outputs/apk/debug/app-debug.apk'
assert sha256(apk) == sha256(inspected_apk)
build_tools = TOOLCHAIN / 'sdk/build-tools/35.0.0'
metadata = run([build_tools / 'aapt.exe', 'dump', 'badging', inspected_apk])
assert "versionName='1.9.2'" in metadata and "versionCode='13'" in metadata
assert "name='com.jerry.freealbum.debug'" in metadata
signature = run([build_tools / 'apksigner.bat', 'verify', '--print-certs', inspected_apk])
previous_apk = BUILD / 'validation-previous-191.apk'
shutil.copy2(ROOT / 'dist/JerryFreeAlbum-v1.9.1-debug.apk', previous_apk)
previous_signature = run([build_tools / 'apksigner.bat', 'verify', '--print-certs', previous_apk])
certificate = lambda text: re.search(r'certificate SHA-256 digest: ([a-f0-9]+)', text).group(1)
assert certificate(signature) == certificate(previous_signature)

suites = [ET.parse(p).getroot() for p in (BUILD / 'app/build/test-results/testDebugUnitTest').glob('TEST-*.xml')]
tests = sum(int(s.attrib['tests']) for s in suites)
failures = sum(int(s.attrib.get('failures', 0)) + int(s.attrib.get('errors', 0)) for s in suites)
skipped = sum(int(s.attrib.get('skipped', 0)) for s in suites)
assert tests >= 114 and failures == 0 and skipped == 0
lint = (BUILD / 'app/build/reports/lint-results-debug.txt').read_text(encoding='utf-8-sig')
lint_summary = re.search(r'([0-9]+) errors, ([0-9]+) warnings', lint)
assert lint_summary and int(lint_summary.group(1)) == 0

extra = {}
for version in (190, 191):
    extra.update(json.loads((ROOT / f'tools/mobile_strings{version}.json').read_text(encoding='utf-8')))
source_ast = ast.parse((ROOT.parent / 'i18n/keys_mobile.py').read_text(encoding='utf-8'))
pack = ast.literal_eval(next(n.value for n in source_ast.body if isinstance(n, ast.Assign)
    and any(isinstance(t, ast.Name) and t.id == 'PACK' for t in n.targets)))
assets = json.loads((ROOT / 'app/src/main/assets/i18n.json').read_text(encoding='utf-8'))
directories = {'zh-Hans': 'values', 'en': 'values-en', 'ru': 'values-ru',
               'es': 'values-es', 'pt': 'values-pt', 'ar': 'values-ar'}
for lang, directory in directories.items():
    resources = {n.attrib['name']: n.text or '' for n in ET.parse(ROOT / f'app/src/main/res/{directory}/strings.xml').getroot()}
    for key, values in extra.items():
        assert pack[key][lang] == values[lang], ('source', key, lang)
        assert assets['strings'][lang][key] == values[lang], ('assets', key, lang)
        value = resources[key.replace('.', '_').replace('-', '_')]
        value = value.replace(chr(92) + chr(39), chr(39)).replace(chr(92) + chr(34), chr(34))
        assert value == values[lang], ('native', key, lang)
        assert sorted(re.findall(r'\{[^{}]+\}', values[lang])) == sorted(re.findall(r'\{[^{}]+\}', values['zh-Hans']))

source_files = [p for folder in ('app/src', 'app/schemas') for p in (ROOT / folder).rglob('*') if p.is_file()]
source_files.append(ROOT / 'app/build.gradle.kts')
manifest = {}
for path in source_files:
    relative = path.relative_to(ROOT)
    assert path.read_bytes() == (BUILD / relative).read_bytes(), relative
    manifest[str(relative)] = sha256(path)

shutil.copy2(log, EVIDENCE / log.name)
for name in ('lint-results-debug.txt', 'lint-results-debug.html'):
    shutil.copy2(BUILD / 'app/build/reports' / name, EVIDENCE / name)
shutil.copytree(BUILD / 'app/build/test-results/testDebugUnitTest', EVIDENCE / 'unit-tests', dirs_exist_ok=True)
(EVIDENCE / 'apk-metadata.txt').write_text(metadata, encoding='utf-8')
(EVIDENCE / 'apk-signature.txt').write_text(signature, encoding='utf-8')
(EVIDENCE / 'source-sha256.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
result = dict(version='1.9.2', versionCode=13, package='com.jerry.freealbum.debug',
    apk=str(apk), bytes=apk.stat().st_size, sha256=sha256(apk),
    signatureMatches191=True, suites=len(suites), tests=tests, failures=failures, skipped=skipped,
    lintErrors=0, lintWarnings=int(lint_summary.group(2)),
    translationKeys=len(extra), languages=len(directories), translationsConsistent=True,
    sourceMatchesBuild=True, deviceValidated=False,
    pdfPreview=json.loads((EVIDENCE/'pdf-preview-validation.json').read_text(encoding='utf-8')),
    pending=['Android PdfDocument image export and native share card visual review', 'Device upgrade install', 'All buttons and dialogs at small sizes and large font scales',
             'Recognition with camera and connected computer', 'RTL table drag and accessibility gestures'])
(EVIDENCE / 'validation.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(result, ensure_ascii=True))
