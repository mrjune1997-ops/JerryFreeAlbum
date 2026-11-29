"""Small ADB helper for repeatable manual UI acceptance on the test emulator."""
import json, re, subprocess, sys, time, xml.etree.ElementTree as ET
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
ADB='G:/jfa-tc/sdk/platform-tools/adb.exe'
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'build/ui111'; OUT.mkdir(parents=True,exist_ok=True)
def adb(*args): return subprocess.check_output([ADB,'-s','emulator-5554',*args])
def nodes():
    result=adb('shell','uiautomator','dump','/sdcard/ui111.xml')
    if b'dumped' not in result.lower(): raise RuntimeError('UI dump did not return a fresh hierarchy: '+result.decode(errors='replace'))
    return ET.fromstring(adb('exec-out','cat','/sdcard/ui111.xml'))
def bounds(node): return list(map(int,re.findall(r'[0-9]+',node.get('bounds',''))))
def tap(node):
    a,b,c,d=bounds(node); adb('shell','input','tap',str((a+c)//2),str((b+d)//2))
    time.sleep(0.4)
if __name__=='__main__':
    mode=sys.argv[1]
    if mode=='dump':
        tree=nodes(); (OUT/(sys.argv[2] if len(sys.argv)>2 else 'screen.xml')).write_bytes(ET.tostring(tree))
        print(json.dumps([{'text':n.get('text') or n.get('content-desc'),'class':n.get('class'),'bounds':n.get('bounds')} for n in tree.iter('node') if n.get('text') or n.get('content-desc') or n.get('class')=='android.widget.EditText'],ensure_ascii=False))
    elif mode=='tap':
        matches=[n for n in nodes().iter('node') if (n.get('text')==sys.argv[2] or n.get('content-desc')==sys.argv[2])]
        if not matches: raise SystemExit('No matching control: '+sys.argv[2])
        tap(matches[int(sys.argv[3]) if len(sys.argv)>3 else 0])
    elif mode=='shot':
        path=OUT/(sys.argv[2]+'.png'); path.write_bytes(adb('exec-out','screencap','-p')); print(path)
    elif mode=='input':
        edits=[n for n in nodes().iter('node') if n.get('class')=='android.widget.EditText']
        field=edits[int(sys.argv[2])]; tap(field); adb('shell','input','keyevent','123')
        for _ in range(len(field.get('text',''))+1): adb('shell','input','keyevent','67')
        adb('shell','input','text',sys.argv[3])
    elif mode=='swipe': adb('shell','input','swipe',*sys.argv[2:])
    elif mode=='back': adb('shell','input','keyevent','4')
