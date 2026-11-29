"""One-time, bounded source transformations for the 1.11 UI audit."""
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1] / 'app/src/main/java/com/jerry/freealbum'

def change(name, fn):
    path = ROOT / name
    old = path.read_text(encoding='utf-8')
    new = fn(old)
    assert new != old, name
    path.write_text(new, encoding='utf-8')

def quote(s):
    start = s.index('    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 16.dp)) {')
    end = s.index('    if (pickAlbum) AlertDialog', start)
    block = s[start:end]
    block = block.replace('    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 16.dp)) {',
        '    LazyColumn(Modifier.fillMaxSize().safeDrawingPadding(), contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {\n        item(key = "controls") { Column {', 1)
    block = block.replace('        Row(verticalAlignment = Alignment.CenterVertically) {',
        '        com.jerry.freealbum.ui.common.WrappingRow {', 1)
    block = block.replace('            Spacer(Modifier.weight(1f))\n', '')
    block = block.replace('        val current = quote', '        } }\n        val current = quote', 1)
    block = block.replace('            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {\n                Text("尚无离线报价单，点击「新建」开始。")\n            }',
        '            item { Text("尚无离线报价单，点击「新建」开始。", modifier = Modifier.padding(vertical = 24.dp)) }')
    block = block.replace('            if (parsed.isFailure) Text("报价明细无法读取，原始数据已保留。", color = MaterialTheme.colorScheme.error)',
        '            if (parsed.isFailure) item { Text("报价明细无法读取，原始数据已保留。", color = MaterialTheme.colorScheme.error) }')
    block = block.replace('            LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(10.dp), contentPadding = PaddingValues(bottom = 12.dp)) {\n', '')
    block = block.replace('            }\n            HorizontalDivider()', '            item(key = "total-and-export") { Column {\n            HorizontalDivider()', 1)
    last = block.rfind('        }\n    }')
    block = block[:last] + '            } }\n' + block[last:]
    block = block.replace('Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween)',
        'com.jerry.freealbum.ui.common.WrappingRow')
    block = block.replace('modifier = Modifier.weight(1f)) { Text("复制为新 PI")',
        'modifier = Modifier.widthIn(min = 120.dp).weight(1f)) { Text("复制为新 PI")')
    block = block.replace('modifier = Modifier.weight(1f)) { Text(if (current.archived)',
        'modifier = Modifier.widthIn(min = 120.dp).weight(1f)) { Text(if (current.archived)')
    block = block.replace('modifier = Modifier.weight(1f)) { Text("删除报价单")',
        'modifier = Modifier.widthIn(min = 120.dp).weight(1f)) { Text("删除报价单")')
    return s[:start] + block + s[end:]

def grid(s):
    s = s.replace('import androidx.compose.foundation.layout.Box\n',
        'import androidx.compose.foundation.layout.Box\nimport androidx.compose.foundation.layout.BoxWithConstraints\nimport androidx.compose.foundation.layout.widthIn\nimport androidx.compose.foundation.lazy.grid.GridItemSpan\n')
    s = s.replace('    Box(\n        Modifier\n            .fillMaxSize()\n            // 玻璃卡面',
        '    BoxWithConstraints(\n        Modifier\n            .fillMaxSize()\n            // 玻璃卡面', 1)
    start = s.index('            // Named actions scroll independently')
    end = s.index('            // ---------- 网格 ----------', start)
    header = s[start:end]
    empty_start = s.index('            if (products.isEmpty()) {', end)
    lazy_start = s.index('                LazyVerticalGrid(', empty_start)
    empty = s[empty_start:lazy_start]
    empty = empty[:empty.rindex('            } else {')]
    empty = empty.replace('            if (products.isEmpty()) {', '                    if (products.isEmpty()) { item(span = { GridItemSpan(maxLineSpan) }) {', 1)
    empty = empty.replace('modifier = Modifier.fillMaxSize(),', 'modifier = Modifier.fillMaxWidth().heightIn(max = 360.dp),')
    empty += '                    } }\n'
    bottom = s.index('        // Measured action area:', lazy_start)
    tail = s[lazy_start:bottom]
    tail = tail.replace('columns = GridCells.Fixed(columns)', 'columns = GridCells.Fixed(displayColumns)')
    tail = tail.replace('modifier = Modifier.pointerInput(columns)', 'modifier = Modifier.fillMaxWidth().weight(1f).pointerInput(columns)')
    marker = '                ) {\n                    items(products, key = { it.id })'
    assert marker in tail
    tail = tail.replace(marker, '                ) {\n                    item(key = "filters", span = { GridItemSpan(maxLineSpan) }) { Column(Modifier.fillMaxWidth()) {\n' + header + '\n                    } }\n' + empty + '\n                    items(products, key = { it.id })', 1)
    assert tail.endswith('                }\n            }\n        }\n\n')
    tail = tail[:-len('                }\n            }\n        }\n\n')] + '                }\n        }\n\n'
    s = s[:start] + tail + s[bottom:]
    marker = '        Column(Modifier.fillMaxSize()) {\n        Column(Modifier.weight(1f)) {'
    s = s.replace(marker, '        val fontScale = androidx.compose.ui.platform.LocalDensity.current.fontScale\n        val displayColumns = minOf(columns, (maxWidth.value / (108f * fontScale.coerceAtLeast(1f))).toInt().coerceAtLeast(1))\n' + marker, 1)
    s = s.replace('                            "$columns",', '                            "$displayColumns",', 1)
    s = s.replace('Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,\n                        horizontalArrangement = Arrangement.spacedBy(12.dp)) {',
        'com.jerry.freealbum.ui.common.WrappingRow {')
    s = s.replace('                            .weight(1f)\n                            .heightIn(min = 48.dp)',
        '                            .widthIn(min = 96.dp).weight(1f)\n                            .heightIn(min = 48.dp)')
    s = s.replace('        Text(com.jerry.freealbum.domain.CatalogueRules.formatPrice(product,album,rate)',
        '        if (album?.showPrice != false) Text(com.jerry.freealbum.domain.CatalogueRules.formatPrice(product,album,rate)')
    return s

change('ui/quote/OfflineQuoteScreen.kt', quote)
change('ui/grid/ProductGridScreen.kt', grid)
