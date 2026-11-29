package com.jerry.freealbum.domain

import com.jerry.freealbum.data.db.ParamTagEntity
import com.jerry.freealbum.data.db.ProductEntity
import com.jerry.freealbum.data.db.ProductParamEntity
import kotlinx.serialization.json.*
import java.math.BigDecimal
import java.util.Locale

/** A stable tag ID identifies a comparison row, independently of its display name. */
data class DisplayParameter(val key: String, val label: String, val value: String,
    val unit: String, val nameEn: String = "")

data class ComparisonRow(val key: String, val label: String, val nameEn: String,
    val cells: List<String>, val winners: Set<Int>, val different: Boolean,
    val incompatible: Boolean = false)

object ProductParameters {
    fun display(value: String, unit: String): String {
        val text = value.trim()
        if (text.isBlank()) return "—"
        val normalized = CatalogueRules.unit(unit)
        if (normalized.isBlank()) return text
        val parsed = CatalogueRules.parseParamValue(text)
        // Legacy value_text can already include the unit.
        return if (parsed != null && parsed.unit.isNotBlank()) text else text + normalized
    }

    fun rows(product: ProductEntity, params: List<ProductParamEntity>, tags: List<ParamTagEntity>): List<DisplayParameter> {
        val byId = tags.associateBy { it.id }
        val values = params.filter { it.productId == product.id }.sortedBy { it.sortOrder }
        if (values.isNotEmpty()) return values.map { p ->
            val tag = byId[p.tagId]
            DisplayParameter("tag:" + p.tagId, tag?.name ?: p.tagId, p.valueText,
                p.unit.ifBlank { tag?.unit.orEmpty() }, tag?.nameEn.orEmpty())
        }
        return SpecParser.parse(product.specJson).map { row ->
            val tag = tags.firstOrNull { it.name == row.label }
            DisplayParameter(tag?.let { "tag:" + it.id } ?: ("legacy:" + row.label), row.label, row.value,
                CatalogueRules.parseParamValue(row.value)?.unit.orEmpty(), tag?.nameEn.orEmpty())
        }
    }

    fun specJson(rows: List<DisplayParameter>): String = buildJsonObject {
        rows.forEach { put(it.label, display(it.value, it.unit)) }
    }.toString()
}

object ProductComparison {
    const val MAX_PRODUCTS = 10
    private const val NUMBER = "[+-]?(?:[0-9]+(?:\\.[0-9]+)?|\\.[0-9]+)"
    private val single = Regex("^(" + NUMBER + ")$")
    private val interval = Regex("^(" + NUMBER + ")\\s*[-–—~～至到]\\s*(" + NUMBER + ")$")
    private data class Score(val amount: BigDecimal, val range: Boolean, val unit: String)

    fun selection(ids: List<Int>) = ids.distinct().take(MAX_PRODUCTS)
    fun toggle(ids: List<Int>, id: Int): List<Int> = when {
        id in ids -> ids - id
        ids.size >= MAX_PRODUCTS -> ids
        else -> ids + id
    }

    private fun score(cell: DisplayParameter): Score? {
        var text = cell.value.trim()
        if (text.isBlank()) return null
        val parsed = CatalogueRules.parseParamValue(text)
        val suffix = parsed?.unit.orEmpty()
        val expected = CatalogueRules.unit(cell.unit)
        if (suffix.isNotBlank() && expected.isNotBlank() && suffix != expected) return null
        if (suffix.isNotBlank()) {
            val match = Regex("[a-zA-Z%℃℉/伏瓦特流明开毫米克]+\\s*$").find(text)
            if (match != null) text = text.substring(0, match.range.first).trim()
        }
        val unit = suffix.ifBlank { expected }.lowercase(Locale.ROOT)
        interval.matchEntire(text)?.let {
            val a = it.groupValues[1].toBigDecimalOrNull() ?: return null
            val b = it.groupValues[2].toBigDecimalOrNull() ?: return null
            return Score((b-a).abs(), true, unit)
        }
        return single.matchEntire(text)?.groupValues?.get(1)?.toBigDecimalOrNull()?.let { Score(it, false, unit) }
    }

    fun rows(products: List<ProductEntity>, params: List<ProductParamEntity>, tags: List<ParamTagEntity>): List<ComparisonRow> {
        val columns = products.map { ProductParameters.rows(it, params, tags).associateBy { r -> r.key } }
        return columns.flatMap { it.keys }.distinct().map { key ->
            val cells = columns.map { it[key] }
            val label = cells.firstNotNullOf { it }
            val scores = cells.map { it?.let(::score) }
            val present = scores.filterNotNull()
            // No implicit unit conversion, and no arbitrary point/interval ordering.
            val incompatible = present.map { it.unit }.distinct().size > 1 || present.map { it.range }.distinct().size > 1
            val max = if (!incompatible && present.size >= 2) present.maxOf { it.amount } else null
            val winners = scores.indices.filter { i -> max != null && scores[i]?.amount?.compareTo(max) == 0 }.toSet()
            val display = cells.map { it?.let { c -> ProductParameters.display(c.value, c.unit) } ?: "—" }
            ComparisonRow(key, label.label, label.nameEn, display, winners, display.distinct().size > 1, incompatible)
        }
    }
}
