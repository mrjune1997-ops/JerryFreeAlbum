package com.jerry.freealbum.domain

import com.jerry.freealbum.data.db.*
import com.jerry.freealbum.data.quote.OfflineQuoteEntity
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.io.File

class OfflineQuoteRulesTest {
    private val album = AlbumEntity(1, "车灯测试图册", "CNY", 10.0, 0, 3, 0, 0, 3, false, true, null, null, false, "", 0, 0)
    private val product = ProductEntity(1, 1, "LED-H7", "高亮汽车前照灯", "前照灯", 11000, true, "{}", "", 0, "lamp", variantCount = 2)
    private val model = VariantEntity(7, 1, 1, "H7", "12V 6000K", 11000, true, null, 0, "", sourcePriceCents = 10000)
    private fun modelLine(qty: Int = 1) = OfflineQuoteRules.snapshot(product, album, listOf(model), 7, qty)
    private fun lump(kind: String, low: Long? = null, high: Long? = null) = product.copy(
        pricingMode = "lump_sum", lumpType = kind, lumpPriceCents = low, lumpMinCents = low, lumpMaxCents = high, lumpNote = "一套含左右灯")
    private fun quote(lines: List<OfflineQuoteLine>, note: String = "") = OfflineQuoteEntity(
        "test-quote-001", 1, album.name, "展会客户报价", "张先生 / Export Client", note, "CNY",
        "2026-11-26T09:00:00+08:00", "2026-11-26T09:00:00+08:00", Json.encodeToString(lines))
    private fun rejects(block: () -> Unit) { try { block(); fail("Expected rejected input") } catch (_: IllegalArgumentException) {} }

    @Test fun modelUsesAdjustedPriceOnce() {
        val line = modelLine(3)
        assertEquals(7, line.variantId); assertEquals(11000L, line.minCents)
        assertEquals(33000L, OfflineQuoteRules.total(listOf(line)).minCents)
    }
    @Test fun fixedTotalUsesProductLineEvenWithModels() {
        val line = OfflineQuoteRules.snapshot(lump("fixed", 32000), album, listOf(model), 7, 2)
        assertNull(line.variantId); assertEquals("套", line.unit)
        assertEquals(70400L, OfflineQuoteRules.total(listOf(line)).minCents)
    }
    @Test fun rangeTotalsRemainRanges() {
        val line = OfflineQuoteRules.snapshot(lump("range", 28000, 36000), album, listOf(model), null, 3)
        val total = OfflineQuoteRules.total(listOf(line, modelLine(2)))
        assertEquals(114400L, total.minCents); assertEquals(140800L, total.maxCents); assertEquals(0, total.pendingLines)
    }
    @Test fun unknownModelNeverUsesCheapestProductPrice() {
        val line = OfflineQuoteRules.snapshot(product, album, listOf(model.copy(priceCents = null)), 7, 5)
        assertNull(line.minCents); assertEquals(1, OfflineQuoteRules.total(listOf(line)).pendingLines)
    }
    @Test fun hiddenPricesNeverLeakIntoQuote() {
        assertNull(OfflineQuoteRules.snapshot(product, album.copy(showPrice = false), listOf(model), 7, 1).minCents)
        assertNull(OfflineQuoteRules.snapshot(product, album, listOf(model.copy(priceVisible = false)), 7, 1).minCents)
    }
    @Test fun explicitZeroIsPriced() {
        val line = OfflineQuoteRules.snapshot(product, album, listOf(model.copy(priceCents = 0)), 7, 2)
        val total = OfflineQuoteRules.total(listOf(line))
        assertEquals(0, total.pendingLines); assertEquals(0L, total.minCents)
    }
    @Test fun agreedPriceResolvesNegotiableWithoutRewritingSnapshot() {
        val line = OfflineQuoteRules.snapshot(lump("negotiable"), album, emptyList(), null, 2)
        assertEquals(1, OfflineQuoteRules.total(listOf(line)).pendingLines)
        val agreed = line.copy(agreedUnitCents = 12550)
        assertEquals(25100L, OfflineQuoteRules.total(listOf(agreed)).minCents)
        assertNull(agreed.snapshotMinCents); assertNull(agreed.copy(agreedUnitCents = null).minCents)
    }
    @Test fun serializedSnapshotSurvivesRepricing() {
        val original = modelLine(2)
        val json = Json.encodeToString(listOf(original))
        val after = OfflineQuoteRules.snapshot(product.copy(name = "改名"), album, listOf(model.copy(priceCents = 99900)), 7, 2)
        assertEquals(99900L, after.minCents)
        val restored = Json.decodeFromString<List<OfflineQuoteLine>>(json).single()
        assertEquals(11000L, restored.minCents); assertEquals(product.name, restored.productName)
    }
    @Test fun decimalValidationRejectsFractionsAndOverflow() {
        assertEquals(0L, OfflineQuoteRules.parseAmount("0")); assertEquals(12850L, OfflineQuoteRules.parseAmount("128.50"))
        assertNull(OfflineQuoteRules.parseAmount(" "))
        listOf("-1", "1.001", "NaN", "1e8", "100000000").forEach { rejects { OfflineQuoteRules.parseAmount(it) } }
    }
    @Test fun inputBoundsAndForeignModelAreRejected() {
        rejects { modelLine(0) }; rejects { modelLine(OfflineQuoteRules.MAX_QTY + 1) }
        rejects { OfflineQuoteRules.snapshot(product, album, listOf(model), 99, 1) }
        rejects { OfflineQuoteRules.snapshot(product, album.copy(id = 2), listOf(model), 7, 1) }
        rejects { OfflineQuoteRules.total(List(201) { modelLine() }) }
    }
    @Test fun mixedPendingTotalIsExplicit() {
        val pending = OfflineQuoteRules.snapshot(lump("negotiable"), album, emptyList(), null, 10)
        val total = OfflineQuoteRules.total(listOf(modelLine(2), pending))
        assertEquals(22000L, total.minCents); assertEquals(22000L, total.maxCents); assertEquals(1, total.pendingLines)
    }
    @Test fun invalidRangesAndMaximumAmountsAreChecked() {
        rejects { OfflineQuoteRules.validate(modelLine().copy(snapshotMinCents = 100, snapshotMaxCents = 99)) }
        rejects { OfflineQuoteRules.validate(modelLine().copy(snapshotMaxCents = null)) }
        val line = modelLine().copy(qty = OfflineQuoteRules.MAX_QTY, agreedUnitCents = OfflineQuoteRules.MAX_CENTS)
        assertEquals(OfflineQuoteRules.MAX_QTY.toLong() * OfflineQuoteRules.MAX_CENTS * 200, OfflineQuoteRules.total(List(200) { line }).maxCents)
    }

