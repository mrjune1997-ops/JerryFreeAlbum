package com.jerry.freealbum.domain

import com.jerry.freealbum.data.db.AlbumEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.db.VariantEntity
import kotlinx.serialization.Serializable
import java.math.BigDecimal
import java.math.RoundingMode
import java.util.UUID

/** Prices are immutable catalogue snapshots; a negotiated price belongs only to this line. */
@Serializable
data class OfflineQuoteLine(
    val id: String = UUID.randomUUID().toString(),
    val productId: Int,
    val variantId: Int? = null,
    val pricingMode: String,
    val sku: String,
    val productName: String,
    val variantLabel: String = "",
    val unit: String,
    val qty: Int,
    val snapshotMinCents: Long? = null,
    val snapshotMaxCents: Long? = null,
    val agreedUnitCents: Long? = null,
    val priceNote: String = "",
) {
    val minCents get() = agreedUnitCents ?: snapshotMinCents
    val maxCents get() = agreedUnitCents ?: snapshotMaxCents
}

data class OfflineQuoteTotal(val minCents: Long, val maxCents: Long, val pendingLines: Int)

object OfflineQuoteRules {
    const val MAX_QTY = 999999
    const val MAX_CENTS = 9999999999L
    const val MAX_LINES = 200

    fun parseAmount(text: String): Long? {
        if (text.isBlank()) return null
        require(Regex("[0-9]+(?:[.][0-9]{1,2})?").matches(text.trim())) { "金额请输入非负数字，最多两位小数" }
        val cents = BigDecimal(text.trim()).movePointRight(2).setScale(0, RoundingMode.UNNECESSARY).longValueExact()
        require(cents in 0..MAX_CENTS) { "金额超出允许范围" }
        return cents
    }

    fun validate(line: OfflineQuoteLine) {
        require(line.qty in 1..MAX_QTY) { "数量须为 1 至 $MAX_QTY 的整数" }
        listOfNotNull(line.snapshotMinCents, line.snapshotMaxCents, line.agreedUnitCents).forEach {
            require(it in 0..MAX_CENTS) { "金额超出允许范围" }
        }
        require((line.snapshotMinCents == null) == (line.snapshotMaxCents == null)) { "报价区间不完整" }
        require(line.snapshotMinCents == null || line.snapshotMinCents <= line.snapshotMaxCents!!) { "报价下限不能大于上限" }
    }

    fun snapshot(product: ProductEntity, album: AlbumEntity, variants: List<VariantEntity>,
                 variantId: Int?, qty: Int, agreed: Long? = null): OfflineQuoteLine {
        require(product.albumId == album.id) { "产品不属于这本图册" }
        val lump = product.pricingMode == "lump_sum"
        val variant = if (lump || variants.isEmpty()) null else requireNotNull(
            variants.firstOrNull { it.id == variantId && it.productId == product.id && it.albumId == album.id }
        ) { "请选择有效型号" }
        val visible = album.showPrice && product.priceVisible && (variant?.priceVisible != false)
        var low: Long? = null
        var high: Long? = null
        if (visible) {
            if (lump) {
                when (product.lumpType) {
                    "fixed" -> { low = CatalogueRules.adjusted(product.lumpPriceCents, album.rulePercent)?.toLong(); high = low }
                    "range" -> {
                        low = CatalogueRules.adjusted(product.lumpMinCents, album.rulePercent)?.toLong()
                        high = CatalogueRules.adjusted(product.lumpMaxCents, album.rulePercent)?.toLong()
                        if (low == null || high == null) { low = null; high = null }
                    }
                }
            } else {
                // A missing model price must never fall back to the product's cheapest model.
                low = (if (variant != null) variant.priceCents else product.priceCents)?.toLong()
                high = low
            }
        }
        return OfflineQuoteLine(productId = product.id, variantId = variant?.id, pricingMode = product.pricingMode,
            sku = product.sku, productName = product.name, variantLabel = variant?.let {
                listOf(it.code, it.name).filter(String::isNotBlank).joinToString(" / ")
            }.orEmpty(), unit = if (lump) "套" else "件", qty = qty, snapshotMinCents = low,
            snapshotMaxCents = high, agreedUnitCents = agreed, priceNote = if (lump) product.lumpNote else "").also(::validate)
    }

    fun total(lines: List<OfflineQuoteLine>): OfflineQuoteTotal {
        require(lines.size <= MAX_LINES) { "每张报价单最多 $MAX_LINES 行" }
        var low = 0L; var high = 0L; var pending = 0
        lines.forEach { line ->
            validate(line)
            val a = line.minCents; val b = line.maxCents
            if (a == null || b == null) pending++ else {
                low = Math.addExact(low, Math.multiplyExact(a, line.qty.toLong()))
                high = Math.addExact(high, Math.multiplyExact(b, line.qty.toLong()))
            }
        }
        return OfflineQuoteTotal(low, high, pending)
    }

    fun amount(low: Long?, high: Long?, currency: String): String = when {
        low == null || high == null -> "面议 / 待定"
        low == high -> CatalogueRules.money(low, currency)
        else -> "${CatalogueRules.money(low, currency)}–${CatalogueRules.money(high, currency)}"
    }
    fun unitPrice(line: OfflineQuoteLine, currency: String) = amount(line.minCents, line.maxCents, currency)
    fun subtotal(line: OfflineQuoteLine, currency: String) = amount(
        line.minCents?.let { Math.multiplyExact(it, line.qty.toLong()) },
        line.maxCents?.let { Math.multiplyExact(it, line.qty.toLong()) }, currency)
}
