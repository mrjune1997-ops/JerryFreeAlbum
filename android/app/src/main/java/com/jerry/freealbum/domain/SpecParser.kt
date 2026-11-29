package com.jerry.freealbum.domain

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * 规格解析。
 *
 * 文档 §4.1 的核心约束：`spec` 的键顺序**有意义**
 * （PC 端按录入顺序渲染成「电压/电流/灯珠/流明/色温」），
 * 所以这里返回 List 而不是 Map —— 一旦转成 HashMap，
 * 参数表会变成随机顺序，客户看到的是一堆没有逻辑的字段。
 *
 * kotlinx.serialization 的 JsonObject 底层是 LinkedHashMap，
 * 迭代顺序即 JSON 原文顺序，正好满足要求。
 */
object SpecParser {

    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    data class Row(val label: String, val value: String)

    /**
     * 解析成有序键值对。
     *
     * 值的类型不做强假设：服务端理论上全推字符串，但若推了数字/布尔，
     * 这里转成字符串而不是丢弃 —— 少一行参数比显示成 "1" 更糟。
     */
    fun parse(specJson: String): List<Row> {
        if (specJson.isBlank()) return emptyList()
        val obj: JsonObject = try {
            json.parseToJsonElement(specJson) as? JsonObject ?: return emptyList()
        } catch (e: Exception) {
            return emptyList()
        }
        return obj.entries.mapNotNull { (k, v) ->
            val text = when (v) {
                is JsonPrimitive -> if (v is JsonNull) "" else v.content
                else -> v.toString()
            }
            if (text.isBlank()) null else Row(k, text)
        }
    }

    /**
     * 卡片上用的「关键参数摘要」。
     *
     * 文档 §6.5 的分享卡片要显示「16000LM · 6000K · 电压 DC9-36V」，
     * 所以按标签名优先挑这几个；挑不到就取前 3 项，保持卡片不空。
     */
    fun highlights(specJson: String, limit: Int = 3): List<Row> {
        val rows = parse(specJson)
        if (rows.isEmpty()) return emptyList()

        val priority = listOf("流明", "亮度", "色温", "色温/颜色", "电压", "功率", "启动功率", "灯珠")
        val picked = mutableListOf<Row>()
        for (key in priority) {
            rows.firstOrNull { it.label.contains(key) && picked.none { p -> p.label == it.label } }
                ?.let { picked.add(it) }
            if (picked.size >= limit) break
        }
        if (picked.size < limit) {
            for (r in rows) {
                if (picked.none { it.label == r.label }) picked.add(r)
                if (picked.size >= limit) break
            }
        }
        return picked.take(limit)
    }
}
