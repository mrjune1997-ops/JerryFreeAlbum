"""Finish generated language resources inside the isolated companion build only."""
import json
from pathlib import Path
root=Path('G:/jfa-desktop-mobile111')
file=root/'i18n/ui.json'
data=json.loads(file.read_text(encoding='utf-8'))
values={'en':'Device note saved','ru':'Примечание устройства сохранено','es':'Nota del dispositivo guardada','pt':'Nota do dispositivo salva','ar':'تم حفظ ملاحظة الجهاز'}
for language,value in values.items(): data[language]['设备备注已保存']=value
confirm={'en':'Company confirmation','ru':'Подтверждение компании','es':'Confirmación de la empresa','pt':'Confirmação da empresa','ar':'تأكيد الشركة'}
for language,value in confirm.items(): data[language]['公司确认']=value
file.write_text(json.dumps(data,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