    // Deliberately conservative wrapping for a platform-independent pagination regression.
    private fun wrap(text: String, width: Int, size: Float, bold: Boolean): List<String> {
        return text.split(10.toChar()).flatMap { paragraph ->
            val rows = mutableListOf<String>()
            var current = ""; var used = 0f
            paragraph.forEach { ch ->
                val advance = size * when {
                    ch.isWhitespace() -> 0.5f
                    ch in '0'..'9' || ch in ".,¥$" -> 0.7f
                    ch in "MW@" -> 1f
                    ch.code < 128 -> 0.8f
                    else -> 1f
                }
                if (current.isNotEmpty() && used + advance > width) { rows += current; current = ""; used = 0f }
                current += ch; used += advance
            }
            rows + current
        }
    }
    @Test fun longNotesAndTwoHundredRowsStayAboveFooter() {
        val lines = List(200) { modelLine().copy(productName = "超长产品名称".repeat(25), priceNote = "报价备注".repeat(30)) }
        val pages = QuotePdfLayout.pages(quote(lines, "备注".repeat(1000)), lines, ::wrap)
        assertTrue(pages.size > 10)
        pages.forEach { assertTrue(it.rows.sumOf { row -> row.height } <= QuotePdfLayout.BOTTOM - QuotePdfLayout.TOP) }
        val all = pages.flatMap { it.rows }.flatMap { it.cells.flatten() }.joinToString("")
        assertTrue(all.contains("200.")); assertTrue(all.contains("合计"))
    }
    @Test fun pdfLayoutContainsBothLineModesPendingWarningAndFooter() {
        val lines = listOf(modelLine(3), OfflineQuoteRules.snapshot(lump("fixed", 32000), album, emptyList(), null, 2),
            OfflineQuoteRules.snapshot(lump("range", 28000, 36000), album, emptyList(), null, 1),
            OfflineQuoteRules.snapshot(lump("negotiable"), album, emptyList(), null, 1))
        val pages = QuotePdfLayout.pages(quote(lines), lines, ::wrap)
        val all = pages.flatMap { it.rows }.flatMap { it.cells.flatten() }.joinToString("")
        assertTrue(all.contains("H7")); assertTrue(all.contains("套")); assertTrue(all.contains("未计入合计"))
        assertTrue(QuotePdfLayout.footer(com.jerry.freealbum.BuildConfig.VERSION_NAME).contains("潘俊杰 ｜ 1172972274"))
    }
    @Test fun ordinaryProductRowsMoveTogetherToNextPage() {
        val lines = List(20) { modelLine().copy(productName = "汽车灯产品".repeat(10)) }
        val pages = QuotePdfLayout.pages(quote(lines), lines, ::wrap)
        val productRows = pages.flatMap { it.rows }.filter { it.mediaLineId != null }
        assertEquals(20, productRows.size)
        productRows.forEach { assertTrue(it.cells[1].first().matches(Regex("[0-9]+[.].*"))) }
    }
    @Test fun productImagesAndHeadersAlwaysFitAndRepeatOnContinuation() {
        val lines = List(20) { modelLine().copy(id = "line-$it", productName = "超长产品名称".repeat(if (it == 2) 1000 else 5)) }
        val pages = QuotePdfLayout.pages(quote(lines), lines, ::wrap)
        assertEquals(QuotePdfLayout.CONTENT_WIDTH, QuotePdfLayout.COLUMNS.sum())
        pages.forEach { page ->
            assertTrue(page.rows.sumOf { it.height } <= QuotePdfLayout.BOTTOM - QuotePdfLayout.TOP)
            val products = page.rows.filter { it.mediaLineId != null }
            if (products.isNotEmpty()) {
                assertEquals(1, page.rows.count { it.tableHeader })
                assertTrue(page.rows.indexOfFirst { it.tableHeader } < page.rows.indexOfFirst { it.mediaLineId != null })
                products.forEach { assertTrue(it.height >= QuotePdfLayout.IMAGE_ROW_HEIGHT) }
            }
        }
        assertEquals(lines.map { it.id }.toSet(), pages.flatMap { it.rows }.mapNotNull { it.mediaLineId }.toSet())
        assertTrue(pages.count { page -> page.rows.any { it.mediaLineId == "line-2" } } > 1)
    }
    @Test fun exportsSharedLayoutForDesktopVisualReview() {
        val lines = listOf(modelLine(3), OfflineQuoteRules.snapshot(lump("fixed", 32000), album, emptyList(), null, 2),
            OfflineQuoteRules.snapshot(lump("range", 28000, 36000), album, emptyList(), null, 3),
            OfflineQuoteRules.snapshot(lump("negotiable"), album, emptyList(), null, 1)) +
            List(15) { modelLine(it + 1).copy(productName = "超长产品名：汽车 LED 双光透镜前照灯 / Export headlight model ".repeat(2)) }
        val pages = QuotePdfLayout.pages(quote(lines, "测试报价：型号按件，整套按套，区间保留上下限；面议不计入已定价合计。"), lines, ::wrap)
        val out = buildJsonObject {
            put("kind", "shared-layout-desktop-preview-not-android-pdf")
            put("footer", QuotePdfLayout.footer(com.jerry.freealbum.BuildConfig.VERSION_NAME))
            put("top", QuotePdfLayout.TOP)
            put("headers", buildJsonArray { QuotePdfLayout.HEADERS.forEach { add(it) } })
            put("pages", buildJsonArray { pages.forEach { page -> add(buildJsonArray { page.rows.forEach { row -> add(buildJsonObject {
                put("size", row.size); put("height", row.height); put("bold", row.bold); put("shaded", row.shaded)
                put("mediaLineId", row.mediaLineId); put("tableHeader", row.tableHeader)
                put("widths", buildJsonArray { row.widths.forEach { add(it) } })
                put("cells", buildJsonArray { row.cells.forEach { cell -> add(buildJsonArray { cell.forEach { add(it) } }) } })
            }) } }) } })
        }
        File("build/validation192").apply { mkdirs() }.resolve("quote-layout.json").writeText(out.toString())
        assertTrue(pages.size >= 2)
    }
}
