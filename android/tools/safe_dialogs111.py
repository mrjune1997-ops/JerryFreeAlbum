"""Route existing Material dialogs through the shared keyboard/safe-area boundary."""
from pathlib import Path
root=Path(__file__).resolve().parents[1]/'app/src/main/java/com/jerry/freealbum/ui'
for file in root.rglob('*.kt'):
    if file.name=='SafeAlertDialog.kt': continue
    text=file.read_text(encoding='utf-8')
    if 'AlertDialog(' not in text: continue
    text=text.replace('androidx.compose.material3.AlertDialog(', 'com.jerry.freealbum.ui.common.SafeAlertDialog(')
    if 'AlertDialog(' in text and 'import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog' not in text:
        text=text.replace('import androidx.compose.material3.AlertDialog', 'import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog')
        if 'import com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog' not in text:
            package,rest=text.split('\n',1)
            text=package+'\n\nimport com.jerry.freealbum.ui.common.SafeAlertDialog as AlertDialog\n'+rest
    file.write_text(text,encoding='utf-8')
