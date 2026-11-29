package com.jerry.freealbum.domain

import java.util.Locale

/** Free text searches values; a tag name is never silently converted into a filter. */
object ParameterSearch {
    fun normalize(value: String): String = value.lowercase(Locale.ROOT)
        .replace(Regex("[–—−~～至到]"), "-").replace(Regex("\\s+"), "")

    fun parse(query: String): QueryAst {
        val joined = query.trim().replace(Regex("[–—−~～至到]"), "-")
            .replace(Regex("(?<=[0-9.])\\s*-\\s*(?=[+-]?[0-9])"), "-")
            .replace(Regex("(?<![\\p{L}\\p{N}])([+-]?[0-9]+(?:[.][0-9]+)?(?:-[+-]?[0-9]+(?:[.][0-9]+)?)?)\\s+((?:kW|W|lm|K|V|mA|A|mm|cm|m|kg|g|kHz|MHz|Hz|%|℃|℉))(?=\\s|$)",RegexOption.IGNORE_CASE)) { it.groupValues[1]+it.groupValues[2] }
        val tokens = joined.split(Regex("\\s+")).filter(String::isNotBlank)
        val text = mutableListOf<String>()
        var price: PriceFilter? = null
        for (token in tokens) {
            val explicitPrice = token.endsWith("元") || token.endsWith("以下") || token.endsWith("以上") || token.startsWith("≤") || token.startsWith("≥")
            val ast = if (explicitPrice) CatalogueRules.parseQuery(token, emptyList()) else null
            if (ast?.priceFilter != null) price = ast.priceFilter else text += token
        }
        return QueryAst(textTokens = text, priceFilter = price)
    }

    /** Mirrors normalize() without installing a custom SQLite function. */
    fun sql(expression: String): String {
        var result = "LOWER(" + expression + ")"
        listOf(" " to "", "\t" to "", "\n" to "", "\r" to "", " " to "", "　" to "",
            "–" to "-", "—" to "-", "−" to "-", "~" to "-", "～" to "-", "至" to "-", "到" to "-").forEach { (old, replacement) ->
            result = "REPLACE(" + result + ",'" + old + "','" + replacement + "')"
        }
        return result
    }
}
