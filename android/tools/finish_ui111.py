"""One-time, bounded formatting repair for the scrolling PI body."""
from pathlib import Path
path = Path(__file__).resolve().parents[1] / 'app/src/main/java/com/jerry/freealbum/ui/quote/OfflineQuoteScreen.kt'
text = path.read_text(encoding='utf-8')
start = text.index('                item {', text.index('val total = OfflineQuoteRules.total(lines)'))
end = text.index('            item(key = "total-and-export")', start)
text = text[:start] + '\n'.join(line[4:] if line.startswith('    ') else line for line in text[start:end].split('\n')) + text[end:]
path.write_text(text, encoding='utf-8')
