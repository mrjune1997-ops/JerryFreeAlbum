package com.jerry.freealbum.domain

import com.jerry.freealbum.data.quote.OfflineQuoteEntity

data class QuotePdfRow(val cells: List<List<String>>, val widths: List<Int>, val size: Float,
    val bold: Boolean, val height: Int, val shaded: Boolean = false,
    val mediaLineId: String? = null, val tableHeader: Boolean = false)
data class QuotePdfPage(val rows: List<QuotePdfRow>)

/** Shared layout plan; long names, notes and ranges can continue on the next page. */
object QuotePdfLayout {
    const val WIDTH = 595
    const val HEIGHT = 842
    const val LEFT = 36
    // 预留 PI 分享资料区：logo/标题下方可放卖方、客户和付款信息。
    const val TOP = 150
    const val BOTTOM = 778
    const val CONTENT_WIDTH = WIDTH - LEFT * 2
    const val IMAGE_SIZE = 62
    const val IMAGE_ROW_HEIGHT = 80
    const val TABLE_HEADER_HEIGHT = 26
    val COLUMNS = listOf(76, 152, 32, 43, 109, 111)
    val HEADERS = listOf("产品图片", "产品 / 型号", "单位", "数量", "单价", "小计")
    fun footer(version: String) = "作者：潘俊杰 ｜ 1172972274 ｜ v$version"

    fun pages(quote: OfflineQuoteEntity, lines: List<OfflineQuoteLine>,
              wrap: (String, Int, Float, Boolean) -> List<String>): List<QuotePdfPage> {
        require(lines.isNotEmpty()) { "请先添加产品" }
        val total = OfflineQuoteRules.total(lines)
        val pages = mutableListOf<QuotePdfPage>()
        var rows = mutableListOf<QuotePdfRow>()
        var used = 0
        var hasTableHeader = false
        fun finish() { if (rows.isNotEmpty()) pages += QuotePdfPage(rows.toList()); rows = mutableListOf(); used = 0; hasTableHeader = false }
        fun tableHeader() {
            if (!hasTableHeader) {
                rows += QuotePdfRow(HEADERS.map { listOf(it) }, COLUMNS, 8f, true, TABLE_HEADER_HEIGHT, true, tableHeader = true)
                used += TABLE_HEADER_HEIGHT
                hasTableHeader = true
            }
        }
        fun row(texts: List<String>, widths: List<Int> = listOf(CONTENT_WIDTH), size: Float = 10f,
                bold: Boolean = false, shaded: Boolean = false, mediaLineId: String? = null) {
            val wrapped = texts.mapIndexed { i, text -> wrap(text, widths[i] - 14, size, bold).ifEmpty { listOf("") } }
            val lineHeight = kotlin.math.ceil(size * 1.5).toInt()
            val isProduct = mediaLineId != null
            val minimum = if (isProduct) IMAGE_ROW_HEIGHT else 0
            var offset = 0
            val max = wrapped.maxOf { it.size }
            val fullHeight = maxOf(max * lineHeight + 14, minimum)
            val headerHeight = if (isProduct) TABLE_HEADER_HEIGHT else 0
            val pendingHeader = if (isProduct && !hasTableHeader) headerHeight else 0
            if (fullHeight <= BOTTOM - TOP - headerHeight && used + pendingHeader + fullHeight > BOTTOM - TOP) finish()
            while (offset < max) {
                if (isProduct) {
                    val needed = maxOf(lineHeight + 14, minimum) + if (hasTableHeader) 0 else TABLE_HEADER_HEIGHT
                    if (used + needed > BOTTOM - TOP) finish()
                    tableHeader()
                }
                var available = (BOTTOM - TOP - used - 14) / lineHeight
                if (available < 1) { finish(); available = (BOTTOM - TOP - 14) / lineHeight }
                val count = minOf(max - offset, available)
                val cells = wrapped.map { it.drop(offset).take(count) }
                val height = maxOf(count * lineHeight + 14, minimum)
                rows += QuotePdfRow(cells, widths, size, bold, height, shaded, mediaLineId)
                used += height
                offset += count
                if (offset < max) finish()
            }
        }
        row(listOf("${quote.title} · ${quote.currency}"), size = 15f, bold = true)
        row(listOf("客户：${quote.customer.ifBlank { "—" }}"))
        row(listOf("图册：${quote.albumName}    日期：${quote.createdAt.take(10)}"))
        row(listOf("单号：${quote.id}"), size = 8f)
        if (quote.note.isNotBlank()) row(listOf("备注：${quote.note}"))
        lines.forEachIndexed { i, line ->
            val name = listOf("${i + 1}. ${line.productName}", line.sku, line.variantLabel, line.priceNote)
                .filter(String::isNotBlank).joinToString("\n")
            fun rangePrice(low: Long?, high: Long?) = if (low != null && high != null && low != high)
                CatalogueRules.money(low, quote.currency) + "\n至 " + CatalogueRules.money(high, quote.currency)
                else OfflineQuoteRules.amount(low, high, quote.currency)
            row(listOf("", name, line.unit, line.qty.toString(), rangePrice(line.minCents, line.maxCents),
                rangePrice(line.minCents?.let { Math.multiplyExact(it, line.qty.toLong()) },
                    line.maxCents?.let { Math.multiplyExact(it, line.qty.toLong()) })), COLUMNS, shaded = i % 2 == 0, mediaLineId = line.id)
        }
        row(listOf("${if (total.pendingLines > 0) "已定价合计" else "合计"}：${OfflineQuoteRules.amount(total.minCents, total.maxCents, quote.currency)}"), size = 14f, bold = true)
        if (total.pendingLines > 0) row(listOf("另有 ${total.pendingLines} 行面议 / 待定，未计入合计，整单金额待确认。"))
        row(listOf("数量 × 本行单价 = 小计；整套报价按套计算。金额为本币快照，未应用手动外币汇率。"), size = 9f)
        finish()
        return pages
    }
}
