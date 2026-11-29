"""Archive current APK metadata, signature, tests, lint and source hashes."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('--build-directory', type=Path, default=Path('G:/jfa-build181'))
parser.add_argument('--toolchain', type=Path, default=Path('G:/jfa-tc'))
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
evidence = root/'build/validation181'
evidence.mkdir(parents=True, exist_ok=True)
source = (root/'app/build.gradle.kts').read_text(encoding='utf-8')
version = re.search(r'versionName = "([^"]+)"', source).group(1)
code = int(re.search(r'versionCode = ([0-9]+)', source).group(1))
apk = root/f'dist/JerryFreeAlbum-v{version}-debug.apk'
assert apk.is_file()
assert 'BUILD SUCCESSFUL' in (args.build_directory/'final-181.log').read_text(encoding='utf-8-sig')
build_tools = args.toolchain/'sdk/build-tools/35.0.0'
env = os.environ.copy()
env['JAVA_HOME'] = str(args.toolchain/'jdk-17.0.2')
env['PATH'] = str(args.toolchain/'jdk-17.0.2/bin')+os.pathsep+env['PATH']
def run(argv):
    result = subprocess.run([str(v) for v in argv], capture_output=True, env=env, check=True)
    return result.stdout.decode('utf-8', errors='replace')
inspected_apk = args.build_directory/'app/build/outputs/apk/debug/app-debug.apk'
assert hashlib.sha256(inspected_apk.read_bytes()).digest() == hashlib.sha256(apk.read_bytes()).digest()
metadata = run([build_tools/'aapt.exe','dump','badging',inspected_apk])
assert f"versionCode='{code}'" in metadata and f"versionName='{version}'" in metadata
assert "name='com.jerry.freealbum.debug'" in metadata
signature = run([build_tools/'apksigner.bat','verify','--print-certs',inspected_apk])
previous_apk = args.build_directory/'validation-previous-180.apk'
shutil.copy2(root/'dist/JerryFreeAlbum-v1.8.0-debug.apk', previous_apk)
previous = run([build_tools/'apksigner.bat','verify','--print-certs',previous_apk])
digest = lambda value: re.search(r'certificate SHA-256 digest: ([a-f0-9]+)',value).group(1)
assert digest(signature) == digest(previous)
tests = [ET.parse(p).getroot() for p in (args.build_directory/'app/build/test-results/testDebugUnitTest').glob('*.xml')]
count = sum(int(t.attrib['tests']) for t in tests)
failures = sum(int(t.attrib.get('failures',0))+int(t.attrib.get('errors',0)) for t in tests)
skipped = sum(int(t.attrib.get('skipped',0)) for t in tests)
assert count >= 92 and failures == 0 and skipped == 0
lint_file = args.build_directory/'app/build/reports/lint-results-debug.txt'
lint = lint_file.read_text(encoding='utf-8-sig')
lint_match = re.search(r'([0-9]+) errors, ([0-9]+) warnings',lint)
assert lint_match and int(lint_match.group(1)) == 0
for name in ['final-181.log']:
    shutil.copy2(args.build_directory/name,evidence/name)
for name in ['lint-results-debug.txt','lint-results-debug.html']:
    shutil.copy2(args.build_directory/'app/build/reports'/name,evidence/name)
shutil.copytree(args.build_directory/'app/build/test-results/testDebugUnitTest',evidence/'unit-tests',dirs_exist_ok=True)
shutil.copy2(args.build_directory/'app/build/validation181/quote-layout.json',evidence/'quote-layout.json')
(evidence/'apk-metadata.txt').write_text(metadata,encoding='utf-8')
(evidence/'apk-signature.txt').write_text(signature,encoding='utf-8')
preview = json.loads((evidence/'pdf-preview-validation.json').read_text(encoding='utf-8'))
manifest = {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
            for base in [root/'app/src',root/'app/schemas'] for p in base.rglob('*') if p.is_file()}
manifest['app/build.gradle.kts'] = hashlib.sha256((root/'app/build.gradle.kts').read_bytes()).hexdigest()
for relative in manifest:
    assert (root/relative).read_bytes() == (args.build_directory/relative).read_bytes(), relative
(evidence/'source-sha256.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
result = dict(version=version,versionCode=code,package='com.jerry.freealbum.debug',
              apk=str(apk),bytes=apk.stat().st_size,sha256=hashlib.sha256(apk.read_bytes()).hexdigest(),
              signatureMatchesPrevious=True,tests=count,failures=failures,skipped=skipped,
              lintErrors=0,lintWarnings=int(lint_match.group(2)),desktopPdfPreview=preview,
              deviceValidated=False,androidPdfEngineValidated=False,
              pending=['Android upgrade and offline quotation flow','Android PDF rendering / footer text / file picker / sharing',
                       'gallery memory / gestures and low-end device performance','new-string translations and remaining search UX'])
(evidence/'validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=True))
