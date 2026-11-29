package com.jerry.freealbum.domain

import com.jerry.freealbum.data.db.*
import kotlinx.serialization.json.*
import java.math.BigDecimal
import java.math.RoundingMode
import java.util.Locale
import kotlin.math.floor

data class ParamValue(val valueText: String, val valueNum: Double? = null,
    val valueMin: Double? = null, val valueMax: Double? = null, val unit: String = "")
data class TagFilter(val tagId: String, val valueNum: Double? = null,
    val min: Double? = null, val max: Double? = null, val exclusiveMax: Boolean = false)
data class PriceFilter(val min: Double? = null, val max: Double? = null)
data class QueryAst(val tagFilters: List<TagFilter> = emptyList(),
    val textTokens: List<String> = emptyList(), val priceFilter: PriceFilter? = null)
data class ValueBucket(val label: String, val min: Double, val max: Double, val count: Int)

object CatalogueRules {
    private val aliases = mapOf("伏" to "V", "伏特" to "V", "v" to "V",
        "瓦" to "W", "瓦特" to "W", "w" to "W", "流明" to "lm", "lm" to "lm",
        "开" to "K", "k" to "K", "毫米" to "mm", "mm" to "mm", "克" to "g", "g" to "g")
    fun unit(s: String) = aliases[s.trim().lowercase(Locale.ROOT)] ?: s.trim()
    private const val N = "[0-9]+(?:[.][0-9]+)?"
    private const val U = "[a-zA-Z%℃℉/伏瓦特流明开毫米克]+"
    private val number = Regex("""^\s*(?:≈|~)?\s*(-?$N)\s*($U)?\s*$""")
    private val range = Regex("""^\s*([+-]?$N)\s*[-–—−~～至到]\s*([+-]?$N)\s*($U)?\s*$""")
    fun parseParamValue(text: String): ParamValue? {
        range.matchEntire(text)?.let {
            val a = it.groupValues[1].toDoubleOrNull() ?: return null
            val b = it.groupValues[2].toDoubleOrNull() ?: return null
            if (!a.isFinite() || !b.isFinite()) return null
            return ParamValue(text, valueMin = minOf(a,b), valueMax = maxOf(a,b), unit = unit(it.groupValues[3]))
        }
        number.matchEntire(text)?.let {
            val n = it.groupValues[1].toDoubleOrNull()?.takeIf(Double::isFinite) ?: return null
            return ParamValue(text, valueNum=n, unit=unit(it.groupValues[2]))
        }
        return if (Regex("面议|待定|NA", RegexOption.IGNORE_CASE).containsMatchIn(text)) ParamValue(text) else null
    }
    fun parseQuery(query: String, tags: List<ParamTagEntity>): QueryAst {
        val names = mutableMapOf<String,ParamTagEntity>()
        tags.filter { it.status == "active" }.forEach { t ->
            val other = runCatching { Json.parseToJsonElement(t.aliases).jsonArray.map { it.jsonPrimitive.content } }.getOrDefault(emptyList())
            (listOf(t.name) + other).forEach { names[it.lowercase(Locale.ROOT)] = t }
            // Known Chinese abbreviations augment aliases without changing names.
            mapOf("电压" to "dy", "功率" to "gl", "瓦数" to "ws", "色温" to "sw", "流明" to "lm")[t.name]?.let { names.putIfAbsent(it,t) }
        }
        val units = tags.filter { it.status == "active" && it.unit.isNotBlank() }
            .sortedWith(compareByDescending<ParamTagEntity> { it.useCount }.thenBy { it.sortOrder })
            .groupBy { unit(it.unit).lowercase(Locale.ROOT) }
        val ts = query.trim().split(Regex("""\s+""")).filter(String::isNotBlank)
        val filters = mutableListOf<TagFilter>(); val text = mutableListOf<String>(); var price: PriceFilter? = null
        var i = 0
        while (i < ts.size) {
            val token = ts[i]; val tag = names[token.lowercase(Locale.ROOT)]
            if (tag != null) {
                val n = ts.getOrNull(i+1)?.takeIf { Regex("-?$N").matches(it) }?.toDoubleOrNull()?.takeIf(Double::isFinite)
                filters += TagFilter(tag.id,valueNum=n); i += if(n == null) 1 else 2; continue
            }
            val priceRange = Regex("($N)-($N)元?").matchEntire(token)
            if (priceRange != null) {
                price = PriceFilter(priceRange.groupValues[1].toDouble(),priceRange.groupValues[2].toDouble())
                i++; continue
            }
            val bound = Regex("($N)(元?以下|元?以上)").matchEntire(token)
            if (bound != null) { val n=bound.groupValues[1].toDouble(); price=if(bound.groupValues[2].contains("以下")) PriceFilter(max=n) else PriceFilter(min=n); i++; continue }
            val symbol = Regex("([≤≥])($N)").matchEntire(token)
            if(symbol != null) { val n=symbol.groupValues[2].toDouble(); price=if(symbol.groupValues[1]=="≤") PriceFilter(max=n) else PriceFilter(min=n); i++;continue }
            var value = if(Regex("($N)(?:-($N))?($U)").matches(token)) parseParamValue(token) else null
            var consumed=1
            if (value?.unit.isNullOrBlank() && Regex(N).matches(token) && i+1<ts.size) {
                parseParamValue(token+ts[i+1])?.takeIf { it.unit.isNotBlank() }?.let { value=it; consumed=2 }
            }
            val resolved = value?.let { units[unit(it.unit).lowercase(Locale.ROOT)]?.firstOrNull() }
            if(resolved != null) {
                filters += TagFilter(resolved.id,value!!.valueNum,value!!.valueMin,value!!.valueMax);i+=consumed;continue
            }
            text+=token;i++
        }
        return QueryAst(filters,text,price)
    }
    fun buckets(values: List<Pair<Double,Int>>, step: Double, unit: String): List<ValueBucket> {
        val width = step.takeIf { it.isFinite() && it>0 } ?: 1.0
        return values.groupBy { floor(it.first/width) }.toSortedMap().map { (k,vs) ->
            val low=k*width; val high=(k+1)*width
            ValueBucket("${num(low)}–${num(high)}$unit",low,high,vs.sumOf { it.second })
        }
    }
    fun num(v: Double) = BigDecimal.valueOf(v).stripTrailingZeros().toPlainString()
    fun adjusted(source: Long?, rule: Double): Int? = source?.let {
        BigDecimal.valueOf(it).multiply(BigDecimal.ONE.add(BigDecimal.valueOf(rule).movePointLeft(2)))
            .setScale(0,RoundingMode.HALF_UP).intValueExact()
    }
    fun money(cents: Long, currency: String): String {
        val symbol=mapOf("CNY" to "¥","USD" to "$","EUR" to "€","GBP" to "£","JPY" to "¥","HKD" to "HK$","AUD" to "A$","CAD" to "C$","SGD" to "S$","TWD" to "NT$")[currency] ?: "$currency "
        return symbol + String.format(Locale.US,"%,.2f",BigDecimal.valueOf(cents,2))
    }
    fun formatPrice(p: ProductEntity, album: AlbumEntity?, rate: com.jerry.freealbum.core.RateQuote? = null): String {
        if(!p.priceVisible || album?.showPrice==false) return "面议"
        val currency=album?.baseCurrency ?: "CNY"
        fun amount(c: Int):String {
            val converted=rate?.let {com.jerry.freealbum.core.Money.convert(c,currency,it.targetCurrency,it.ratePerUnit)}
            return if(converted!=null && rate!=null) money(converted.toLong(),rate.targetCurrency) else money(c.toLong(),currency)
        }
        if(p.pricingMode=="lump_sum") {
            if(p.lumpType=="negotiable") return "面议"
            if(p.lumpType=="range") {
                val a=adjusted(p.lumpMinCents,album?.rulePercent ?: 0.0);val b=adjusted(p.lumpMaxCents,album?.rulePercent ?: 0.0)
                return if(a!=null && b!=null) "${amount(a)}–${amount(b)}" else "—"
            }
        }
        return p.priceCents?.let { amount(it) + if(p.pricingMode=="per_variant" && p.variantCount>1) " 起" else "" }
            ?: if(p.pricingMode=="per_variant") "面议" else "—"
    }

    fun formatVariantPrice(v: com.jerry.freealbum.data.db.VariantEntity, album: AlbumEntity?,
        rate: com.jerry.freealbum.core.RateQuote? = null, productVisible: Boolean = true): String =
        when (val display = com.jerry.freealbum.core.PricePolicy.resolveWithRate(
            v.priceCents, v.priceVisible && productVisible, album?.showPrice ?: true,
            album?.allZero ?: false, album?.baseCurrency ?: "CNY", rate)) {
            is com.jerry.freealbum.core.PriceDisplay.Amount -> display.text
            else -> "面议"
        }
}
